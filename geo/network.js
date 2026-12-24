// Project matching dispatches onto an undirected graph of agencies.
// Cluster IDs need not be consecutive or appear in adjacent rows.
function responseNetwork(records, agencyCount, matches) {
  const nodes = Array.from({length: agencyCount}, (_, id) => ({
    id, dispatches: 0, shared: 0, links: new Map()
  }));
  const incidents = new Map();
  for (let i = 0; i < records.i.length; i++) {
    if (!matches(i)) continue;
    const unit = records.u[i];
    nodes[unit].dispatches++;
    if (records.k[i] < 2) continue;
    const incident = records.i[i];
    if (!incidents.has(incident)) incidents.set(incident, new Set());
    incidents.get(incident).add(unit);
  }
  for (const units of incidents.values()) {
    if (units.size < 2) continue;
    for (const id of units) {
      const node = nodes[id];
      node.shared++;
      for (const other of units) {
        if (other !== id) node.links.set(other, (node.links.get(other) || 0) + 1);
      }
    }
  }
  return nodes;
}
function networkPath(nodes, start, end, minimum) {
  const queue = [start], prior = new Map([[start, null]]);
  for (const id of queue) {
    if (id === end) {
      const path = [];
      for (let u = end; u !== null; u = prior.get(u)) path.push(u);
      return path.reverse();
    }
    for (const [other, count] of [...nodes[id].links].sort((a,b) => b[1]-a[1])) {
      if (count < minimum || prior.has(other)) continue;
      prior.set(other, id);
      queue.push(other);
    }
  }
  return [];
}

function publishedNetwork(graph) {
  const nodes = graph.totals.map(([dispatches, shared],id) => ({id, dispatches, shared, links:new Map()}));
  for (const [a,b,count] of graph.links) {
    nodes[a].links.set(b,count);
    nodes[b].links.set(a,count);
  }
  return nodes;
}

// Keep geometry in percentages so resizing the panel preserves a manual layout.
function networkCanvas(plot, controls) {
  const pointers = new Map();
  const readout = controls.querySelector("output");
  const limit = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  let layer, nodes, edges, zoom, tx, ty, moved, maxZoom;

  function paint() {
    layer.style.transform = `translate(${tx}px,${ty}px) scale(${zoom})`;
    if (maxZoom > 3) layer.style.setProperty("--shrink", 1/Math.sqrt(zoom));
    readout.textContent = Math.round(zoom*100) + "%";
    controls.querySelector('[data-zoom="in"]').disabled = zoom >= maxZoom;
    controls.querySelector('[data-zoom="out"]').disabled = zoom <= .6;
  }
  function layout(changed) {
    (changed ? [changed] : nodes).forEach(({el,x,y}) => {
      el.style.left = x+"%";
      el.style.top = y+"%";
    });
    edges.forEach(({line,label,center,partner}) => {
      if (changed && changed!==center && changed!==partner) return;
      line.setAttribute("x1",center.x+"%");
      line.setAttribute("y1",center.y+"%");
      line.setAttribute("x2",partner.x+"%");
      line.setAttribute("y2",partner.y+"%");
      if (!label) return;
      // Leave room below each circle for its name, especially on small screens.
      const dy = partner.y-center.y;
      const fraction = Math.abs(dy)<10 ? .5 : dy>0 ? .63 : .42;
      label.style.left = center.x+(partner.x-center.x)*fraction+"%";
      label.style.top = center.y+dy*fraction+"%";
    });
  }
  function reset() {
    zoom = 1;
    tx = ty = 0;
    for (const n of nodes) { n.x = n.startX; n.y = n.startY; }
    layout();
    paint();
  }
  function scale(factor, x=plot.clientWidth/2, y=plot.clientHeight/2) {
    const next = limit(zoom*factor,.6,maxZoom);
    tx = x-(x-tx)*next/zoom;
    ty = y-(y-ty)*next/zoom;
    zoom = next;
    paint();
  }
  controls.addEventListener("click", e => {
    const action = e.target.closest("[data-zoom]")?.dataset.zoom;
    if (!layer || !action) return;
    if (action === "reset") reset();
    else scale(action === "in" ? 1.25 : .8);
  });
  // At high zoom Tab can reach nodes outside the clipped viewport.
  plot.addEventListener("focusin", e => {
    if (!layer || !e.target.closest(".net-node,.net-edge") || !e.target.matches(":focus-visible")) return;
    const r = e.target.getBoundingClientRect(), box = plot.getBoundingClientRect();
    const x = r.left+r.width/2, y = r.top+r.height/2;
    tx += limit(x,box.left+55,box.right-55)-x;
    ty += limit(y,box.top+65,box.bottom-85)-y;
    paint();
  });
  plot.addEventListener("wheel", e => {
    if (!layer || e.ctrlKey || e.metaKey) return;
    if (maxZoom>3 && !document.fullscreenElement && !plot.contains(document.activeElement)) return;
    e.preventDefault();
    const rect = plot.getBoundingClientRect();
    scale(Math.exp(-limit(e.deltaY*(e.deltaMode ? 16 : 1),-200,200)*.002),e.clientX-rect.left,e.clientY-rect.top);
  }, {passive:false});
  // Separate hit testing avoids overlapping transparent buttons in dense clusters.
  let nearby;
  plot.addEventListener("pointerdown", e => {
    if (!layer || e.button !== 0 || pointers.size >= 2) return;
    const target = e.target.closest(".net-node,.net-edge");
    nearby = null;
    if (!target && maxZoom>3) {
      let nearest = e.pointerType==="touch" ? 18 : 12;
      for (const n of nodes) {
        const r = n.el.getBoundingClientRect();
        const dist = Math.hypot(r.left+r.width/2-e.clientX,r.top+r.height/2-e.clientY);
        if (dist<nearest) { nearby=n; nearest=dist; }
      }
      plot.focus({preventScroll:true});
    }
    (target || plot).setPointerCapture(e.pointerId);
    moved = pointers.size > 0;
    pointers.set(e.pointerId,{x:e.clientX,y:e.clientY,node:nearby || nodes.find(n => n.el===target)});
  });
  plot.addEventListener("pointermove", e => {
    const point = pointers.get(e.pointerId);
    if (!point) return;
    const dx = e.clientX-point.x, dy = e.clientY-point.y;
    if (!moved && Math.hypot(dx,dy)<5) return;
    moved = true;
    plot.classList.add("dragging");
    if (pointers.size === 2) {
      const other = [...pointers.values()].find(p => p!==point);
      const rect = plot.getBoundingClientRect();
      const distance = Math.hypot(point.x-other.x,point.y-other.y);
      if (distance>1) {
        tx += dx/2; ty += dy/2;
        scale(Math.hypot(e.clientX-other.x,e.clientY-other.y)/distance,
          (e.clientX+other.x)/2-rect.left,(e.clientY+other.y)/2-rect.top);
      }
    } else if (point.node) {
      point.node.x = limit(point.node.x+100*dx/(zoom*plot.clientWidth),0,100);
      point.node.y = limit(point.node.y+100*dy/(zoom*plot.clientHeight),0,100);
      layout(point.node);
    } else {
      tx += dx; ty += dy; paint();
    }
    point.x=e.clientX; point.y=e.clientY;
  });
  function release(e) {
    if (!pointers.delete(e.pointerId)) return;
    for (const p of pointers.values()) p.node = null;
    if (!pointers.size) plot.classList.remove("dragging");
  }
  for (const event of ["pointerup","pointercancel","lostpointercapture"]) plot.addEventListener(event,release);
  plot.addEventListener("click", e => {
    if (moved && e.detail) { e.stopPropagation(); e.preventDefault(); }
    else if (nearby && e.detail && !e.target.closest(".net-node")) {
      const button = nearby.el;
      nearby = null;
      e.stopPropagation();
      button.click();
    }
  },true);
  plot.addEventListener("keydown", e => {
    if (!layer || e.ctrlKey || e.metaKey || e.altKey) return;
    const pan = {ArrowLeft:[32,0],ArrowRight:[-32,0],ArrowUp:[0,32],ArrowDown:[0,-32]}[e.key];
    if (pan) { tx+=pan[0]; ty+=pan[1]; paint(); }
    else if (e.key==="+" || e.key==="=") scale(1.25);
    else if (e.key==="-") scale(.8);
    else if (e.key==="0") reset();
    else return;
    e.preventDefault();
  });
  return function mount() {
    nearby = null;
    pointers.clear();
    plot.classList.remove("dragging");
    layer = plot.querySelector(".net-layer");
    controls.hidden = !layer;
    if (!layer) return;
    nodes = [...layer.querySelectorAll(".net-node")].map(el => ({
      el,startX:parseFloat(el.style.left),startY:parseFloat(el.style.top)
    }));
    const labels = layer.querySelectorAll(".net-edge");
    maxZoom = layer.classList.contains("net-all") ? 8 : 3;
    edges = [...layer.querySelectorAll("line")].map((line,i) => ({
      line, label:labels[i], center:nodes[line.dataset.a ?? 0], partner:nodes[line.dataset.b ?? i+1]
    }));
    reset();
  };
}

// Place each active agency once. Fixed starting positions keep the layout
// reproducible. Stronger ties pull agencies together, including across services.
function networkOverview(nodes) {
  const points = nodes.filter(n => n.dispatches).map((n,i) => ({
    id:n.id, x:Math.cos(i*2.4)*Math.sqrt(i), y:Math.sin(i*2.4)*Math.sqrt(i)
  }));
  const indices = new Map(points.map((p,i) => [p.id,i]));
  const pairs = [];
  for (const p of points) {
    for (const [id,count] of nodes[p.id].links) {
      if (p.id < id) pairs.push({a:indices.get(p.id), b:indices.get(id), count, weight:Math.log1p(count)});
    }
  }
  for (let pass=0;pass<150;pass++) {
    for (const p of points) { p.dx=-p.x*.12; p.dy=-p.y*.12; }
    function pull(a,b,k) {
      const dx=(b.x-a.x)*k, dy=(b.y-a.y)*k;
      a.dx+=dx; a.dy+=dy; b.dx-=dx; b.dy-=dy;
    }
    for (let i=0;i<points.length;i++) {
      const a=points[i];
      for (let j=0;j<i;j++) {
        const b=points[j], d2=(a.x-b.x)**2+(a.y-b.y)**2;
        pull(a,b,-1/Math.max(.001,d2));
      }
    }
    for (const e of pairs) pull(points[e.a],points[e.b],.005*e.weight**2);
    for (const p of points) {
      const step=Math.min(.14,(1-pass/150)/Math.max(.001,Math.hypot(p.dx,p.dy)));
      p.x+=step*p.dx; p.y+=step*p.dy;
    }
  }
  for (const axis of ["x","y"]) {
    const values=points.map(p => p[axis]);
    const min=Math.min(...values), range=Math.max(...values)-min;
    for (const p of points) p[axis]=range ? 5+90*(p[axis]-min)/range : 50;
  }
  // Spread dense hubs apart without losing isolated agencies at the edges.
  for (let pass=0;pass<60;pass++) {
    points.forEach((p,i) => {
      for (let j=0;j<i;j++) {
        const q=points[j], dx=q.x-p.x, dy=q.y-p.y, dist=Math.hypot(dx,dy);
        if (dist>=6 || !dist) continue;
        const shift=(6-dist)/dist/2;
        p.x-=dx*shift; p.y-=dy*shift; q.x+=dx*shift; q.y+=dy*shift;
      }
      p.x=Math.max(4,Math.min(96,p.x));
      p.y=Math.max(4,Math.min(96,p.y));
    });
  }
  return {points,pairs};
}
