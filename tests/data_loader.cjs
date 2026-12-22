/* Exercise compressed transport, HTTP-decoded transport and corrupt downloads. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { gzipSync } = require('node:zlib');

const source = fs.readFileSync(path.resolve(__dirname, '../geo/data_loader.js'), 'utf8');
const widths = {t:2,a:1,c:1,d:2,h:1,l:2,u:1,m:1,i:4,k:2,s:2,z:4,q:1,p:1,f:2,v:2,r:2};
const pieces = [Buffer.alloc(256), Buffer.alloc(256)];
const binary = Buffer.alloc(256), layout = {}, embedded = {};
let offset = 0;
for (const [key, width] of Object.entries(widths)) {
  offset = Math.ceil(offset / 4) * 4;
  const values = width === 1 ? [7, 9] : width === 2 ? [300, 500] : [70000, 90000];
  values.forEach((value, i) => binary.writeUIntLE(value, offset + i * width, width));
  layout[key] = {offset, width};
  if ('tacu'.includes(key)) layout[key].ids = values;
  pieces.forEach((part,i) => part.writeUIntLE(layout[key].ids ? i : values[i],offset,width));
  embedded[key] = binary.subarray(offset, offset + width * 2).toString('base64');
  offset += width * 2;
}
const years = [2024,2025];
const metadata = {formatVersion:2,total:2,years,records:years.map(year=>({year,count:1,bytes:256,fields:layout}))};
const config = {formatVersion:2,metadataUrl:'metadata',recordsUrls:years.map(String)};

async function load({plain=false, broken=false, status=200, schema=metadata, offline=false, native=true}={}) {
  const context = {window:{},document:{getElementById:()=>({textContent:JSON.stringify(offline ? {total:2,records:embedded} : config)})},
    Uint8Array,Uint16Array,Uint32Array,Response,Blob,AbortController,TextDecoder,
    DecompressionStream:native ? DecompressionStream : undefined,setTimeout,clearTimeout,atob,
    fetch:async (url,opts)=>{
      assert.equal(opts.cache,'force-cache');
      const records = pieces[years.indexOf(Number(url))];
      assert(!offline,'Offline copy must not fetch data');
      let body = url==='metadata' ? Buffer.from(JSON.stringify(schema)) : broken ? records.subarray(1) : records;
      return new Response(plain ? body : gzipSync(body),{status});
    }};
  vm.runInNewContext(source, context);
  return context.window.loadOneidaData();
}

(async()=>{
  for (const options of [{},{plain:true},{offline:true,native:false}]) {
    const data = await load(options);
    for (const [key,width] of Object.entries(widths)) {
      assert.deepEqual([...data.records[key]],width===1 ? [7,9] : width===2 ? [300,500] : [70000,90000]);
    }
  }
  await assert.rejects(load({broken:true}),/Incomplete/);
  await assert.rejects(load({status:503}),/503/);
  for (const defect of [{offset:1},{ids:[]}]) {
    const schema = structuredClone(metadata);
    Object.assign(schema.records[0].fields.t,defect);
    await assert.rejects(load({schema}),/Invalid/);
  }
  await assert.rejects(load({schema:{...metadata,records:metadata.records.slice(1)}}),/Incomplete/);
  await assert.rejects(load({native:false}),/updated browser/);
  console.log('PASS: binary columns survive gzip, HTTP-decoded and offline transports; corrupt data and HTTP errors fail safely');
})().catch(error=>{console.error(error);process.exitCode=1;});
