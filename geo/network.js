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
