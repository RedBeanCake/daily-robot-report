// Run with node tests/test_digest_order.js. Use production ordering, no network.
const assert = require('node:assert/strict');
const code = require('node:fs').readFileSync('library.js','utf8');
const order = require('node:vm').runInNewContext(code.slice(code.indexOf('function compareExternal'),code.indexOf('let parts=new Map'))+';compareExternal');
const ids = [
  {id:'radar2',events:{radar:{rating:0}}},
  {id:'hot2',events:{hot:{position:100}}},
  {id:'unknown',events:{hf:{}}},
  {id:'zero',events:{hf:{upvotes:0}}},
  {id:'both',events:{hf:{upvotes:50},hot:{position:5}}},
  {id:'radar1',events:{radar:{rating:3}}},
  {id:'hot1',events:{hot:{position:1}}},
].sort(order).map(p=>p.id);
assert.deepEqual(ids,['both','zero','unknown','hot1','hot2','radar2','radar1']);
