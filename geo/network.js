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
    layer.refreshNames?.(zoom);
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
    layer.labelGroup = null;
    tx = ty = 0;
    for (const n of nodes) { n.x = n.startX; n.y = n.startY; }
    layout();
    paint();
  }
  function scale(factor, x=plot.clientWidth/2, y=plot.clientHeight/2) {
    layer.labelGroup = null;
    const next = limit(zoom*factor,.6,maxZoom);
    tx = x-(x-tx)*next/zoom;
    ty = y-(y-ty)*next/zoom;
    zoom = next;
    paint();
  }
  plot.addEventListener("click", e => {
    const zone=e.target.closest(".net-zone");
    if (!zone || !layer) return;
    const w=parseFloat(zone.style.width)/100, h=parseFloat(zone.style.height)/100;
    layer.labelGroup = zone.dataset.group;
    zoom=Math.min(maxZoom,1/w,1/h);
    tx=plot.clientWidth*(.5-zoom*(parseFloat(zone.style.left)/100+w/2));
    ty=plot.clientHeight*(.5-zoom*(parseFloat(zone.style.top)/100+h/2));
    paint();
  });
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
    if (!document.fullscreenElement && !plot.contains(document.activeElement)) return;
    e.preventDefault();
    const rect = plot.getBoundingClientRect();
    scale(Math.exp(-limit(e.deltaY*(e.deltaMode ? 16 : 1),-200,200)*.002),e.clientX-rect.left,e.clientY-rect.top);
  }, {passive:false});
  // One finger scrolls the page (touch-action: pan-y). Two fingers move and zoom the graph.
  for (const event of ["touchstart","touchmove"]) plot.addEventListener(event, e => {
    if (layer && e.touches.length>1 && e.cancelable) e.preventDefault();
  }, {passive:false});
  // Separate hit testing avoids overlapping transparent buttons in dense clusters.
  let nearby;
  plot.addEventListener("pointerdown", e => {
    const zone = e.target.closest(".net-zone");
    if (zone && e.pointerType==="mouse") { moved=false; nearby=null; return; }
    if (!layer || e.button !== 0 || pointers.size >= 2) return;
    const target = e.target.closest(".net-node,.net-edge");
    nearby = null;
    if (!target && !zone && maxZoom>3 && !e.target.closest("[data-link]")) {
      let nearest = e.pointerType==="touch" ? 18 : 12;
      for (const n of nodes) {
        const r = n.el.getBoundingClientRect();
        const dist = Math.hypot(r.left+r.width/2-e.clientX,r.top+r.height/2-e.clientY);
        if (dist<nearest) { nearby=n; nearest=dist; }
      }
      plot.focus({preventScroll:true});
    }
    // A captured heading would lose its click. Touches stay with their target anyway.
    if (!zone) (target || plot).setPointerCapture(e.pointerId);
    moved = pointers.size > 0;
    pointers.set(e.pointerId,{x:e.clientX,y:e.clientY,mouse:e.pointerType==="mouse",node:nearby || nodes.find(n => n.el===target)});
  });
  plot.addEventListener("pointermove", e => {
    const point = pointers.get(e.pointerId);
    if (!point) return;
    const dx = e.clientX-point.x, dy = e.clientY-point.y;
    if (!moved && Math.hypot(dx,dy)<5) return;
    moved = true;
    if (pointers.size<2 && !point.node && !point.mouse && !document.fullscreenElement) return;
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
      const [left,right,top,bottom]=point.node.bounds;
      point.node.x = limit(point.node.x+100*dx/(zoom*plot.clientWidth),left,right);
      point.node.y = limit(point.node.y+100*dy/(zoom*plot.clientHeight),top,bottom);
      layout(point.node);
      layer.refreshNames?.(zoom);
    } else {
      layer.labelGroup = null;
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
    if (pan) { layer.labelGroup = null; tx+=pan[0]; ty+=pan[1]; paint(); }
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
      el,bounds:el.dataset.bounds ? el.dataset.bounds.split(",").map(Number) : [0,100,0,100],startX:parseFloat(el.style.left),startY:parseFloat(el.style.top)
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
// Greedy weighted modularity. Merge the pair with the largest positive
// excess edge weight over the configuration model, breaking ties by ID.
function agencyCommunities(nodes) {
  const groups = new Map();
  let total = 0;
  for (const n of nodes) {
    const degree = [...n.links.values()].reduce((a,b)=>a+b,0);
    if (degree) groups.set(n.id,{degree, ids:[n.id], links:new Map(n.links)});
    total += degree;
  }
  while (true) {
    let best = 0, a, b;
    for (const [id,g] of groups) for (const [other,w] of g.links) {
      if (other <= id) continue;
      const gain = total*w - g.degree*groups.get(other).degree;
      if (gain > best || (gain === best && gain > 0 && (id < a || (id === a && other < b)))) {
        best = gain; a = id; b = other;
      }
    }
    if (!best) break;
    const left = groups.get(a), right = groups.get(b);
    left.ids.push(...right.ids);
    left.degree += right.degree;
    left.links.delete(b);
    for (const [id,w] of right.links) if (id !== a) {
      const weight = w + (left.links.get(id) || 0);
      left.links.set(id,weight);
      groups.get(id).links.delete(b);
      groups.get(id).links.set(a,weight);
    }
    groups.delete(b);
  }
  const result = new Map();
  for (const {ids} of groups.values()) {
    const members = new Set(ids);
    const strength = id => [...nodes[id].links].reduce((n,[u,w])=>n+(members.has(u)?w:0),0);
    ids.sort((a,b)=>strength(b)-strength(a) || a-b);
    for (const id of ids) result.set(id,ids);
  }
  return result;
}

// Count each pair once, assigning cross-midnight matches to the earliest matching dispatch.
function pairHistory(r, a, b, matches, dates) {
  const incidents = new Map(), months = new Map();
  for (let i=0; i<r.i.length; i++) {
    const u=r.u[i];
    if ((u!==a && u!==b) || r.k[i]<2 || !matches(i)) continue;
    const id=r.i[i], item=incidents.get(id) || {mask:0, first:i};
    item.mask |= u===a ? 1 : 2;
    const j=item.first;
    if (r.d[i]<r.d[j] || (r.d[i]===r.d[j] && r.z[i]<r.z[j])) item.first=i;
    incidents.set(id,item);
  }
  for (const {mask,first} of incidents.values()) if (mask===3) {
    const key=dates[r.d[first]].slice(0,7);
    if (!months.has(key)) months.set(key,[]);
    months.get(key).push(r.t[first]);
  }
  return months;
}

function networkOverview(nodes, names, aspect=1.6, communities=null) {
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
  if (names) return {points,pairs,blocks:groupAgencies(points,nodes,names,aspect,communities)};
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

// Follow each agency's highest-count link. Merge chains that meet, breaking
// ties by name so changes to numeric agency IDs do not change membership.
function groupAgencies(points, nodes, names, aspect, communities) {
  const strongest = new Map(), groups = new Map();
  const compare = (a,b) => names[a].localeCompare(names[b],"en");
  for (const {id} of points) {
    const ranked = [...nodes[id].links].sort(([a,x],[b,y]) => y-x || compare(a,b));
    if (ranked.length) strongest.set(id,ranked[0][0]);
  }
  for (const point of points) {
    const chain = [];
    let u = point.id;
    while (strongest.has(u) && !chain.includes(u)) {
      chain.push(u);
      u = strongest.get(u);
    }
    const anchors = communities ? (communities.get(point.id) || []).slice(0,1) : chain.length ? chain.slice(chain.indexOf(u)).sort(compare) : [];
    const key = anchors.join(",");
    if (!groups.has(key)) groups.set(key,{anchors,members:[]});
    const group = groups.get(key);
    group.members.push(point);
    point.group = key;
    point.main = strongest.get(point.id);
  }
  const blocks = [...groups.values()];
  for (const g of blocks) {
    g.members.sort((a,b) => Number(g.anchors.includes(b.id))-Number(g.anchors.includes(a.id)) ||
      nodes[b.id].shared-nodes[a.id].shared || compare(a.id,b.id));
    g.area = g.members.length + 5;
  }
  blocks.sort((a,b) => b.area-a.area || compare(a.members[0].id,b.members[0].id));

  // Recursively divide the longer axis, reserving room for small groups' labels.
  function place(list,x,y,w,h) {
    if (list.length>1) {
      const total=list.reduce((s,g)=>s+g.area,0);
      let split=1, sum=list[0].area;
      while (split<list.length-1 && sum+list[split].area/2<total/2) sum+=list[split++].area;
      const f=sum/total, wide=w*aspect>h;
      place(list.slice(0,split),x,y,wide?w*f:w,wide?h:h*f);
      place(list.slice(split),wide?x+w*f:x,wide?y:y+h*f,wide?w*(1-f):w,wide?h:h*(1-f));
      return;
    }
    const group=list[0], count=group.members.length;
    Object.assign(group,{x,y,w,h});
    // Place the strongest partners near the center, with smaller agencies around them.
    const horizontal=w*aspect>h*.72;
    const core=group.anchors.length;
    // Allocate satellites in proportion to each ring's circumference.
    const satellites=count-core;
    const rings=Math.ceil((Math.sqrt(1+8*satellites/13)-1)/2);
    const boundary=r=>Math.round(satellites*r*(r+1)/(rings*(rings+1)));
    group.members.forEach((p,i)=>{
      let dx=0, dy=0;
      if (i<core) {
        const offset=(i-(core-1)/2)*(count===2 ? .48 : .26);
        if (horizontal) dx=offset;
        else dy=offset;
      } else if (count>1) {
        const j=i-core;
        let ring=1;
        while (ring<rings && j>=boundary(ring)) ring++;
        const previous=boundary(ring-1);
        const size=boundary(ring)-previous;
        const angle=(j-previous+.27*ring)*2*Math.PI/size;
        const radius=.08+.29*ring/rings;
        dx=radius*Math.cos(angle);
        dy=radius*Math.sin(angle);
      }
      p.x=x+w*(.5+dx);
      p.y=y+h*(.60+dy*.8);
      p.bounds=[x+.04*w,x+.96*w,y+.21*h,y+.96*h];
    });
  }
  if (blocks.length) place(blocks,0,0,100,100);
  return blocks;
}

// Fit names in screen pixels, so they stay readable while zooming. Never cover
// another circle, a group heading or an already placed label.
function networkNames(plot, layer, agencies, ids, edges, selected, group, zoom) {
  const output = plot.querySelector(".net-names");
  const frame = plot.getBoundingClientRect();
  const placed = [], elements = new Map();
  for (const el of layer.querySelectorAll(".net-node")) {
    const rect=el.getBoundingClientRect();
    elements.set(+el.dataset.partner,rect);
    placed.push(rect);
  }
  for (const el of layer.querySelectorAll(".net-zone button,.net-node span")) {
    const rect=el.getBoundingClientRect();
    if (rect.width) placed.push(rect);
  }
  const labels = document.createDocumentFragment();
  const ctx = document.createElement("canvas").getContext("2d");
  ctx.font = "600 12px system-ui";
  const fits=(x,y,width,height) => x>=frame.left+2 && x+width<=frame.right-2 &&
        y>=frame.top+2 && y+height<=frame.bottom-2 &&
        placed.every(b => x>b.right+2 || x+width<b.left-2 || y>b.bottom+2 || y+height<b.top-2);
  for (const id of ids) {
    const r=elements.get(id);
    if (!r || r.right<frame.left || r.left>frame.right || r.top>frame.bottom || r.bottom<frame.top) continue;
    const cx=r.left+r.width/2, cy=r.top+r.height/2;
    const name=agencies[id];
    const short=name.replace(/ Fire Department$/," FD").replace(/ Police Department$/," PD")
      .replace("Oneida County Sheriff's Office","County Sheriff").replace("New York State Police","State Police");
    for (const text of new Set([name,short])) {
      const width=Math.ceil(ctx.measureText(text).width)+14, height=22;
      const choices=[[cx-width/2,r.bottom+5],[cx-width/2,r.top-height-5],
        [r.right+5,cy-height/2],[r.left-width-5,cy-height/2]];
      const location=choices.find(([x,y])=>fits(x,y,width,height));
      if (!location) continue;
      const [left,top]=location;
      placed.push({left,top,right:left+width,bottom:top+height});
      const tag=document.createElement("span");
      tag.textContent=text;
      tag.dataset.agency=id;
      tag.style.left=(left-frame.left)+"px";
      tag.style.top=(top-frame.top)+"px";
      labels.append(tag);
      break;
    }
  }
  // Edge labels share the name collision map. Use the strongest pair in
  // each cluster first, then expose more counts as the view narrows.
  const seen = new Set();
  const limit = selected>=0 || group!=null || zoom>1 ? 24 : 12;
  for (const {a,b,count,index} of edges) {
    if (seen.size>=limit) break;
    if (selected>=0 && a.id!==selected && b.id!==selected) continue;
    if (group!=null && (a.group!==group || b.group!==group)) continue;
    const key = selected<0 && group==null && zoom===1 && a.group!=null ? a.group : index;
    if (seen.has(key) || (typeof key==="string" && a.group!==b.group)) continue;
    const r=elements.get(a.id), s=elements.get(b.id);
    const x=r.left+r.width/2, y=r.top+r.height/2;
    const dx=s.left+s.width/2-x, dy=s.top+s.height/2-y;
    const text=count.toLocaleString("en-US"), width=14+text.length*7, height=20;
    for (const fraction of [.5,.38,.62,.25,.75]) {
      const left=x+dx*fraction-width/2, top=y+dy*fraction-height/2;
      if (!fits(left,top,width,height)) continue;
      const tag=document.createElement("b");
      tag.textContent=text;
      tag.dataset.link=index;
      tag.style.cssText=`left:${left-frame.left}px;top:${top-frame.top}px;width:${width}px`;
      labels.append(tag);
      placed.push({left,top,right:left+width,bottom:top+height});
      seen.add(key);
      break;
    }
  }
  output.replaceChildren(labels);
}
