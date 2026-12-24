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
