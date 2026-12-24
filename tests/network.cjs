const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync(require.resolve('../geo/network.js'), 'utf8');
const project = vm.runInNewContext(code + '\nresponseNetwork');
const rows = {
  i: [11, 12, 11, 11, 11, 12, 13],
  u: [0, 0, 0, 1, 2, 1, 3],
  k: [3, 2, 3, 3, 3, 2, 1]
};
const graph = project(rows, 4, () => true);
assert.equal(graph[0].dispatches, 3);
assert.equal(graph[0].shared, 2);
assert.equal(graph[0].links.get(1), 2);
assert.equal(graph[1].links.get(0), 2);
assert.equal(graph[2].shared, 1);
assert.equal(graph[2].links.size, 2);
assert.equal(graph[3].links.size, 0);
assert(!graph[0].links.has(0));
const filtered = project(rows, 4, i => rows.u[i] !== 1);
assert.equal(filtered[0].shared, 1);
assert.equal(filtered[0].links.get(2), 1);
assert.equal(filtered[1].dispatches, 0);
assert(project(rows, 4, () => false).every(n => n.shared === 0 && n.links.size === 0));
console.log('PASS: unique agency pairs, repeated rows, three agencies, isolated and filtered incidents');

const {networkPath, publishedNetwork} = vm.runInNewContext(code + '\n({networkPath,publishedNetwork})');
const chain = publishedNetwork({totals:[[5,4],[7,5],[5,4],[0,0]],links:[[0,1,3],[1,2,3],[0,2,1]]});
assert.deepEqual([...networkPath(chain,2,0,1)],[2,0]);
assert.deepEqual([...networkPath(chain,0,2,2)],[0,1,2]);
assert.equal(networkPath(chain,0,2,4).length,0);
assert.equal(networkPath(chain,0,3,1).length,0);
if (process.argv[2]) {
  const data = JSON.parse(fs.readFileSync(process.argv[2]));
  const records = {};
  for (const [key,Type] of Object.entries({i:Uint32Array,k:Uint16Array,u:Uint8Array})) {
    const bytes = Buffer.from(data.records[key],'base64');
    records[key] = new Type(bytes.buffer,bytes.byteOffset,data.total);
  }
  const expected = project(records,data.agencies.length,()=>true);
  const actual = publishedNetwork(data.network);
  assert.equal(actual.length,expected.length);
  for (const node of expected) {
    const got = actual[node.id];
    assert.equal(got.dispatches,node.dispatches);
    assert.equal(got.shared,node.shared);
    assert.equal(got.links.size,node.links.size);
    for (const [id,count] of node.links) assert.equal(got.links.get(id),count);
  }
  console.log('PASS: Neo4j agency graph matches all browser-calculated links and counts');
}

const overview = vm.runInNewContext(code + '\nnetworkOverview');
const whole = overview(graph);
assert.equal(whole.points.length,4);
assert.equal(whole.pairs.length,3);
assert(whole.pairs.every(({a,b,count})=>a!==b && graph[a].links.get(b)===count));
assert(whole.points.every(p=>p.x>=0 && p.x<=100 && p.y>=0 && p.y<=100));
assert.equal(overview(filtered).points.length,3);
assert.equal(overview(filtered).pairs.length,1);

const names = ['Alfa','Bravo','Charlie','Delta','Echo','Foxtrot','Golf'];
const sample = publishedNetwork({
  totals:names.map(()=>[20,10]),
  links:[[0,1,8],[1,2,7],[2,3,6],[3,4,9],[5,4,3],[5,1,3]]
});
for (const aspect of [.43,1,1.7]) {
  const grouped = overview(sample,names,aspect);
  const {points,blocks,pairs} = grouped;
  assert.equal(blocks.length,3);
  assert.equal(points[0].group,points[2].group);
  assert.notEqual(points[2].group,points[3].group);
  assert.equal(points[5].main,1); // alphabetical tie
  assert.equal(points[6].group,'');
  assert.equal(pairs.length,6);
  assert(points.every(p=>p.bounds[0]<=p.x && p.x<=p.bounds[1] && p.bounds[2]<=p.y && p.y<=p.bounds[3]));
}
assert.equal(overview([],[],1).blocks.length,0);
console.log('PASS: strongest partner chains, ties, cross-group links and isolates');

const {agencyCommunities,pairHistory} = vm.runInNewContext(code + '\n({agencyCommunities,pairHistory})');
const weighted = publishedNetwork({totals:[[25,25],[26,26],[26,26],[25,25],[1,0]],
  links:[[0,1,25],[1,2,1],[2,3,25]]});
const groups = agencyCommunities(weighted);
assert.equal(groups.size,4);
assert.equal(groups.get(0),groups.get(1));
assert.equal(groups.get(2),groups.get(3));
assert.notEqual(groups.get(1),groups.get(2));
const historyRows={...rows,d:[1,1,0,1,1,1,1],z:[0,10,86399,1,1,20,3],t:[0,1,0,0,0,1,2]};
const dates=['2025-12-31','2026-01-01'];
const history=pairHistory(historyRows,1,0,()=>true,dates);
assert.equal(history.size,2);
assert.deepEqual([...history.get('2025-12')],[0]);
assert.deepEqual([...history.get('2026-01')],[1]);
assert.equal(pairHistory(historyRows,0,1,i=>i!==3,dates).size,1);
assert.equal(pairHistory(historyRows,0,3,()=>true,dates).size,0);
console.log('PASS: weighted communities, repeated rows, cross-month incidents and filtered pair totals');
