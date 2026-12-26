/* Browser regressions using Chromium's debugging protocol; no npm dependencies. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const http = require('node:http');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

// Expected counts come from the dataset the page was built from, so the checks survive data updates.
function datasetCounts() {
  const csvPath = path.resolve(__dirname, '../output/oneida_911_records.csv');
  const lines = fs.readFileSync(csvPath, 'utf8').replace(/^﻿/, '').split(/\r?\n/).filter(Boolean);
  const split = line => {
    const out = []; let cur = '', quoted = false;
    for (let i = 0; i < line.length; i++) {
      const ch = line[i];
      if (quoted) { if (ch === '"' && line[i + 1] === '"') { cur += '"'; i++; } else if (ch === '"') quoted = false; else cur += ch; }
      else if (ch === '"') quoted = true; else if (ch === ',') { out.push(cur); cur = ''; } else cur += ch;
    }
    out.push(cur);
    return out;
  };
  const header = split(lines[0]), town = header.indexOf('town'), village = header.indexOf('village');
  const county = header.indexOf('county'), kind = header.indexOf('agency_type'), agency = header.indexOf('agency');
  const categoryColumn=header.indexOf('category'),priorityColumn=header.indexOf('mpds_level'),datetimeColumn=header.indexOf('call_datetime');
  const comparison={towns:{},dates:{}};
  const audit={utica:0,medical:0,fire:new Map(),tentative:0};
  const incident=header.indexOf('incident_cluster_id'), clusterSize=header.indexOf('agencies_in_cluster');
  const precision=header.indexOf('geo_precision');
  const formats={}, formatColumn=header.indexOf('report_format');
  const surgeEvents=['2024-02-28','2024-02-29','2024-07-16','2025-06-22'];
  const surgeStats={all:{},utica:{},fire:{}};
  const surgeDateMs=iso=>Date.parse(iso+'T00:00:00Z');
  const nearSurge=iso=>surgeEvents.some(e=>iso.slice(0,4)===e.slice(0,4) && new Date(surgeDateMs(iso)).getUTCDay()===new Date(surgeDateMs(e)).getUTCDay() && Math.abs(surgeDateMs(iso)-surgeDateMs(e))<=42*86400000);
  const addComparison=(a,f)=>{a.n++;if(f[categoryColumn]==='MEDICAL'){a.medical++;if(f[priorityColumn])a.priority++;if(['D','E'].includes(f[priorityColumn]))a.de++;}a.hours[+f[hourColumn]]++;};
  const comparisonSide=()=>({n:0,medical:0,priority:0,de:0,hours:Array(24).fill(0)});
  const seasonal = {}, seasonalMonday = {};
  const discoveries = {}, localProfiles = {};
  const response = header.indexOf('response_type');
  const officerTypes = new Set(['TRAFFIC STOP','PREMISE CK','AREA CK','CITIZEN STOP','TRAFFIC DETAIL','DETAIL','WATER DETAIL',
    'TOBACCO DETAIL','PARKING SUMMONS','WARRANT','SUMMONS','VEHICLE TRAFFIC LAW']);
  const policeMonths={}, policeDates={}, policeCounts=[0,0,0];
  const medical={hours:Array.from({length:24},()=>Array(7).fill(0)),mondayHours:Array.from({length:24},()=>Array(7).fill(0)),county:[0,0]};
  const adminTypes=/^(DATA|RECORDS CHECK|BACKGROUND INV|PISTOL PERMIT|SORA\b.*|TEST|TRAINING|INTERNAL|DO NOT TAG|POLYGRAPH|PERSONNEL COMP|SUBPOENA SERVED)$/;
  const hourColumn=header.indexOf('hour');
  let total = 0, whitestown = 0, whitesboro = 0;
  const fireUnknownBy = new Map(), hasHome = new Set();
  const outsideBy = new Map();
  const population = { all: { known: 0, unknown: 0, utica: 0 }, years: {} };
  for (const line of lines.slice(1)) {
    const f = split(line); total++;
    if(f[town]==='UTICA' && f[datetimeColumn].startsWith('2026-')){
      audit.utica++;
      if(f[categoryColumn]==='MEDICAL') audit.medical++;
      if(f[categoryColumn]==='FIRE_HAZARD') audit.fire.set(f[incident],+f[clusterSize]);
    }
    if(['','ONEIDA'].includes(f[county]) && ['municipality','street_nearby'].includes(f[precision])) audit.tentative++;
    if(['LOCAL_POLICE','SHERIFF','STATE_POLICE','CAMPUS_POLICE'].includes(f[kind]))
      policeCounts[officerTypes.has(f[response]) ? 0 : adminTypes.test(f[response]) ? 1 : 2]++;
    const callDate=f[datetimeColumn].slice(0,10);
    (formats[callDate] ??= new Set()).add(f[formatColumn]);
    if(nearSurge(callDate)) {
      const q=Math.floor((+f[datetimeColumn].slice(11,13)*60 + +f[datetimeColumn].slice(14,16))/15);
      const service=['LOCAL_POLICE','SHERIFF','STATE_POLICE','CAMPUS_POLICE'].includes(f[kind]) ? 0 : f[kind]==='FIRE' ? 1 : f[kind]==='EMS' ? 2 : 3;
      for(const scope of ['all',...(f[town]==='UTICA' && f[county]==='ONEIDA'?['utica']:[]),...(f[kind]==='FIRE'?['fire']:[])]) {
        const a=surgeStats[scope][callDate] ||= {n:0,bins:Array.from({length:96},()=>Array(4).fill(0)),types:{},agencies:{},destinations:{}};
        a.n++;a.bins[q][service]++;
        (a.types[f[response]] ||= Array(96).fill(0))[q]++;
        (a.agencies[f[agency]] ||= Array(96).fill(0))[q]++;
        const dest=f[town] ? f[town]+(f[county] && f[county]!=='ONEIDA'?' ('+f[county]+' COUNTY)':'') : f[county] && f[county]!=='ONEIDA'? f[county]+' COUNTY (TOWN NOT ASSIGNED)' : 'TOWN/CITY NOT ASSIGNED';
        (a.destinations[dest] ||= Array(96).fill(0))[q]++;
      }
    }
    const discoveryYear=callDate.slice(0,4),discoveryMonth=+callDate.slice(5,7),discoveryDow=(new Date(callDate+'T00:00:00Z').getUTCDay()+6)%7;
    for(const scope of ['all',...(f[town]==='UTICA'?['utica']:[]),...(discoveryDow===0?['monday']:[])]) {
      const byType=(discoveries[scope] ||= {})[discoveryYear] ||= {};
      const c=byType[f[response]] ||= {months:Array(13).fill(0),weekdays:Array(7).fill(0),hours:Array(24).fill(0)};
      c.months[discoveryMonth]++;c.weekdays[discoveryDow]++;c.hours[+f[hourColumn]]++;
    }
    if(f[county]==='ONEIDA' && f[town]) for(const scope of ['all',...(discoveryDow===0?['monday']:[])]) {
      const y=(localProfiles[scope] ||= {})[discoveryYear] ||= {total:0,types:{},places:{}};
      y.total++;y.types[f[response]]=(y.types[f[response]]||0)+1;
      for(const place of ['T:'+f[town],...(f[village]?['V:'+f[town]+'|'+f[village]]:[])]) {
        const a=y.places[place] ||= {total:0,types:{}};a.total++;a.types[f[response]]=(a.types[f[response]]||0)+1;
      }
    }
    addComparison(comparison.dates[callDate] ||= comparisonSide(),f);
    if(['UTICA','ROME'].includes(f[town]))addComparison(comparison.towns[f[town]] ||= comparisonSide(),f);
    if (['FIRE', 'EMS'].includes(f[kind]) && !/nurse navigation/i.test(f[agency])) {
      let a = outsideBy.get(f[agency]);
      if (!a) outsideBy.set(f[agency], a = { known: 0, unknown: 0, towns: new Map(), dests: new Map() });
      const dest = f[county] && f[county] !== 'ONEIDA' ? 'C:' + f[county] : f[town] ? 'T:' + f[town] : '';
      if (!dest) a.unknown++;
      else { a.known++; a.dests.set(dest, (a.dests.get(dest) || 0) + 1);
        if (dest.startsWith('T:')) a.towns.set(dest, (a.towns.get(dest) || 0) + 1); }
    }
    // Dispatch date, not the report's file date: monthly reports cover many days under one report_date.
    const iso = f[datetimeColumn].slice(0, 10), y = iso.slice(0, 4), m = +iso.slice(5, 7);
    if(f[categoryColumn]==='MEDICAL') {
      const level=['','O','A','B','C','D','E'].indexOf(f[priorityColumn]),h=+f[hourColumn];
      assert(level>=0,'Unexpected medical priority code');medical.hours[h][level]++;
      if(new Date(iso+'T00:00:00Z').getUTCDay()===1)medical.mondayHours[h][level]++;
      if(level && f[county]==='ONEIDA' && f[town]) {medical.county[0]++;if(level>=5)medical.county[1]++;}
    }
    for (const stats of [population.all, population.years[y] ||= { known: 0, unknown: 0, utica: 0 }]) {
      if (f[county] === 'ONEIDA' && f[town]) stats.known++;
      else if (!f[county] || f[county] === 'ONEIDA') stats.unknown++;
      if (f[town] === 'UTICA') stats.utica++;
    }
    if(y==='2026' && f[agency]==='Utica Police Department') {
      const hour=+f[hourColumn], hours=policeMonths[m] ||= Array.from({length:24},()=>({n:0,initiated:0})); hours[hour].n++;
      if(officerTypes.has(f[response])) hours[hour].initiated++;
      const day=policeDates[iso] ||= new Array(24).fill(0); day[hour]++;
    }
    for (const stats of [seasonal, ...(new Date(iso + 'T00:00:00Z').getUTCDay() === 1 ? [seasonalMonday] : [])]) {
      const row = stats[y] ||= Array.from({length:13}, () => ({n:0, dates:new Set()}));
      row[m].n++; row[m].dates.add(iso);
    }
    if (f[town] === 'WHITESTOWN') { whitestown++; if (f[village] === 'WHITESBORO') whitesboro++; }
    // "Unknown destination" = no town and not a neighboring county (matches the flows panel).
    const unknown = f[town] === '' && (f[county] === '' || f[county] === 'ONEIDA');
    if (unknown && f[kind] === 'FIRE') fireUnknownBy.set(f[agency], (fireUnknownBy.get(f[agency]) || 0) + 1);
    if (f[town] !== '' && f[county] === 'ONEIDA') hasHome.add(f[agency]);
  }
  // The panel only considers agencies with a home town (at least one dispatch in an Oneida County town).
  let fireUnknown = 0;
  fireUnknownBy.forEach((n, a) => { if (hasHome.has(a)) fireUnknown += n; });
  const plain = stats => Object.fromEntries(Object.entries(stats).map(([y, months]) => [y, months.map(v => ({n:v.n, days:v.dates.size}))]));
  const outside = Object.fromEntries([...outsideBy].filter(([, a]) => a.towns.size).map(([name, a]) => {
    const home = [...a.towns].sort((a, b) => b[1] - a[1])[0][0];
    return [name, { known: a.known, unknown: a.unknown, out: a.known - a.dests.get(home) }];
  }));
  return { total, audit, formats, surgeStats, whitestown, whitesboro, fireUnknown, outside, population, comparison, seasonal:plain(seasonal), seasonalMonday:plain(seasonalMonday), policeMonths, policeDates, policeCounts, medical, discoveries, localProfiles };
}

async function main() {
  // Every launch with a new profile makes Chromium test for a blank Windows password. Windows counts
  // that as a failed sign-in, so a few local runs can lock the account.
  assert(process.platform !== 'win32' || process.env.ALLOW_LOCAL_BROWSER === '1',
    'Run the browser checks with the Actions verify mode. On Windows they can lock your account; set ALLOW_LOCAL_BROWSER=1 to accept that.');
  const root = path.resolve(__dirname, '../docs');
  const server = http.createServer((request, response) => {
    const relative = decodeURIComponent(new URL(request.url, 'http://localhost').pathname).replace(/^\/docs\//, '');
    const filename = path.resolve(root, relative);
    if (!filename.startsWith(root + path.sep)) { response.writeHead(403); response.end(); return; }
    fs.readFile(filename, (error, bytes) => {
      if (error) { response.writeHead(404); response.end(); return; }
      response.setHeader('Content-Type', filename.endsWith('.html') ? 'text/html; charset=utf-8' : 'application/octet-stream');
      response.setHeader('Cache-Control', 'max-age=600');
      response.end(bytes);
    });
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const expected = datasetCounts();
  const fmt = n => n.toLocaleString('en-US');
  const browserPath = process.env.BROWSER_PATH || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'oneida-ui-'));
  const shots = process.env.SCREENSHOT_DIR;
  if (shots) fs.mkdirSync(shots, { recursive: true });
  const browser = spawn(browserPath, ['--headless=new', '--disable-gpu', '--disable-extensions', '--no-first-run',
    '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'], { windowsHide: true, stdio: ['ignore','ignore','pipe'] });
  let spawnError, startupLog = '';
  browser.stderr.on('data', chunk => { startupLog = (startupLog + chunk).slice(-1200); });
  browser.on('error', error => { spawnError = error; });
  const exited = new Promise(resolve => { browser.once('exit', resolve); browser.once('error', resolve); });
  let ws, send;
  const watchdog = setTimeout(() => { console.error('Browser regression check timed out'); browser.kill(); process.exitCode = 1; ws?.close(); }, process.env.GITHUB_ACTIONS ? 900000 : 300000);
  try {
    let target;
    for (let attempt = 0; attempt < 225; attempt++) {
      if (spawnError) throw spawnError;
      if (browser.exitCode !== null) throw new Error('Browser exited during startup ' + browser.exitCode + ' ' + startupLog);
      try {
        // The browser picks a free port and writes it to its own profile, so runs can overlap.
        const port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split(/\r?\n/)[0];
        const tabs = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
        target = tabs.find(t => t.url === 'about:blank');
        if (target) break;
      } catch (_) {}
      await delay(200);
    }
    assert(target, 'Browser startup timed out. ' + startupLog);
    ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
    let sequence = 0;
    const pending = new Map(), errors = [];
    ws.onclose = () => { for (const job of pending.values()) job.reject(new Error('Browser connection closed')); pending.clear(); };
    ws.onmessage = event => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const job = pending.get(message.id);
        if (job) { pending.delete(message.id); message.error ? job.reject(new Error(JSON.stringify(message.error))) : job.resolve(message.result); }
      } else if (message.method === 'Runtime.exceptionThrown') errors.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
      else if (message.method === 'Log.entryAdded' && message.params.entry.source === 'security') errors.push(message.params.entry.text);
      else if (message.method === 'Audits.issueAdded' && message.params.issue.code === 'ContentSecurityPolicyIssue') errors.push(JSON.stringify(message.params.issue.details));
    };
    send = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++sequence;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
    const evaluate = async expression => {
      const result = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      return result.result.value;
    };
    const pageUrl = 'http://127.0.0.1:' + server.address().port + '/docs/index.html';
    // The full report keeps all charts visible for cross-panel keyboard and layout checks.
    let fullReport = false;
    async function navigate(url = pageUrl) {
      if (fullReport) url = url.split('#')[0];
      await send('Page.navigate', { url });
      for (let i = 0; i < 80; i++) {
        if (await evaluate(`document.readyState === 'complete' && !!document.querySelector('#q') && document.querySelector('#load-status')?.hidden && !!document.querySelector('#theme [aria-pressed]')`)) {
          if (fullReport) {
            await evaluate(`document.querySelector('a[href="#report"]').click()`);
            for(let j=0;j<40;j++) {
              if(await evaluate(`document.querySelector('.app').dataset.page === 'report'`)) return;
              await delay(50);
            }
            throw new Error('Full report did not open');
          }
          return;
        }
        await delay(100);
      }
      throw new Error('Page did not initialize: ' + errors.join('\n'));
    }
    await send('Page.enable');
    await send('Runtime.enable');
    // Anything the content policy blocks counts as a page error, on every page visited below.
    await send('Log.enable');
    await send('Audits.enable');
    await send('Network.enable');
    await send('Network.setBlockedURLs', { urls: ['*fonts.googleapis.com*', '*fonts.gstatic.com*', '*cdnjs.cloudflare.com*'] });
    await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await navigate();
    assert.equal(await evaluate(`document.querySelector('#total').textContent`), fmt(expected.total),
      'The map and local CSV totals differ. Rebuild both from the same report manifest before auditing the site.');
    const initialGeometry = await evaluate(`({bottom:document.querySelector('#map').getBoundingClientRect().bottom, height:innerHeight})`);
    assert(initialGeometry.bottom <= initialGeometry.height + 1, 'Desktop map must fit the first screen: ' + JSON.stringify(initialGeometry));
    async function screenshot(name) {
      if (!shots) return;
      const result = await send('Page.captureScreenshot', { format: 'png' });
      fs.writeFileSync(path.join(shots, name + '.png'), Buffer.from(result.data, 'base64'));
    }
    const mapSummary = await evaluate(`({
      bar:parseFloat(document.querySelector('#mapped-fill').style.width),
      share:parseFloat(document.querySelector('#mapped-share').textContent),
      size:parseFloat(getComputedStyle(document.querySelector('#total')).fontSize),
      rank:document.querySelector('#list .row').style.getPropertyValue('--share')
    })`);
    assert(mapSummary.bar>0 && mapSummary.bar<=100 && Math.abs(mapSummary.bar-mapSummary.share)<.051);
    assert(mapSummary.size>=30 && mapSummary.rank==='100%');
    await screenshot('desktop');
    for (const page of ['communities','network','trends','replay','about','overview']) {
      await evaluate(`document.querySelector('.section-nav a[href="#${page}"]').click()`);
      for (let i=0; i<30 && await evaluate(`document.querySelector('.app').dataset.page !== '${page}'`); i++) await delay(50);
      assert.equal(await evaluate(`document.querySelector('.app').dataset.page`),page);
      if (page === 'overview') continue;
      assert(await evaluate(`(()=>{
        const top=document.querySelector('#map-filters').getBoundingClientRect();
        const cards=[...document.querySelectorAll('#patterns > .card')].filter(e=>e.offsetWidth);
        return top.width>0 && cards.length>0 && cards.every(card=>{
          const rect=card.getBoundingClientRect();
          return Math.abs(rect.left-top.left)<1 && Math.abs(rect.right-top.right)<1;
        });
      })()`),page+' panels must line up with filters on desktop');
    }
    await navigate(pageUrl+'?year=2024#network');
    const allLinks = await evaluate(`(()=>{
      document.querySelector('#net-full').click();
      const d=window.oneidaData,r=d.records, agencies=new Set(), clusters=new Map(), pairs=new Set();
      for(let i=0;i<d.total;i++) {
        if (!d.dates[r.d[i]].startsWith('2024')) continue;
        agencies.add(r.u[i]);
        if(r.k[i]<2) continue;
        if(!clusters.has(r.i[i])) clusters.set(r.i[i],new Set());
        clusters.get(r.i[i]).add(r.u[i]);
      }
      for(const group of clusters.values()) for(const a of group) for(const b of group) if(a<b) pairs.add(a+'-'+b);
      const plot=document.querySelector('.net-all');
      const buttons=[...plot.querySelectorAll('.net-node')];
      const drawn=new Set([...plot.querySelectorAll('line')].map(e=>buttons[e.dataset.a].dataset.partner+'-'+buttons[e.dataset.b].dataset.partner));
      return {valid:buttons.length===agencies.size && drawn.size===pairs.size && [...pairs].every(k=>drawn.has(k)),url:location.href};
    })()`);
    assert(allLinks.valid,'Full network should draw every matching agency and pair once');
    assert.equal(new URL(allLinks.url).searchParams.get('network'),'all');
    await navigate(allLinks.url);
    assert(await evaluate(`(()=>{
      const toggle=document.querySelector('#net-group');
      const original=document.querySelectorAll('.net-all line').length;
      const grouped=toggle.checked && document.querySelectorAll('.net-zone').length>1;
      toggle.click();
      const free=!document.querySelector('.net-zone') && document.querySelectorAll('.net-all line').length===original &&
        new URL(location.href).searchParams.get('layout')==='free';
      toggle.click();
      return grouped && free && document.querySelector('.net-zone')!==null && document.querySelectorAll('.net-all line').length===original;
    })()`),'Grouped and free layouts retain all connections');
    assert(await evaluate(`(()=>{
      const method=document.querySelector('#net-method'), count=document.querySelectorAll('.net-all line').length;
      method.value='community'; method.dispatchEvent(new Event('change'));
      const ok=!method.hidden && new URL(location.href).searchParams.get('layout')==='community' &&
        !document.querySelector('#net-community').hidden && document.querySelectorAll('.net-zone').length>1 &&
        document.querySelectorAll('.net-all line').length===count;
      method.value='ties'; method.dispatchEvent(new Event('change'));
      return ok;
    })()`),'Community layout keeps the complete network');
    await evaluate(`document.querySelector('.net-zone button').click()`);
    await delay(120);
    assert(await evaluate(`document.querySelectorAll('.net-names span').length>0`),'Group selection labels agencies');
    assert(await evaluate(`(()=>{
      const plot=document.querySelector('#net-plot'), badges=[...plot.querySelectorAll('.net-names b')];
      const lines=plot.querySelectorAll('line'), nodes=plot.querySelectorAll('.net-node');
      if (!badges.length) return false;
      const badge=badges[0], pair=lines[+badge.dataset.link].dataset;
      badge.dispatchEvent(new PointerEvent('pointermove',{bubbles:true}));
      const tooltip=plot.querySelector('.net-tooltip');
      return !tooltip.hidden && [pair.a,pair.b].every(i=>tooltip.textContent.includes(window.oneidaData.agencies[+nodes[i].dataset.partner])) &&
        badges.every(b=>b.textContent===(+lines[+b.dataset.link].dataset.count).toLocaleString('en-US'));
    })()`),'Full network labels and pair details match edge counts');
    await evaluate(`document.querySelector('#net-controls [data-zoom="reset"]').click()`);
    assert(await evaluate(`!!document.querySelector('.net-all')`));
    assert(await evaluate(`(()=>{
      const plot=document.querySelector('#net-plot');
      const partner=plot.querySelector('.net-node:not(.net-center)');
      partner.focus();
      partner.click();
      return partner.classList.contains('net-center') && partner.querySelector('small')?.textContent.includes('dispatches');
    })()`),'Selected node must refresh its count');
    await evaluate(`document.querySelector('#reset').click()`);
    assert(await evaluate(`!!document.querySelector('.net-all')`),'Reset filters preserves full network mode');
    await navigate(allLinks.url);
    await evaluate(`document.querySelector('#net-local').click()`);
    assert(await evaluate(`document.querySelectorAll('#net-plot line').length===6`));
    console.log('PASS: complete filtered network, shareable view and return to top six');
    const graphStart = await evaluate(`(()=>{
      const plot=document.querySelector('#net-plot');
      plot.scrollIntoView({block:'center',behavior:'instant'});
      const r=plot.querySelector('button.net-node').getBoundingClientRect();
      return {x:r.x+r.width/2,y:r.y+r.height/2,line:plot.querySelector('line').getAttribute('x2'),
        edge:plot.querySelector('.net-edge').style.left, url:location.href};
    })()`);
    const graphDrag = {x:graphStart.x+42,y:graphStart.y+22,button:'left'};
    await send('Input.dispatchMouseEvent',{type:'mousePressed',x:graphStart.x,y:graphStart.y,button:'left',buttons:1,clickCount:1});
    await send('Input.dispatchMouseEvent',{type:'mouseMoved',...graphDrag,buttons:1});
    await send('Input.dispatchMouseEvent',{type:'mouseReleased',...graphDrag,clickCount:1});
    const graphAfter = await evaluate(`(()=>{
      const plot=document.querySelector('#net-plot'), line=plot.querySelector('line'), label=plot.querySelector('.net-edge');
      const moved={line:line.getAttribute('x2'),edge:label.style.left,url:location.href};
      document.querySelector('[data-zoom="in"]').click();
      const zoom=document.querySelector('#net-controls output').textContent;
      document.querySelector('[data-zoom="reset"]').click();
      return {...moved,zoom,reset:line.getAttribute('x2'),count:label.textContent,expected:document.querySelector('#net-list b').textContent};
    })()`);
    assert.equal(graphAfter.url,graphStart.url);
    assert.notEqual(graphAfter.line,graphStart.line);
    assert.notEqual(graphAfter.edge,graphStart.edge);
    assert.equal(graphAfter.zoom,'125%');
    assert.equal(graphAfter.reset,graphStart.line);
    assert.equal(graphAfter.count,graphAfter.expected);
    console.log('PASS: dragging moves a node, edge and count without refocusing, zoom and reset work');
    const network = await evaluate(`(()=>{
      const d=window.oneidaData, r=d.records;
      const center=d.agencies.indexOf(document.querySelector('#net-title').textContent);
      const button=document.querySelector('#net-plot button');
      const partner=+button.dataset.partner;
      const incidents=new Set(), shared=new Set();
      for(let i=0;i<d.total;i++) if(r.u[i]===center && d.dates[r.d[i]].startsWith('2024')) incidents.add(r.i[i]);
      for(let i=0;i<d.total;i++) if(r.u[i]===partner && incidents.has(r.i[i]) && d.dates[r.d[i]].startsWith('2024')) shared.add(r.i[i]);
      const count=document.querySelector('#net-list b').textContent;
      button.click();
      return {count,expected:shared.size,name:d.agencies[partner],title:document.querySelector('#net-title').textContent,url:location.href};
    })()`);
    assert(network.expected>0);
    assert.equal(network.count,fmt(network.expected));
    assert.equal(network.title,network.name);
    assert.equal(new URL(network.url).searchParams.get('agency'),network.name);
    await navigate(network.url);
    assert.equal(await evaluate(`document.querySelector('#net-title').textContent`),network.name);
    const pair = await evaluate(`(()=>{
      document.querySelector('.net-edge').click();
      return [location.href,document.querySelectorAll('#net-path .net-stop').length];
    })()`);
    assert.equal(pair[1],2);
    assert(new URL(pair[0]).searchParams.has('connect'));
    await navigate(pair[0]);
    assert(await evaluate(`document.querySelector('#net-path').innerText.includes('Direct connection')`));
    assert(await evaluate(`(()=>{
      const months=[...document.querySelectorAll('.pair-year button:enabled')];
      const total=Number(document.querySelector('#pair-total').textContent.replaceAll(',',''));
      if (!total || months.reduce((n,m)=>n+Number(m.dataset.count),0)!==total) return false;
      const active=months.find(m=>Number(m.dataset.count)>0);
      active.click();
      const selected=active.getAttribute('aria-pressed')==='true' && !!document.querySelector('.pair-type');
      document.querySelector('[data-all-months]').click();
      return selected && !document.querySelector('.pair-year [aria-pressed=true]');
    })()`),'Monthly incidents reconcile with the selected link and allow drill-down');
    await evaluate(`document.querySelector('#net-clear').click()`);
    assert(await evaluate(`document.querySelector('#net-path').hidden && !location.search.includes('connect=')`));
    await navigate();
    console.log('PASS: network links count unique shared incidents and agency selection survives reload');
    console.log('PASS: desktop panels align with filters across all main pages');
    await navigate();
    assert(await evaluate(`document.querySelector('#span').textContent.includes('missing days')`));
    await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
    assert(await evaluate(`document.querySelector('#map-filters').offsetHeight===0`));
    await evaluate(`document.querySelector('#filter-toggle').click()`);
    assert(await evaluate(`document.querySelector('#map-filters').offsetHeight>0`));
    await evaluate(`document.querySelector('#advanced').click()`);
    assert(await evaluate(`document.querySelector('#exact-day').offsetHeight > 0 && document.documentElement.scrollWidth<=320`));
    await evaluate(`document.querySelector('#advanced').click();document.querySelector('#filter-toggle').click()`);
    for (const [page, target] of Object.entries({communities:'profile-section', network:'network-section', trends:'trend-section', replay:'replay-map', about:'coverage-section', overview:'map'})) {
      await evaluate(`document.querySelector('.section-nav a[href="#${page}"]').click()`);
      for(let i=0;i<30 && await evaluate(`document.querySelector('.app').dataset.page !== '${page}'`);i++) await delay(50);
      assert(await evaluate(`document.getElementById('${target}').offsetWidth > 0 &&
        document.querySelector('.section-nav [aria-current]').hash === '#${page}' &&
        document.querySelector('.main').hidden === ${page!=='overview'} &&
        document.documentElement.scrollWidth<=320`),page);
      if (page === 'communities') {
        await evaluate(`const profilePicker=document.querySelector('#profile-place');profilePicker.value='T:UTICA';profilePicker.dispatchEvent(new Event('change'))`);
      }
      if (page === 'trends') {
        await evaluate(`document.querySelector('#topics a[href="#medical-section"]').click()`);
        for(let i=0;i<30 && await evaluate(`document.querySelector('#medical-section').hidden`);i++) await delay(50);
        assert(await evaluate(`document.querySelector('#medical-section').offsetWidth > 0 &&
          document.querySelector('#trend-section').hidden && new URL(location.href).searchParams.get('place') === 'T:UTICA'`));
      }
    }
    assert.equal(await evaluate(`document.querySelector('#city').value`),'T:UTICA');
    await evaluate(`document.querySelector('#reset').click()`);
    await navigate(pageUrl+'?year=2024#replay');
    const calendarResult = await evaluate(`(()=>{
      const get = id => document.getElementById(id);
      const choose = (id,v) => { get(id).value=v;get(id).dispatchEvent(new Event('change')); };
      get('replay-date-calendar').click();
      choose('day-year','2025');
      const blocked = get('day-grid').querySelectorAll('button:enabled').length === 0;
      choose('day-year','2024');choose('day-month','1');
      const rect=get('day-dialog').getBoundingClientRect();
      get('day-grid').querySelector('[data-iso="2024-02-29"]').click();
      return {blocked, fits:rect.left>=0 && rect.right<=innerWidth, date:new URL(location.href).searchParams.get('replayDate'), closed:!get('day-dialog').open};
    })()`);
    assert.deepEqual(calendarResult,{blocked:true,fits:true,date:'2024-02-29',closed:true});
    await navigate(pageUrl+'?replayDate=2024-02-29#replay');
    assert.equal(await evaluate(`window.oneidaData.dates[+document.getElementById('replay-date').value]`),'2024-02-29');
    await navigate(pageUrl);
    const categories = await evaluate(`[...new Set(window.oneidaData.types.map(t=>t[1]))]`);
    for (const category of categories) {
      await navigate(pageUrl+'?cat='+encodeURIComponent(category));
      assert.equal(await evaluate(`document.querySelector('#cat').value`), category);
    }
    // Unmapped call types are published only on days that have some.
    if (!categories.includes('UNCATEGORIZED')) {
      await navigate(pageUrl+'?cat=UNCATEGORIZED');
      assert.equal(await evaluate(`document.querySelector('#cat').value`),'ALL');
    }
    await evaluate(`document.querySelector('.section-nav a[href="#trends"]').click()`);
    await delay(200);
    await evaluate(`(()=>{const c=document.querySelector('#city');c.value='T:UTICA';c.dispatchEvent(new Event('change'));history.back()})()`);
    for(const view of ['overview','trends']) {
      if(view==='trends') await evaluate('history.forward()');
      for(let i=0;i<40 && await evaluate(`document.querySelector('.app').dataset.page !== '${view}'`);i++) await delay(50);
      assert.equal(await evaluate(`document.querySelector('.app').dataset.page`),view);
      assert.equal(await evaluate(`document.querySelector('#city').value`),'T:UTICA');
    }
    {
    // Real keys and touches: the browser decides what scrolls and where focus goes.
    const press = async (key, code, keyCode, text) => {
      await send('Input.dispatchKeyEvent',{type:'keyDown',key,code,windowsVirtualKeyCode:keyCode,...(text ? {text} : {})});
      await send('Input.dispatchKeyEvent',{type:'keyUp',key,code,windowsVirtualKeyCode:keyCode});
    };
    const enter = () => press('Enter','Enter',13,'\r');
    const touch = (type, ...touchPoints) => send('Input.dispatchTouchEvent',{type,touchPoints:touchPoints.map(([x,y],id)=>({x,y,id}))});
    const swipe = async (from, to) => {
      await touch('touchStart',...from);
      for (let i=1;i<=8;i++) {
        await touch('touchMove',...from.map(([x,y],k)=>[x+(to[k][0]-x)*i/8,y+(to[k][1]-y)*i/8]));
        await delay(20);
      }
      await touch('touchEnd');
      await delay(150);
    };
    const waitFor = async (expression, message) => {
      for (let i=0;i<60;i++) { if (await evaluate(expression)) return; await delay(50); }
      assert.fail(message);
    };
    const graphState = `(()=>{const plot=document.querySelector('#net-plot'),r=plot.getBoundingClientRect();
      return {scroll:scrollY,view:plot.querySelector('.net-layer').style.transform,x:r.left+r.width/2,y:r.top+r.height/2,left:r.left,top:r.top,height:r.height,zoom:document.querySelector('#net-controls output').textContent}})()`;
    const centerGraph = `document.querySelector('#net-plot').scrollIntoView({block:'center',behavior:'instant'})`;

    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:2});
    await navigate(pageUrl+'?year=2024#network');
    const choose = (id, value) => `(()=>{const e=document.querySelector('${id}');e.value='${value}';e.dispatchEvent(new Event('change'))})()`;
    for (const [layout,open] of [['top six','0'],['strongest ties',`document.querySelector('#net-full').click()`],['communities',choose('#net-method','community')],['free',`document.querySelector('#net-group').click()`]]) {
      await evaluate(open);
      for (const focused of [false,true]) {
        await evaluate(centerGraph+`;document.querySelector('#net-plot').${focused ? 'focus({preventScroll:true})' : 'blur()'}`);
        // Start once on an agency and once on the background.
        const spots=await evaluate(`(()=>{const plot=document.querySelector('#net-plot'),r=plot.getBoundingClientRect();
          const mid=[...plot.querySelectorAll('.net-node i')].map(e=>e.getBoundingClientRect()).find(b=>b.top>r.top+r.height*.4 && b.bottom<innerHeight-160);
          return [[mid.left+mid.width/2,mid.top+mid.height/2],[r.left+6,r.top+r.height*.55]]})()`);
        for (const [x,y] of spots) {
          const before=await evaluate(graphState);
          await swipe([[x,y]],[[x+4,y-170]]);
          const after=await evaluate(graphState);
          assert(after.scroll-before.scroll>90,'A vertical swipe must scroll the page: '+JSON.stringify({layout,focused,before,after}));
          assert.equal(after.view,before.view,'A one-finger swipe must not move the graph');
          await evaluate(centerGraph);
        }
      }
      const still=await evaluate(graphState);
      await swipe([[still.x-70,still.y]],[[still.x+40,still.y+3]]);
      assert.equal((await evaluate(graphState)).view,still.view,'One finger must not pan sideways either');
      await delay(300); // Let any momentum end.
      const settled=await evaluate(graphState);
      await swipe([[still.x-40,still.y],[still.x+40,still.y]],[[still.x-40,still.y-60],[still.x+40,still.y-60]]);
      const panned=await evaluate(graphState);
      assert.notEqual(panned.view,still.view,'Two fingers move the graph: '+layout);
      assert.equal(panned.scroll,settled.scroll,'Two fingers must not scroll the page');
      await swipe([[still.x-30,still.y],[still.x+30,still.y]],[[still.x-90,still.y],[still.x+90,still.y]]);
      assert(parseInt((await evaluate(graphState)).zoom)>150,'Two fingers zoom the graph');
    }
    await send('Emulation.setTouchEmulationEnabled',{enabled:false});
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    for (const layout of ['','&network=all']) {
      await navigate(pageUrl+'?year=2024'+layout+'#network');
      await evaluate(centerGraph+`;document.activeElement.blur()`);
      const wheel=async()=>{ const {left,top}=await evaluate(graphState); await send('Input.dispatchMouseEvent',{type:'mouseWheel',x:left+12,y:top+120,deltaX:0,deltaY:-120}); await delay(250); };
      const before=await evaluate(graphState);
      await wheel();
      const passed=await evaluate(graphState);
      assert.equal(passed.zoom,'100%','The wheel must not zoom an unfocused graph');
      assert(passed.scroll<before.scroll,'The wheel must scroll the page over an unfocused graph');
      await evaluate(centerGraph+`;document.querySelector('#net-plot').focus({preventScroll:true})`);
      const held=await evaluate(graphState);
      await wheel();
      const zoomed=await evaluate(graphState);
      assert(parseInt(zoomed.zoom)>100 && zoomed.scroll===held.scroll,'The wheel zooms a focused graph');
    }
    console.log('PASS: one-finger swipes always scroll past the network graph, two fingers move it, and the wheel waits for focus');

    for (const layout of ['','&network=all']) {
      await navigate(pageUrl+'?year=2024'+layout+'#network');
      const next=await evaluate(`(()=>{const row=document.querySelector('#net-list .net-row');row.focus();return window.oneidaData.agencies[+row.dataset.partner]})()`);
      await enter();
      const focus=await evaluate(`({title:document.querySelector('#net-title').textContent,id:document.activeElement.id})`);
      assert.deepEqual(focus,{title:next,id:'net-picker'},'A connection row must hand focus to the agency picker');
    }
    await navigate(pageUrl+'#trends');
    for (let tab=1;tab<4;tab++) {
      const hash=await evaluate(`(()=>{const a=document.querySelectorAll('#topics a')[${tab}];a.focus();return a.hash})()`);
      await enter();
      await waitFor(`location.hash==='${hash}' && document.activeElement.matches('#topics [aria-current]') && document.activeElement.hash==='${hash}'`,'Topic tab must keep focus: '+hash);
    }
    console.log('PASS: keyboard focus survives network connection rows and topic tabs');

    await navigate(pageUrl+'?network=all#network');
    const history=await evaluate(`(()=>{
      const pick=(id,v)=>{const e=document.querySelector(id);e.value=v;e.dispatchEvent(new Event('change'))};
      const status=document.querySelector('#net-status'),said=()=>status.textContent;
      const pressed=()=>document.querySelector('.pair-year [aria-pressed=true]')?.dataset.period;
      pick('#net-target',document.querySelector('#net-list .net-row').dataset.partner);
      const out={direct:said()};
      const month=[...document.querySelectorAll('.pair-year button:enabled')].find(b=>+b.dataset.count>0);month.click();
      out.month=month.dataset.period;out.monthSaid=said();
      pick('#net-min','25');out.kept=pressed();out.detail=document.querySelector('.pair-detail strong').textContent;out.title=month.title;
      document.querySelector('[data-all-months]').click();out.all=pressed();
      out.live=[...document.querySelectorAll('#net-path,#net-path *')].filter(e=>e.hasAttribute('aria-live')||e.getAttribute('role')==='status').length;
      out.role=status.getAttribute('role');
      document.querySelector('#net-clear').click();out.cleared=said();
      return out;
    })()`);
    assert.equal(history.kept,history.month,'Changing the minimum must keep the selected month');
    assert(history.title.startsWith(history.detail));
    assert.equal(history.all,undefined);
    assert.equal(history.live,0,'The pair card must not be announced as a whole');
    assert.equal(history.role,'status');
    assert(history.direct.startsWith('Direct connection between') && history.direct.length<200,history.direct);
    assert(/^\w+ \d{4}: [\d,]+ shared incidents?\.$/.test(history.monthSaid),history.monthSaid);
    assert.equal(history.cleared,'');
    console.log('PASS: the pair history keeps its month across minimums and announces one short summary');

    for (const name of ['constructor','__proto__','toString','hasOwnProperty']) {
      await navigate(pageUrl+'?place='+name+'&compare=place&compareA='+name+'&compareB='+name+'&cat='+name+'&type='+name+'&agency='+name);
      assert.equal(await evaluate(`document.querySelector('#total').textContent`),fmt(expected.total),name);
      assert.deepEqual(await evaluate(`[document.querySelector('#city').value,document.querySelector('#cmp-a').value,document.querySelector('#cmp-b').value,location.search]`),['','T:UTICA','T:ROME',''],name);
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: built-in object names in links are ignored');

    // Panels that were hidden during a change must match a fresh load of the same link once shown.
    const shownPanels=`(()=>{const out={};for(const p of document.querySelectorAll('#patterns > *')){if(!p.offsetWidth)continue;
      if(p.hasAttribute('data-stale'))throw new Error('Stale panel shown: '+p.id);
      const copy=p.cloneNode(true);copy.querySelectorAll('.leaflet-container').forEach(e=>e.remove());
      // Browsers may list the same attributes in a different order.
      for(const e of copy.querySelectorAll('*')){const all=[...e.attributes].sort((a,b)=>a.name<b.name?-1:1);for(const a of all)e.removeAttribute(a.name);for(const a of all)e.setAttribute(a.name,a.value)}
      out[p.id]=copy.innerHTML}return out})()`;
    const views=['communities','standouts-section','population-section','compare-section','flows-section','outside-section','network','trends','time-patterns-section','mix-section','responders-section','medical-section','police-section','replay','surge-section','about','report'];
    const visit=async hash=>{ await evaluate(`location.hash='${hash}'`); await waitFor(`document.querySelector('.app').dataset.page && [...document.querySelectorAll('#patterns > *')].some(p=>p.id==='${hash}' ? p.offsetWidth : document.querySelector('.app').dataset.page==='${hash}')`,'Did not open '+hash); await delay(60); };
    await navigate(pageUrl+'#overview');
    await evaluate(`(()=>{const set=(id,v)=>{const e=document.querySelector(id);e.value=v;e.dispatchEvent(new Event('change'))};
      set('#cat','TRAFFIC');set('#city','T:ROME');document.querySelector('#year [data-v="0"]').click()})()`);
    assert(await evaluate(`[...document.querySelectorAll('#patterns > [data-stale]')].length>10`),'Hidden panels wait to be drawn');
    const link=await evaluate('location.href.split("#")[0]'), late={};
    for (const view of views) { await visit(view); late[view]=await evaluate(shownPanels); }
    assert.equal(await evaluate(`document.querySelectorAll('[data-stale]').length`),0);
    for (const view of views) {
      await navigate(link+'&fresh='+view+'#'+view); await delay(60); // A new query forces a full load.
      const fresh=await evaluate(shownPanels);
      assert.deepEqual(Object.keys(late[view]),Object.keys(fresh),view);
      for (const id in fresh) {
        const [a,b]=[late[view][id],fresh[id]], at=[...b].findIndex((c,i)=>c!==a[i]);
        assert(a===b,view+': '+id+' must match a fresh load: '+a.slice(at-80,at+80)+' <> '+b.slice(at-80,at+80));
      }
    }
    // Every other way in: Back, a map action that changes page, and downloads from the shown panel.
    await navigate(pageUrl+'#overview');
    await visit('trends');
    await evaluate(`(()=>{const e=document.querySelector('#city');e.value='T:UTICA';e.dispatchEvent(new Event('change'));history.back()})()`);
    await waitFor(`document.querySelector('.app').dataset.page==='overview'`,'Back must return to the overview');
    assert.equal(await evaluate(`[...document.querySelectorAll('[data-stale]')].some(p=>p.offsetWidth>0)`),false);
    await evaluate(`document.querySelector('#week-days button:enabled').click();location.hash='surge-section'`);
    await waitFor(`document.querySelector('#surge-section').offsetWidth>0`,'Surge review must open');
    await evaluate(`document.querySelector('#surge-replay').click()`);
    await waitFor(`document.querySelector('#replay-section').offsetWidth>0`,'Replay must open');
    assert.equal(await evaluate(`document.querySelectorAll('#replay-section[data-stale]').length`),0);
    assert(await evaluate(`+document.querySelector('#replay-status').dataset.total>0 && document.querySelector('#replay-date').selectedIndex>=0`));
    console.log('PASS: hidden panels wait for their page and then match a fresh load exactly');

    const contrastOf=`(()=>{
      const canvas=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
      const paint=colors=>{canvas.clearRect(0,0,1,1);for(const c of colors){canvas.fillStyle=c;canvas.fillRect(0,0,1,1)}return [...canvas.getImageData(0,0,1,1).data].slice(0,3)};
      const lum=rgb=>rgb.map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
      return el=>{const layers=[];for(let e=el;e;e=e.parentElement)layers.unshift(getComputedStyle(e).backgroundColor);
        const a=lum(paint(layers)),b=lum(paint([...layers,getComputedStyle(el).color]));return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)};
    })()`;
    await navigate(pageUrl+'?place=T%3AUTICA&agency=Utica%20Fire%20Department#report');
    for (const theme of ['light','dark']) {
      const low=await evaluate(`(()=>{document.querySelector('#theme [data-theme="${theme}"]').click();const contrast=${contrastOf};
        const targets=[...document.querySelectorAll('.cmp-summary thead th,#compare-section .diff b,.rank-row.on small,.rank-row.on .note-sm')];
        if(document.querySelectorAll('.rank-row.on small').length<3||targets.length<6)return ['too few targets'];
        return targets.map(e=>[e.textContent,contrast(e)]).filter(([,r])=>r<4.5)})()`);
      assert.deepEqual(low,[],theme);
    }
    console.log('PASS: comparison headings and selected ranking rows are readable in both themes');

    // Estimates of 0 in older data and null in newer data both mean that no estimate exists.
    for (const missing of ['null','0']) {
      const patched=await send('Page.addScriptToEvaluateOnNewDocument',{source:`const parse=JSON.parse;JSON.parse=function(...args){const d=parse.apply(this,args);if(d&&d.locations){window.noEstimate=[];
        for(const kind of ['intersection','coordinates','street'])for(let i=0,n=0;i<d.locations.length&&n<2;i++)if(d.locations[i][4]===kind){d.locations[i][5]=${missing};window.noEstimate.push(i);n++}}return d}`});
      await navigate(pageUrl);
      const shown=await evaluate(`(async()=>{
        const d=window.oneidaData,texts=[];
        for(const li of window.noEstimate) {
          const l=d.locations[li];
          if(!l[2]) continue;
          const q=document.querySelector('#q');q.value=l[2];q.dispatchEvent(new Event('input'));
          const option=document.querySelector('#sugg [data-i="'+li+'"]');if(!option)continue;option.click();
          const row=[...document.querySelectorAll('.point-details > ol > li')].find(e=>e.querySelector('b').textContent.startsWith(l[2]+':'));
          if(row)texts.push(row.querySelector('.location-uncertainty').textContent);
          document.querySelector('#chart-help-close').click();
        }
        let blob;const create=URL.createObjectURL,click=HTMLAnchorElement.prototype.click,csv=[];
        try{URL.createObjectURL=b=>{blob=b;return 'blob:review'};HTMLAnchorElement.prototype.click=()=>{};
          for(const id of ['dl-dispatches','dl-places']){document.getElementById(id).click();
            const lines=(await blob.text()).split('\\r\\n').map(line=>line.match(/("([^"]|"")*"|[^,]*)(,|$)/g).map(f=>f.replace(/,$/,''))),at=lines[0].indexOf('modeled_expected_error_m'),kind=lines[0].indexOf('location_precision');
            csv.push([lines.slice(1).filter(f=>['intersection','coordinates'].includes(f[kind])).every(f=>f[at]===''),lines.slice(1).some(f=>f[at]==='0'),lines.slice(1).some(f=>+f[at]>0)])}
        }finally{URL.createObjectURL=create;HTMLAnchorElement.prototype.click=click}
        return {texts,csv};
      })()`);
      await send('Page.removeScriptToEvaluateOnNewDocument',{identifier:patched.identifier});
      assert(shown.texts.length && shown.texts.every(t=>t.startsWith('No validated incident distance-error estimate')),missing+': '+shown.texts);
      assert.deepEqual(shown.csv,[[true,false,true],[true,false,true]],'Missing estimates are blank in downloads');
    }
    console.log('PASS: placements without an estimate say so and stay blank in downloads');

    // The July 15, 2025 system change must not read as a change in activity.
    await navigate(pageUrl);
    const change=await evaluate(`(()=>{
      const d=window.oneidaData,r=d.records,rows=[{},{}];
      for(let i=0;i<d.total;i++){const side=rows[r.p[i]?0:1];side[r.t[i]]=(side[r.t[i]]||0)+1}
      const gone=Object.keys(rows[0]).filter(t=>!rows[1][t]&&d.types[t][1]!=='MEDICAL').sort((a,b)=>rows[0][b]-rows[0][a]);
      return {count:gone.length,type:d.types[gone[0]],note:document.querySelector('#trend-section [data-change-note]').textContent,about:document.querySelector('#about').textContent}
    })()`);
    if (change.count) {
      assert(change.note.includes(' '+fmt(change.count)+' non-medical call types') && change.note.includes('dropped or renamed'),change.note);
      assert(change.about.includes(change.note));
      const [type,category]=change.type;
      await navigate(pageUrl+'?compare=year&compareA=2024&compareB=2026#compare-section');
      const mixed=await evaluate(`document.querySelector('#cmp-out').innerText`);
      assert(mixed.includes('not directly comparable') && mixed.includes('are left out'));
      assert(!mixed.split('Biggest differences')[1]?.toUpperCase().includes(type));
      await navigate(pageUrl+'?compare=year&compareA=2024&compareB=2026&type='+encodeURIComponent(type)+'#compare-section');
      assert((await evaluate(`document.querySelector('[data-change-warning]').innerText`)).includes('appears only in reports before'));
      await navigate(pageUrl+'?compare=year&compareA=2024&compareB=2026&cat='+category+'#compare-section');
      assert(/include [\d,]+ call types in this selection/.test(await evaluate(`document.querySelector('[data-change-warning]').innerText`)));
      for (const year of [2024,2026]) {
        await navigate(pageUrl+'?year='+year+'#standouts-section');
        const standouts=await evaluate(`({note:document.querySelector('#so-sub').textContent,names:[...document.querySelectorAll('#so .nm')].map(e=>e.textContent.toUpperCase())})`);
        assert(standouts.note.includes('reporting change are hidden'));
        assert(!standouts.names.includes(type),year+': '+standouts.names);
      }
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: call types that vanish with the reporting change are counted from the data and kept out of comparisons across it');
    // The checks below continue at phone width in the default theme.
    await evaluate(`document.querySelector('#theme [data-theme="auto"]').click()`);
    await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
    }
    await navigate(pageUrl+'?date=2024-07-16#time-patterns-section');
    await evaluate(`document.querySelector('#heat [data-k="dow:0"]').click()`);
    assert.equal(await evaluate(`document.querySelector('#report-date').value`),'-1');
    await navigate(pageUrl);
    fullReport = true;
    await screenshot('mobile-overview');
    const covered=Object.keys(expected.comparison.dates).sort();
    const spanDays=(Date.parse(covered.at(-1))-Date.parse(covered[0]))/86400000+1;
    assert(await evaluate(`document.querySelector('#mobile-status').innerText.includes('${fmt(covered.length)} of ${fmt(spanDays)} days covered')`));
    assert.equal(await evaluate(`document.querySelector('#s-approx').textContent`),fmt(expected.audit.tentative));
    await navigate(pageUrl+'?year=2026&place=T%3AUTICA&cat=MEDICAL');
    const filteredAudit=await evaluate(`[...document.querySelectorAll('#active-summary,#so-sub,#total')].map(e=>e.innerText)`);
    assert.match(filteredAudit[0],/Utica.*2026.*medical/i);
    assert.equal(filteredAudit[1],fmt(expected.audit.medical));
    assert(filteredAudit[2].includes(fmt(expected.audit.utica)) && filteredAudit[2].includes(fmt(expected.total)));
    assert(await evaluate(`document.querySelector('#active-summary').offsetHeight>0 && document.documentElement.scrollWidth<=320`));
    await screenshot('filtered-mobile');
    await navigate(pageUrl+'?year=2026&place=T%3AUTICA&cat=FIRE_HAZARD');
    const share=100*[...expected.audit.fire.values()].filter(k=>k>1).length/expected.audit.fire.size;
    const display=await evaluate(`document.querySelector('#resp-kpis .kpi:last-child b').textContent`);
    if(share>0 && share<1) assert.equal(display,share<0.1?'<0.1%':share.toFixed(1)+'%');
    await navigate(pageUrl+'?year=2026&day=mon');
    assert(await evaluate(`document.querySelector('#avg-key').hidden && !document.querySelector('#trend-detail-2026').innerText.includes('average')`));
    await navigate(pageUrl);
    assert(await evaluate(`document.querySelector('#trend-detail-2024').innerText.includes('4 of 7 days')`));
    const peakCheck = await evaluate(`(()=>{
      const d=window.oneidaData, counts=new Array(d.dates.length).fill(0);
      for(const day of d.records.d) counts[day]++;
      const peak=document.querySelector('.trend-peak');
      const expected=counts.indexOf(Math.max(...counts.slice(0,d.yearDays[0])));
      peak.click();
      const selected=new URL(location.href).searchParams.get('date');
      document.querySelector('.trend-peak').click();
      return selected===d.dates[expected] && !new URL(location.href).searchParams.has('date')
        && document.querySelectorAll('.trend-head').length===d.years.length
        && document.querySelectorAll('#trend .missing-days').length>0;
    })()`);
    assert(peakCheck,'Trend peak filters and clears the busiest day and gaps are marked');
    await navigate(pageUrl);
    console.log('PASS: audit examples match source counts, filter scope and partial windows');

    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    console.log('PASS: initial page works with external fonts and CDN blocked');
    for (const width of [1440,320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width===320});
      for (const [street,precision] of [['LENOX AVE','street'],['CAROLYN COURTS APTS A - N','municipality'],['BUSH RD','street_nearby'],['PARK DRIVE MNR 2','landmark']]) {
        await navigate();
        const result = await evaluate(`(()=>{
          const d=window.oneidaData,li=d.locations.findIndex(l=>l[2]===${JSON.stringify(street)} && l[4]===${JSON.stringify(precision)}),loc=d.locations[li];
          const q=document.querySelector('#q');q.value=loc[2];q.dispatchEvent(new Event('input'));
          const option=[...document.querySelectorAll('#sugg [data-i]')].find(e=>+e.dataset.i===li);option.click();
          const row=[...document.querySelectorAll('.point-details > ol > li')].find(e=>e.querySelector('b').textContent.startsWith(loc[2]+':'));
          const box=document.querySelector('#chart-help-dialog').getBoundingClientRect();
          const expected=loc[5]>=1000?(loc[5]/1000).toFixed(1)+' km':Math.round(loc[5]/10)*10+' m';
          return {text:row.querySelector('.location-uncertainty').textContent,expected,left:box.left,right:box.right,width:innerWidth};
        })()`);
        if(precision==='landmark') {
          assert(result.text.includes('No validated incident distance-error estimate'),result.text);
          assert(!result.text.includes('0 m'),result.text);
        } else {
          assert(result.text.includes('Modeled mean straight-line distance: '+result.expected),result.text);
          assert(result.text.includes('not measured incident accuracy'),result.text);
          if(precision==='municipality') assert(result.text.includes('uniformly spread across the municipality'),result.text);
        }
        assert(result.left>=0 && result.right<=result.width,result.text);
      }
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate();
    console.log('PASS: selected street, tentative and grouped municipality points show their model distances; facilities do not invent accuracy, on desktop and mobile');

    const documentedSurges=['2024-02-28','2024-02-29','2024-07-16','2025-06-22'];
    const formatOf=iso=>[...expected.formats[iso]].sort().join('');
    const referenceDates=iso=>Object.keys(expected.comparison.dates).filter(d=>formatOf(d)===formatOf(iso) && d!==iso && !documentedSurges.includes(d) && d.slice(0,4)===iso.slice(0,4) && new Date(d+'T00:00:00Z').getUTCDay()===new Date(iso+'T00:00:00Z').getUTCDay() && Math.abs(Date.parse(d)-Date.parse(iso))<=42*86400000).sort();
    async function checkSurge(date,scope='all') {
      const refs=referenceDates(date),stats=expected.surgeStats[scope],a=stats[date],bins=a?.bins||Array.from({length:96},()=>Array(4).fill(0));
      assert.deepEqual(await evaluate(`document.querySelector('#surge-reference-dates').dataset.dates.split(',').filter(Boolean).sort()`),refs);
      assert.equal(await evaluate(`+document.querySelector('#surge-kpis').dataset.total`),a?.n||0);
      assert.equal(await evaluate(`+document.querySelector('#surge-kpis').dataset.referenceMean`),refs.reduce((n,d)=>n+(stats[d]?.n||0),0)/refs.length);
      const timeline=await evaluate(`[...document.querySelectorAll('[data-surge-table-bin]')].map(tr=>[...tr.querySelectorAll('td')].map(td=>td.textContent.replaceAll(',','')))`);
      assert.equal(timeline.length,96);
      timeline.forEach((row,q)=>{
        assert.deepEqual(row.slice(0,4).map(Number),bins[q],date+' quarter '+q);
        assert.equal(+row[4],bins[q].reduce((s,n)=>s+n,0));
        const mean=refs.reduce((s,d)=>s+(stats[d]?.bins[q].reduce((n,v)=>n+v,0)||0),0)/refs.length;
        assert(Math.abs(+row[5]-mean)<=.051,date+' reference quarter '+q);
      });
      return {a,refs,stats,bins};
    }
    for(const date of documentedSurges) {
      await navigate(pageUrl+'?surge='+date+'&surgeAt=64');await checkSurge(date);
    }
    for(const [scope,query] of [['utica','&place=T:UTICA'],['fire','&responder=FIRE']]) {
      await navigate(pageUrl+'?surge=2024-07-16&surgeAt=64'+query);await checkSurge('2024-07-16',scope);
    }
    await navigate(pageUrl+'?surge=2024-07-16&surgeAt=64&year=2026&month=3&day=mon&hour=7');
    const surgeExpected=await checkSurge('2024-07-16');
    assert((await evaluate(`document.querySelector('#surge-section').textContent`)).includes("time filters are separate"));
    for(const mode of ['interval','cumulative','day']) {
      await evaluate(`(()=>{const s=document.querySelector('#surge-scope');s.value='${mode}';s.dispatchEvent(new Event('change'))})()`);
      const start=mode==='interval'?64:0,end=mode==='day'?95:64;
      const n=surgeExpected.bins.slice(start,end+1).flat().reduce((a,b)=>a+b,0);
      assert.equal(await evaluate(`+document.querySelector('#surge-window-summary').dataset.total`),n);
      const mean=surgeExpected.refs.reduce((s,d)=>s+(surgeExpected.stats[d]?.bins.slice(start,end+1).flat().reduce((a,b)=>a+b,0)||0),0)/surgeExpected.refs.length;
      assert.equal(await evaluate(`+document.querySelector('#surge-window-summary').dataset.referenceMean`),mean);
      const types=await evaluate(`[...document.querySelectorAll('[data-surge-type]')].map(tr=>({type:tr.dataset.surgeType,n:+tr.dataset.count,mean:+tr.dataset.reference}))`);
      for(const t of types) {
        assert.equal(t.n,surgeExpected.a.types[t.type].slice(start,end+1).reduce((a,b)=>a+b,0));
        assert.equal(t.mean,surgeExpected.refs.reduce((s,d)=>s+(surgeExpected.stats[d]?.types[t.type]?.slice(start,end+1).reduce((a,b)=>a+b,0)||0),0)/surgeExpected.refs.length);
      }
      for(const panel of ['agencies','towns']) {
        const button='#surge-all-'+panel;
        await evaluate(`if(!document.querySelector('${button}').hidden && document.querySelector('${button}').getAttribute('aria-expanded')==='false')document.querySelector('${button}').click()`);
        const actual=await evaluate(`[...document.querySelectorAll('#surge-${panel} tbody tr')].map(tr=>[tr.cells[0].textContent.toUpperCase(),+tr.cells[1].textContent.replaceAll(',','')])`);
        const source=panel==='agencies'?surgeExpected.a.agencies:surgeExpected.a.destinations;
        const target=Object.fromEntries(Object.entries(source).map(([name,values])=>[name.toUpperCase(),values.slice(start,end+1).reduce((a,b)=>a+b,0)]).filter(([,n])=>n));
        assert.deepEqual(Object.fromEntries(actual),target,panel+' '+mode);
      }
    }
    const surgeCsv=await evaluate(`(async()=>{let blob;const create=URL.createObjectURL,click=HTMLAnchorElement.prototype.click;try{URL.createObjectURL=b=>{blob=b;return 'blob:review'};HTMLAnchorElement.prototype.click=function(){};document.querySelector('#surge-download').click();return await blob.text()}finally{URL.createObjectURL=create;HTMLAnchorElement.prototype.click=click}})()`);
    assert.equal(surgeCsv.trim().split(/\r?\n/).length,97);
    assert.equal(surgeCsv.trim().split(/\r?\n/).slice(1).reduce((sum,line)=>sum+Number(line.split(',')[7]),0),surgeExpected.a.n);
    assert(surgeCsv.includes('reference_dates,place_filter,category_filter') && surgeCsv.includes(surgeExpected.refs.join(';')));
    const review2026=Object.keys(expected.comparison.dates).find(d=>d.startsWith('2026'));
    await navigate(pageUrl+'?surge='+review2026+'&year=2024');
    assert.equal(await evaluate(`+document.querySelector('#surge-kpis').dataset.total`),expected.comparison.dates[review2026].n);
    assert(await evaluate(`!document.querySelector('#surge-report-warning').hidden && document.querySelector('#surge-report-warning').getBoundingClientRect().height>0`));
    await navigate(pageUrl+'?surge=2025-06-22&year=2026&month=3&day=mon&hour=7&place=T:ROME');
    await evaluate(`document.querySelector('#surge-explore').click()`);
    assert.equal(await evaluate(`new URL(location.href).searchParams.get('date')`),'2025-06-22');
    assert.equal(await evaluate(`new URL(location.href).searchParams.get('place')`),'T:ROME');
    assert(!await evaluate(`['hour','month','day'].some(k=>new URL(location.href).searchParams.has(k))`));
    // All current dates have enough references: simulate extra annotated exclusions to test 2 and 0 eligible dates.
    const excludedReferences=[...referenceDates('2024-07-16').slice(2),...referenceDates('2024-02-28')];
    const sparseInjection=await send('Page.addScriptToEvaluateOnNewDocument',{source:`const parse=JSON.parse;JSON.parse=function(...args){const d=parse.apply(this,args);if(d&&d.records&&d.weatherEvents)d.weatherEvents.push({id:'test-exclusions',label:'Test reference exclusions',dates:${JSON.stringify(excludedReferences)}});return d}`});
    for(const [date,count] of [['2024-07-16',2],['2024-02-28',0]]) {
      await navigate(pageUrl+'?surge='+date);
      assert.equal(await evaluate(`document.querySelector('#surge-reference-dates').dataset.dates.split(',').filter(Boolean).length`),count);
      assert.equal(await evaluate(`document.querySelector('#surge-kpis').dataset.referenceMean`),'');
      assert((await evaluate(`document.querySelector('#surge-reference').textContent`)).includes('unavailable'));
      assert((await evaluate(`document.querySelector('[data-surge-table-bin] td:last-child').textContent`)).includes('Unavailable'));
    }
    await send('Page.removeScriptToEvaluateOnNewDocument',{identifier:sparseInjection.identifier});
    const absentSurgeType=await evaluate(`window.oneidaData.types.map(t=>t[0]).find(t=>!${JSON.stringify(Object.keys(surgeExpected.a.types))}.includes(t))`);
    await navigate(pageUrl+'?surge=2024-07-16&type='+encodeURIComponent(absentSurgeType));
    assert.equal(await evaluate(`+document.querySelector('#surge-kpis').dataset.total`),0);
    assert(await evaluate(`document.querySelector('#surge-replay').disabled`));
    assert.equal(await evaluate(`+document.querySelector('#surge-window-summary').dataset.total`),0);
    await navigate(pageUrl+'?surge=2024-07-16&surgeAt=64&surgeScope=cumulative');
    await evaluate(`document.querySelector('#surge-seek').focus()`);
    await send('Input.dispatchKeyEvent',{type:'keyDown',key:'ArrowRight',code:'ArrowRight',windowsVirtualKeyCode:39});
    await send('Input.dispatchKeyEvent',{type:'keyUp',key:'ArrowRight',code:'ArrowRight',windowsVirtualKeyCode:39});
    assert.equal(await evaluate(`new URL(location.href).searchParams.get('surgeAt')`),'65');
    const surgeLink=await evaluate('location.href');await navigate(surgeLink);
    assert.equal(await evaluate(`document.querySelector('#surge-seek').value`),'65');
    assert.equal(await evaluate(`document.querySelector('#surge-scope').value`),'cumulative');
    await evaluate(`document.querySelector('#surge-replay').click()`);
    assert.equal(await evaluate(`+document.querySelector('#replay-seek').value`),65*900);
    assert.equal(await evaluate(`document.querySelector('#replay-play').getAttribute('aria-pressed')`),'false');
    assert.equal(await evaluate(`new URL(location.href).searchParams.get('date')`),'2024-07-16');
    assert(!await evaluate(`['hour','month','day'].some(k=>new URL(location.href).searchParams.has(k))`));
    for(const [width,height,mobile] of [[1440,900,false],[390,844,true],[320,844,true]]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile});
      for(const theme of ['light','dark']) {
        await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click();document.querySelector('#surge-section').scrollIntoView({behavior:'instant',block:'start'})`);
        assert(await evaluate(`(()=>{const e=document.querySelector('#surge-section'),r=e.getBoundingClientRect(),c=document.querySelector('#surge-chart');return document.documentElement.scrollWidth<=innerWidth && e.scrollWidth<=e.clientWidth && c.scrollWidth<=c.clientWidth && r.left>=0 && r.right<=innerWidth && document.querySelector('#surge-seek').getBoundingClientRect().height>=44})()`),'Surge review and full-day timeline fit '+width+' '+theme);
        await screenshot('surge-'+width+'-'+theme);
        await evaluate(`document.querySelector('#surge-chart').scrollIntoView({behavior:'instant',block:'center'})`);
        await screenshot('surge-chart-'+width+'-'+theme);
        await evaluate(`document.querySelector('.surge-columns').scrollIntoView({behavior:'instant',block:'start'})`);
        await screenshot('surge-details-'+width+'-'+theme);
      }
    }
    await evaluate(`document.querySelector('#reset').click()`);
    assert(!await evaluate(`new URL(location.href).searchParams.has('surge')`));
    assert.deepEqual(errors,[]);
    console.log('PASS: surge review quarter-hour counts, reference dates/means, filters, detail windows, types, agencies, towns, CSV, sparse coverage, keyboard sharing and paused replay match independent CSV evidence');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});await navigate(pageUrl);

    if (await evaluate(`!!document.querySelector('#stories-section')`)) {
    async function checkDiscoveries(scope='all',requireSome=true) {
      const ids=await evaluate(`[...document.querySelectorAll('#story-list [data-story]')].map(b=>b.dataset.story)`);
      if(requireSome)assert(ids.length>0,'Broad selections should produce supported local discoveries');
      for(const id of ids) {
        await evaluate(`document.querySelector('#story-list [data-story='+CSS.escape(${JSON.stringify(id)})+']').click()`);
        const [kind,y,type,...placeParts]=id.split('|'),place=placeParts.join('|');
        assert.equal(kind,'place','Discoveries should focus on local differences');
        const c=expected.localProfiles[scope][y],here=c.places[place];
        assert(here,'Discovery place must exist in the CSV');
        const wanted=[{n:here.types[type]||0,d:here.total},{n:(c.types[type]||0)-(here.types[type]||0),d:c.total-here.total}];
        const actual=await evaluate(`({bars:[...document.querySelectorAll('#story-bars [data-count]')].map(b=>({n:+b.dataset.count,d:+b.dataset.denominator})),mappedTotal:+document.querySelector('#story-map-note').dataset.total})`);
        assert.deepEqual(actual.bars,wanted,'Local shares must match independent CSV counts: '+id);
        assert.equal(actual.mappedTotal,wanted[0].n,'Map evidence must retain every local dispatch');
        assert(wanted.every(v=>v.n>=50));assert(wanted[0].d>=500&&wanted[1].d>=1000);
        assert((wanted[0].n/wanted[0].d)/(wanted[1].n/wanted[1].d)>=1.5);
        assert(100*(wanted[0].n/wanted[0].d-wanted[1].n/wanted[1].d)>=1);
      }
      return {ids};
    }
    await checkDiscoveries();
    assert((await evaluate(`[...document.querySelectorAll('#story-list [data-story]')].map(b=>b.dataset.story.split('|')[2])`)).every(t=>!['ASSIST','EMS CALL','FIREWORKS','BUILDING INSPECTION','PARKING SUMMONS','SUMMONS','TRAFFIC STOP'].includes(t)&&!t.includes('TRANSFER')),'Routine discoveries are hidden by default');
    const savedStory=await evaluate(`document.querySelector('#story-detail').dataset.story`);
    const discoveryUrl=await evaluate(`location.href`);
    assert.equal(new URL(discoveryUrl).searchParams.get('story'),savedStory,'Selecting a discovery must create a shared view');
    await navigate(discoveryUrl);
    assert.equal(await evaluate(`document.querySelector('#story-detail').dataset.story`),savedStory,'Shared discovery restores evidence');
    const typeFiltered=new URL(discoveryUrl);typeFiltered.searchParams.set('type',savedStory.split('|')[2]);
    await navigate(typeFiltered.href);
    await checkDiscoveries();
    assert.equal(await evaluate(`document.querySelector('#story-detail').dataset.story`),savedStory,'Type filters preserve all-dispatch denominators');
    const peakCount=await evaluate(`+document.querySelector('#story-bars [data-count]').dataset.count`);
    await evaluate(`document.querySelector('#story-explore').click()`);
    assert.equal(await evaluate(`document.querySelector('#total').textContent`),fmt(peakCount),'Explore applies exactly the peak selection');
    await navigate(pageUrl+'?place=T:UTICA');
    await checkDiscoveries();
    await navigate(pageUrl+'?place='+encodeURIComponent('V:WHITESTOWN|WHITESBORO'));
    await checkDiscoveries('all',false);
    await navigate(pageUrl+'?year=2024&day=mon');
    await checkDiscoveries('monday',false);

    await navigate(pageUrl+'?year=2025');
    assert.equal(await evaluate(`document.querySelectorAll('#story-list [data-story]').length`),0,'Sparse year coverage must suppress local discoveries');
    await navigate(pageUrl+'?storyRoutine=1');
    assert(await evaluate(`document.querySelector('#story-routine').checked`));
    await checkDiscoveries();
    assert.equal(new URL(await evaluate(`location.href`)).searchParams.get('storyRoutine'),'1','Routine preference survives sharing');
    await evaluate(`document.querySelector('#reset').click()`);
    assert(!await evaluate(`document.querySelector('#story-routine').checked`),'Reset restores routine suppression');
    await navigate(pageUrl+'?date='+Object.keys(expected.comparison.dates)[0]);
    assert.equal(await evaluate(`document.querySelectorAll('#story-list [data-story]').length`),0,'Single-day filters must not invent discoveries');
    assert(await evaluate(`document.querySelector('#story-detail').getBoundingClientRect().height===0`),'Empty evidence is hidden');
    await navigate();
    for(const width of [1440,320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width===320});
      for(const theme of ['light','dark']) {
        await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click();document.querySelector('#stories-section').scrollIntoView({block:'start',behavior:'instant'})`);
        await delay(150);
        assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth+1`),'Discovery panel must fit mobile');
        await screenshot('discoveries-'+width+'-'+theme);
        await evaluate(`document.querySelector('#story-detail').scrollIntoView({block:'start',behavior:'instant'})`);
        await screenshot('discovery-evidence-'+width+'-'+theme);
      }
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: local discovery shares match CSV with disjoint county baselines; routine preference, coverage, exploration, sharing, filters and mobile themes work');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate();

    } else {
      assert.equal(await evaluate(`document.querySelectorAll('#stories-section,.section-nav a[href="#stories-section"],button[data-chart-help="stories-section"]').length`),0);
      await navigate(pageUrl+'?year=2024&story=legacy&storyRoutine=1');
      assert.equal(await evaluate(`document.querySelector('#total').textContent`),fmt(Object.entries(expected.comparison.dates).filter(([d])=>d.startsWith('2024-')).reduce((n,[,v])=>n+v.n,0)));
      assert(!new URL(await evaluate(`location.href`)).searchParams.has('story'));
      assert(!new URL(await evaluate(`location.href`)).searchParams.has('storyRoutine'));
      assert.deepEqual(errors,[]);
      console.log('PASS: Find the story is disabled; legacy discovery links do not activate hidden controls');
      await navigate();
    }

    const replayDay = await evaluate(`(()=>{const s=document.querySelector('#replay-date'),d=window.oneidaData;return d.dates[+s.value]})()`);
    const replayExpected = expected.comparison.dates[replayDay];
    assert(replayExpected, 'Replay date must exist in the independent CSV');
    assert.equal(await evaluate(`+document.querySelector('#replay-status').dataset.total`), replayExpected.n);
    const hourCounts = await evaluate(`[...document.querySelectorAll('#replay-hours button')].map(b=>Number(b.title.split(': ').at(-1).replaceAll(',','').split(' ')[0]))`);
    assert.deepEqual(hourCounts, replayExpected.hours, 'Replay hourly counts must match CSV');
    await evaluate(`document.querySelector('#replay-section').scrollIntoView({block:'start'});document.querySelector('#replay-seek').value=86400;document.querySelector('#replay-seek').dispatchEvent(new Event('input'))`);
    assert.equal(await evaluate(`+document.querySelector('#replay-status').dataset.elapsed`), replayExpected.n, 'End of day includes all dispatches');
    assert.equal(await evaluate(`document.querySelector('#replay-clock').textContent`), '24:00');
    const feed = await evaluate(`(()=>{const d=window.oneidaData,read=(key,Type)=>d.records[key],z=read('z',Uint32Array),p=read('p',Uint8Array);return [...document.querySelectorAll('#replay-feed li[data-record]')].map(e=>({seconds:z[+e.dataset.record],precise:p[+e.dataset.record],text:e.querySelector('time').textContent}))})()`);
    assert(feed.length > 0 && feed.length <= 12);
    assert(feed.every((f,i)=>i===0 || f.seconds<=feed[i-1].seconds),'Feed must show newest first');
    assert(feed.every(f=>f.precise ? /:\d\d:\d\d/.test(f.text) : f.text.includes('minute precision')),'Replay must preserve timestamp precision');
    await evaluate(`document.querySelector('#replay-restart').click();document.querySelector('#replay-hours [data-replay-hour="12"]').click()`);
    assert.equal(await evaluate(`document.querySelector('#replay-clock').textContent`), '12:00');
    assert.equal(await evaluate(`document.querySelector('#replay-play').getAttribute('aria-pressed')`), 'false');
    await delay(150);
    await evaluate(`document.querySelector('#replay-play').click()`);
    await delay(650);
    assert.equal(await evaluate(`document.querySelector('#replay-play').textContent`), 'Pause');
    assert.notEqual(await evaluate(`document.querySelector('#replay-clock').textContent`), '12:00','Playback advances simulated time');
    await evaluate(`document.querySelector('#replay-play').click()`);
    const pausedClock = await evaluate(`document.querySelector('#replay-clock').textContent`);
    await delay(350);
    assert.equal(await evaluate(`document.querySelector('#replay-clock').textContent`),pausedClock,'Pause stops playback');
    await evaluate(`document.querySelector('#replay-play').click();document.querySelector('#flows-section').scrollIntoView({block:'start'})`);
    await delay(250);
    assert.equal(await evaluate(`document.querySelector('#replay-play').getAttribute('aria-pressed')`),'false','Playback pauses offscreen');
    await evaluate(`document.querySelector('#replay-section').scrollIntoView({block:'start'})`);
    await delay(150);
    await evaluate(`document.querySelector('#replay-seek').value=86400;document.querySelector('#replay-seek').dispatchEvent(new Event('input'));document.querySelector('#replay-feed [data-replay-record]')?.click()`);
    assert((await evaluate(`document.querySelector('#replay-map').innerText`)).includes('not a verified incident site') || (await evaluate(`document.querySelector('#replay-map').innerText`)).includes('estimated') || (await evaluate(`document.querySelector('#replay-map .leaflet-popup')?.textContent || ''`)).length>0,'Feed opens location details');
    await send('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});
    for (const width of [1440,320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width===320});
      for (const theme of ['light','dark']) {
        await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click();document.querySelector('#replay-section').scrollIntoView({block:'start'})`);
        await delay(120);
        const layout = await evaluate(`(()=>{const c=document.querySelector('#replay-section').getBoundingClientRect(),m=document.querySelector('#replay-map').getBoundingClientRect(),s=document.querySelector('#replay-date').getBoundingClientRect();return {scroll:document.documentElement.scrollWidth,width:innerWidth,card:c.width,map:m.width,selectRight:s.right,cardRight:c.right}})()`);
        assert(layout.scroll<=layout.width+1,'Replay must fit mobile viewport: '+JSON.stringify(layout));
        assert(layout.selectRight<layout.cardRight,'Replay date selector must stay inside its card');
        assert(layout.map>200 && layout.map<=layout.card,'Replay map remains usable');
        await evaluate(`document.querySelector('#replay-feed [data-replay-record]')?.click()`);
        await delay(300);
        const popupFit=await evaluate(`(()=>{const m=document.querySelector('#replay-map').getBoundingClientRect(),p=document.querySelector('#replay-map .leaflet-popup')?.getBoundingClientRect();return p && p.left>=m.left && p.right<=m.right})()`);
        assert(popupFit,'Replay location popup must fit its map at '+width+'px');
        await evaluate(`document.querySelector('#replay-section').scrollIntoView({block:'start'})`);
        await screenshot('replay-'+width+'-'+theme);
      }
    }
    await send('Emulation.setEmulatedMedia',{features:[]});
    await navigate(pageUrl+'?date='+replayDay+'&hour=7');
    assert.equal(await evaluate(`+document.querySelector('#replay-status').dataset.total`),replayExpected.hours[7], 'Date/hour filters apply to replay');
    assert.equal(await evaluate(`document.querySelector('#replay-date').options.length`),replayExpected.hours[7] ? 1 : 0);
    await evaluate(`document.querySelector('#replay-section').scrollIntoView({block:'start'})`);
    await delay(150);
    await evaluate(`document.querySelector('#replay-play').click();const s=document.querySelector('[data-hour-picker]');s.value='8';s.dispatchEvent(new Event('change'))`);
    assert.equal(await evaluate(`document.querySelector('#replay-play').getAttribute('aria-pressed')`),'false','Filter changes pause playback');
    assert.equal(await evaluate(`+document.querySelector('#replay-status').dataset.total`),replayExpected.hours[8]);
    const emptyReplay = Object.entries(expected.comparison.dates).find(([,v])=>v.hours.includes(0));
    assert(emptyReplay,'Need a covered day with an empty hour to verify the empty replay');
    await navigate(pageUrl+'?date='+emptyReplay[0]+'&hour='+emptyReplay[1].hours.indexOf(0));
    assert.equal(await evaluate(`document.querySelector('#replay-play').disabled`),true,'Empty filters disable playback');
    assert.equal(await evaluate(`+document.querySelector('#replay-status').dataset.total`),0);
    assert.deepEqual(errors,[]);
    console.log('PASS: replay dates and hourly counts match CSV; seeking, precision, playback, pause, filters, empty state, location details and mobile themes work');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate();

    assert.equal(await evaluate(`document.querySelectorAll('#coverage-weather button[data-weather-date]').length`),4);
    assert.equal(await evaluate(`document.querySelectorAll('#trend .weather-dot').length`),4);
    for(const date of ['2024-02-28','2024-02-29','2024-07-16','2025-06-22']) {
      for(const origin of ['#coverage-weather','#trend']) {
        await evaluate(`document.querySelector('${origin} [data-weather-date="${date}"]').click()`);
        const info=await evaluate(`(()=>{const d=document.querySelector('#chart-help-dialog');return {open:d.open,body:document.querySelector('#chart-help-body').textContent,source:document.querySelector('#chart-help-body a').href}})()`);
        assert(info.open && info.body.includes(expected.comparison.dates[date].n.toLocaleString('en-US')+' matching dispatches'));
        assert(info.source.startsWith('https://www.weather.gov/bgm/'));
        assert(info.body.includes('do not establish that every dispatch was caused by the weather'));
        await evaluate(`document.querySelector('#chart-help-close').click()`);
        await delay(50);
        assert(await evaluate(`document.activeElement.matches('${origin} [data-weather-date="${date}"]')`),'Weather details restore focus to '+origin);
      }
    }
    await evaluate(`document.querySelector('#coverage-weather [data-weather-date="2024-07-16"]').click();document.querySelector('[data-weather-filter="2024-07-16"]').click()`);
    assert.equal(await evaluate(`new URL(location.href).searchParams.get('date')`),'2024-07-16');
    assert.equal(await evaluate(`+document.querySelector('#replay-status').dataset.total`),expected.comparison.dates['2024-07-16'].n);
    await navigate(pageUrl+'?hour=4');
    await evaluate(`document.querySelector('#coverage-weather [data-weather-date="2025-06-22"]').click()`);
    assert((await evaluate(`document.querySelector('#chart-help-body').textContent`)).includes(expected.comparison.dates['2025-06-22'].hours[4].toLocaleString('en-US')+' matching dispatches'));
    await evaluate(`document.querySelector('[data-weather-replay="2025-06-22"]').click()`);
    assert.equal(await evaluate(`+document.querySelector('#replay-seek').value`),12600);
    assert.equal(await evaluate(`document.querySelector('#replay-play').getAttribute('aria-pressed')`),'false');
    assert.equal(await evaluate(`new URL(location.href).searchParams.get('hour')`),'4');
    await navigate(pageUrl+'?year=2026');
    assert.equal(await evaluate(`document.querySelectorAll('[data-weather-date],#trend .weather-dot').length`),0);
    await navigate(pageUrl);
    for(const width of [390,320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:true});
      for(const theme of ['light','dark']) {
        await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click();document.querySelector('#coverage-weather [data-weather-date="2025-06-22"]').click()`);
        assert(await evaluate(`(()=>{const d=document.querySelector('#chart-help-dialog'),r=d.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth && r.top>=0 && r.bottom<=innerHeight && d.scrollWidth<=d.clientWidth && document.documentElement.scrollWidth<=innerWidth})()`),'Weather annotations fit mobile '+width+' '+theme);
        await screenshot('weather-'+width+'-'+theme);
        await evaluate(`document.querySelector('#chart-help-close').click()`);
      }
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: sourced weather annotations match CSV counts, respect filters, restore focus, start replay paused and fit mobile themes');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);

    const helperSections=await evaluate(`[...document.querySelectorAll('button[data-chart-help]')].map(b=>b.dataset.chartHelp)`);
    assert(helperSections.includes('population-section') && helperSections.includes('compare-section') && helperSections.includes('flows-section') && helperSections.includes('about'));
    for(const id of helperSections) {
      const help=await evaluate(`(()=>{const b=document.querySelector('button[data-chart-help="${id}"]');b.click();const d=document.querySelector('#chart-help-dialog');return {open:d.open,title:document.querySelector('#chart-help-title').textContent,body:document.querySelector('#chart-help-body').textContent,focused:d.contains(document.activeElement),expanded:b.getAttribute('aria-expanded'),duplicateIds:[...document.querySelectorAll('[id]')].map(e=>e.id).filter((v,i,a)=>a.indexOf(v)!==i)}})()`);
      assert(help.open && help.focused && help.expanded==='true',id);
      assert(help.title && help.body.length>40,id);
      assert.deepEqual(help.duplicateIds,[],id);
      await evaluate(`document.querySelector('#chart-help-close').click()`);
      assert.equal(await evaluate(`document.activeElement.dataset.chartHelp`),id);
    }
    await evaluate(`document.querySelector('button[data-chart-help="population-section"]').click()`);
    await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    assert(!await evaluate(`document.querySelector('#chart-help-dialog').open`));
    assert.equal(await evaluate(`document.activeElement.dataset.chartHelp`),'population-section');
    await navigate(pageUrl+'?year=2024&rate=annual');
    await evaluate(`document.querySelector('button[data-chart-help="population-section"]').click()`);
    const filteredHelp=await evaluate(`document.querySelector('#chart-help-body').textContent`);
    const days2024=Object.keys(expected.comparison.dates).filter(d=>d.startsWith('2024-')).length;
    assert(filteredHelp.includes(days2024+' covered days') && filteredHelp.includes('Annual equivalent'), filteredHelp.slice(0,200));
    await evaluate(`document.querySelector('#chart-help-close').click()`);
    assert(await evaluate(`document.querySelector('#pc-coverage').getBoundingClientRect().height>0 && document.querySelector('#pc-excluded-note').getBoundingClientRect().height>0 && document.querySelector('#pc-location-note').getBoundingClientRect().height===0`));
    await navigate(pageUrl);
    for(const [width,height,mobile] of [[1440,900,false],[390,844,true],[320,844,true]]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile});
      for(const theme of ['light','dark']) {
        await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click();document.querySelector('button[data-chart-help="population-section"]').click()`);
        const geometry=await evaluate(`(()=>{const d=document.querySelector('#chart-help-dialog'),r=d.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:innerWidth,height:innerHeight,scroll:d.scrollWidth,client:d.clientWidth}})()`);
        assert(geometry.left>=0 && geometry.right<=geometry.width && geometry.top>=0 && geometry.bottom<=geometry.height && geometry.scroll<=geometry.client,JSON.stringify(geometry));
        assert(await evaluate(`(()=>{const body=document.querySelector('#chart-help-body'),close=document.querySelector('#chart-help-close');body.scrollTop=body.scrollHeight;const r=close.getBoundingClientRect();body.scrollTop=0;return r.top>=0 && r.bottom<=innerHeight})()`),'Close stays visible while scrolling long notes');
        await screenshot('chart-help-'+width+'-'+theme);
        // A native dialog traps keyboard focus even when its content contains links.
        await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Tab',code:'Tab',windowsVirtualKeyCode:9});
        await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Tab',code:'Tab',windowsVirtualKeyCode:9});
        assert(await evaluate(`document.querySelector('#chart-help-dialog').contains(document.activeElement)`));
        await evaluate(`document.querySelector('#chart-help-close').click()`);
      }
    }
    await send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:1});
    const helpTap=await evaluate(`(()=>{const b=document.querySelector('button[data-chart-help="flows-section"]');b.scrollIntoView({behavior:'instant',block:'center'});const r=b.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
    await send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[helpTap]});
    await send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    assert(await evaluate(`document.querySelector('#chart-help-dialog').open`));
    assert(await evaluate(`!!document.querySelector('#chart-help-body a[href*="new-york-mills-fire-department"]')`));
    await evaluate(`document.querySelector('#chart-help-close').click()`);
    await send('Emulation.setTouchEmulationEnabled',{enabled:false});
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);
    console.log('PASS: chart explanations use compact accessible dialogs with current data, focus return, Escape, mobile taps and both themes');

    const bubbleTarget=await evaluate(`(()=>{const d=window.oneidaData,l=d.locations.find(l=>l[2]==='HOSPITAL DR'&&l[3]==='UTICA');return {street:l[2]+'|'+l[3],point:l[0]+','+l[1]}})()`);
    for(const width of [1440,390,320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:width!==1440});
      await send('Emulation.setTouchEmulationEnabled',{enabled:width!==1440,maxTouchPoints:1});
      for(const theme of ['light','dark']) {
        await navigate(pageUrl+'?street='+encodeURIComponent(bubbleTarget.street)+'&point='+encodeURIComponent(bubbleTarget.point));
        await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click();document.querySelector('#map').scrollIntoView({block:'center',behavior:'instant'})`);
        await delay(350);
        const bubble=await evaluate(`(()=>{const r=document.querySelector('#map').getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
        if(width===1440) {
          await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:1,y:1});
          await delay(80);
          await send('Input.dispatchMouseEvent',{type:'mouseMoved',...bubble});
          await delay(150);
          assert(await evaluate(`!!document.querySelector('#map .leaflet-tooltip')`),'Desktop hover preview remains available');
          await send('Input.dispatchMouseEvent',{type:'mousePressed',...bubble,button:'left',buttons:1,clickCount:1});
          await send('Input.dispatchMouseEvent',{type:'mouseReleased',...bubble,button:'left',clickCount:1});
        } else {
          await send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[bubble]});
          await send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
        }
        assert.equal(await evaluate(`[...document.querySelectorAll('#map .leaflet-tooltip')].filter(e=>e.getBoundingClientRect().width>0&&getComputedStyle(e).opacity!=='0').length`),0,'Opening details immediately hides hover previews');
        await delay(250); // Leaflet removes closed tooltip nodes after its fade timer.
        const detail=await evaluate(`(()=>{const d=document.querySelector('#chart-help-dialog'),r=d.getBoundingClientRect(),p=d.querySelector('.point-details');return {open:d.open,types:p?.querySelectorAll('.point-calltypes li').length,locations:p?.querySelectorAll('ol li').length,total:p?Number(p.querySelector('p').textContent.split(' dispatches')[0].replaceAll(',','')):0,typeSum:[...d.querySelectorAll('.point-calltypes [data-count]')].reduce((n,e)=>n+Number(e.dataset.count),0),tooltips:document.querySelectorAll('#map .leaflet-tooltip').length,left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:innerWidth,height:innerHeight}})()`);
        assert(detail.open&&detail.types>0&&detail.locations>0,'A bubble opens one dialog with dispatch types and locations: '+JSON.stringify(detail));
        assert.equal(detail.typeSum,detail.total,'Dispatch-type summary accounts for every dispatch at the point');
        assert.equal(detail.tooltips,0,'The hover tooltip must close when details open');
        assert(detail.left>=0&&detail.right<=detail.width&&detail.top>=0&&detail.bottom<=detail.height,'Bubble details fit the viewport');
        await screenshot('bubble-details-'+width+'-'+theme);
        await evaluate(`document.querySelector('#chart-help-close').click()`);
        assert.equal(await evaluate(`document.querySelectorAll('#map .leaflet-tooltip').length`),0,'Closing details must not leave a stale tooltip');
      }
    }
    await send('Emulation.setTouchEmulationEnabled',{enabled:false});
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate();
    await navigate(pageUrl+'?street='+encodeURIComponent(bubbleTarget.street)+'&point='+encodeURIComponent(bubbleTarget.point));
    await evaluate(`document.querySelector('#list .row').click()`);
    await delay(650);
    assert(await evaluate(`document.querySelector('#chart-help-dialog').open`));
    assert.equal(await evaluate(`document.querySelectorAll('#map .leaflet-tooltip').length`),0,'A delayed shared-link preview cannot reopen behind a dialog');
    assert.deepEqual(errors,[]);
    await navigate();
    console.log('PASS: real bubble taps/clicks show dispatch types and location details in one dialog without lingering tooltips on mobile or desktop');

    const pointAuditExpression = `(()=>{
      const d=window.oneidaData,decode=(s,T)=>s;
      const locations=decode(d.records.l,Uint16Array),cities=decode(d.records.c,Uint8Array),dates=decode(d.records.d,Uint16Array),groups=new Map(),q=new URLSearchParams(location.search);
      for(let i=0;i<locations.length;i++){
        if(!locations[i])continue;const info=d.cityInfo[d.cities[cities[i]]],county=info[2];if(county && county!=='ONEIDA')continue;
        if(q.has('year')&&!d.dates[dates[i]].startsWith(q.get('year')+'-'))continue;
        if(q.get('place')?.startsWith('T:')&&info[0]!==q.get('place').slice(2))continue;
        const li=locations[i]-1,l=d.locations[li],key=l[0]+','+l[1];
        if(!groups.has(key))groups.set(key,{n:0,members:new Set()});const g=groups.get(key);g.n++;g.members.add(li);
      }
      const rows=[...document.querySelectorAll('#list .row')].map(row=>{const l=d.locations[+row.dataset.li],g=groups.get(l[0]+','+l[1]);return {actual:+row.querySelector('.ct').textContent.replaceAll(',',''),expected:g.n,members:+row.dataset.members,expectedMembers:g.members.size}});
      const coordinate=d.locations.filter(l=>l[2]===''&&l[3]===''&&l[4]==='coordinates')[1];
      return {rows,points:groups.size,total:[...groups.values()].reduce((n,g)=>n+g.n,0),mapped:document.querySelector('#s-mapped').textContent,coordinate:coordinate.slice(0,2),members:d.locations.filter(l=>l[0]===coordinate[0]&&l[1]===coordinate[1]).length};
    })()`;
    const pointAudit = await evaluate(pointAuditExpression);
    pointAudit.rows.forEach(r=>{assert.equal(r.actual,r.expected);assert.equal(r.members,r.expectedMembers);});
    assert(pointAudit.mapped.includes(fmt(pointAudit.points)) && pointAudit.mapped.includes(fmt(pointAudit.total)));
    await navigate(pageUrl+'?year=2024&place=T%3AUTICA');
    const filteredPoints=await evaluate(pointAuditExpression);
    filteredPoints.rows.forEach(r=>{assert.equal(r.actual,r.expected);assert.equal(r.members,r.expectedMembers);});
    assert(filteredPoints.mapped.includes(fmt(filteredPoints.total)) && filteredPoints.mapped.includes(fmt(filteredPoints.points)));
    await navigate(pageUrl);
    await evaluate(`document.querySelector('#list .row[data-members]:not([data-members="1"])').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))`);
    await delay(1100);
    assert(await evaluate(`document.querySelector('#chart-help-dialog').open && !!document.querySelector('#chart-help-body .point-details ol li')`));
    const breakdown=await evaluate(`(()=>{const d=document.querySelector('.point-details');return {total:+d.querySelector('p').textContent.split(' dispatches')[0].replaceAll(',',''),sum:[...d.querySelectorAll('li b')].reduce((n,b)=>n+Number(b.textContent.slice(b.textContent.lastIndexOf(':')+1).replaceAll(',','')),0)}})()`);
    assert.equal(breakdown.sum,breakdown.total);
    await screenshot('point-breakdown-desktop');
    await navigate(pageUrl+'?street='+encodeURIComponent('|')+'&point='+encodeURIComponent(pointAudit.coordinate.join(',')));
    assert.equal(await evaluate(`new URLSearchParams(location.search).get('point')`),pointAudit.coordinate.join(','));
    await navigate(pageUrl+'?street='+encodeURIComponent('|'));
    assert.equal(await evaluate(`new URLSearchParams(location.search).get('street')`),null,'Ambiguous legacy coordinate links must not pick the first point');
    await navigate(pageUrl);
    for(const theme of ['light','dark']){
      await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
      await send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:1});
      await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click()`);
      const tap=await evaluate(`(()=>{const row=document.querySelector('#list .row:not([data-members="1"])');row.scrollIntoView({block:'center',behavior:'instant'});const r=row.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
      await send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[tap]});await send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});await delay(1100);
      await evaluate(`document.querySelector('#map').scrollIntoView({block:'center',behavior:'instant'})`);
      const popup=await evaluate(`(()=>{const p=document.querySelector('#chart-help-dialog'),r=p.getBoundingClientRect();return {open:p.open,left:r.left,right:r.right,width:innerWidth,items:p.querySelectorAll('.point-details ol li').length,close:p.querySelector('#chart-help-close').getBoundingClientRect().height}})()`);
      assert(popup.open && popup.items>1 && popup.left>=0 && popup.right<=popup.width && popup.close>=44,JSON.stringify(popup));
      await screenshot('point-breakdown-mobile-'+theme);
      await evaluate(`document.querySelector('#chart-help-close').click()`);
    }
    await send('Emulation.setTouchEmulationEnabled',{enabled:false});
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);
    console.log('PASS: co-located dispatches share point totals and accessible source breakdowns; coordinate links restore unambiguously on desktop/mobile');

    for (const street of ['HOSPITAL DR','KENNEDY PLAZA APTS HI RISE']) {
      await navigate(pageUrl+'?place=T%3AUTICA&street='+encodeURIComponent(street+'|UTICA'));
      await evaluate(`(()=>{const q=document.querySelector('#q');q.value=${JSON.stringify(street)};q.dispatchEvent(new Event('input'));q.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))})()`);
      await delay(1100);
      const note=await evaluate(`document.querySelector('#chart-help-body').textContent`);
      assert(note.includes('Oneida County CAD'),note);
      assert(!note.includes('Unmatched street'),note);
      if(street.includes('APTS')) assert(note.includes('not independently verified'),note);
      await screenshot(street.includes('APTS') ? 'county-complex-details' : 'county-hospital-details');
    }
    await navigate(pageUrl);
    console.log('PASS: recovered county road and complex points disclose their source and uncertainty');

    await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
    for(const street of ['WHITESBORO MIDDLE SCHOOL','MAIN ST, WHITESBORO']) {
      await navigate(pageUrl+'?place='+encodeURIComponent('V:WHITESTOWN|WHITESBORO'));
      await evaluate(`(()=>{const q=document.querySelector('#q');q.value=${JSON.stringify(street)};q.dispatchEvent(new Event('input'));q.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))})()`);
      await delay(1100);
      const detail=await evaluate(`(()=>{const p=document.querySelector('#chart-help-dialog'),r=p.getBoundingClientRect();return {open:p.open,left:r.left,right:r.right,body:document.querySelector('#chart-help-body').textContent}})()`);
      assert(detail.open && detail.left>=0 && detail.right<=320,JSON.stringify(detail));
      assert(detail.body.includes(street),detail.body);
      assert(!detail.body.includes('Unmatched street'),detail.body);
      if(street.includes('SCHOOL')) assert(detail.body.includes('Oneida County CAD') && detail.body.includes('not independently verified'),detail.body);
      else assert(detail.body.includes('matched to MAIN ST'),detail.body);
      await screenshot(street.includes('SCHOOL') ? 'whitesboro-school-mobile' : 'whitesboro-main-alias-mobile');
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);
    console.log('PASS: Whitesboro school and reviewed Main Street alias retain original labels and usable mobile details');

    for(const street of ['OLD RIVER RD','U TURN']) {
      await navigate(pageUrl+'?place=T%3AMARCY');
      await evaluate(`(()=>{const q=document.querySelector('#q');q.value=${JSON.stringify(street)};q.dispatchEvent(new Event('input'));const d=window.oneidaData,option=[...document.querySelectorAll('#sugg [data-i]')].find(e=>d.locations[+e.dataset.i][3]==='MARCY');option.click()})()`);
      await delay(1100);
      const detail=await evaluate(`document.querySelector('#chart-help-body').textContent`);
      assert(detail.includes(street),detail);
      if(street==='U TURN') assert(detail.includes('Ambiguous U TURN label') && detail.includes('not an incident site'),detail);
      else assert(detail.includes('Oneida County CAD') && !detail.includes('Unmatched street'),detail);
      await screenshot(street==='U TURN' ? 'marcy-ambiguous-turnaround' : 'marcy-old-river');
    }
    await navigate(pageUrl);
    console.log('PASS: Marcy streets disclose county references and ambiguous turnarounds remain approximate');

    for(const [street,city] of [['PARK DRIVE MNR 2','ROME INSIDE'],['ERIE BLVD BLVD W','ROME INSIDE'],
                                ['ROUTE 26 ROUTE 365 RAMP','ROME OUTSIDE'],['ERIE BLVD','ROME INSIDE']]) {
      await navigate(pageUrl+'?place=T%3AROME');
      await evaluate(`(()=>{const q=document.querySelector('#q');q.value=${JSON.stringify(street)};q.dispatchEvent(new Event('input'));const d=window.oneidaData,option=[...document.querySelectorAll('#sugg [data-i]')].find(e=>{const l=d.locations[+e.dataset.i];return l[2]===${JSON.stringify(street)}&&l[3]===${JSON.stringify(city)}});option.click()})()`);
      await delay(1100);
      const detail=await evaluate(`document.querySelector('#chart-help-body').textContent`);
      assert(detail.includes(street),detail);
      if(street==='ERIE BLVD') assert(detail.includes('direction not specified') && detail.includes('not an incident site'),detail);
      else {
        assert(detail.includes('Oneida County CAD'),detail);
        assert(!detail.includes('Unmatched street'),detail);
        if(street.includes('MNR')) assert(detail.includes('not independently verified'),detail);
        if(street.includes('BLVD BLVD')) assert(detail.includes('reviewed name correction') && detail.includes('ERIE BLVD WEST'),detail);
      }
      await screenshot('rome-'+street.toLowerCase().replaceAll(' ','-'));
    }
    await navigate(pageUrl);
    console.log('PASS: Rome facilities, corrections and connector ramps disclose estimates; unspecified Erie direction stays approximate');

    await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
    for(const street of ['NY STATE THRUWAY WB','MARION MANOR','NY STATE THRUWAY RAMP']) {
      await navigate(pageUrl+'?place=T%3AVERONA');
      await evaluate(`(()=>{const q=document.querySelector('#q');q.value=${JSON.stringify(street)};q.dispatchEvent(new Event('input'));const d=window.oneidaData,option=[...document.querySelectorAll('#sugg [data-i]')].find(e=>{const l=d.locations[+e.dataset.i];return l[2]===${JSON.stringify(street)}&&l[3]==='VERONA'});option.click()})()`);
      await delay(1100);
      const detail=await evaluate(`(()=>{const p=document.querySelector('#chart-help-dialog'),r=p.getBoundingClientRect();return {open:p.open,left:r.left,right:r.right,body:document.querySelector('#chart-help-body').textContent}})()`);
      assert(detail.open && detail.left>=0 && detail.right<=320,JSON.stringify(detail));
      assert(detail.body.includes(street),detail.body);
      if(street.endsWith('RAMP')) assert(detail.body.includes('no exit number or direction') && detail.body.includes('Ambiguous U TURN label'),detail.body);
      else {
        assert(detail.body.includes('Oneida County CAD') && !detail.body.includes('Unmatched street'),detail.body);
        if(street==='MARION MANOR') assert(detail.body.includes('not independently verified'),detail.body);
        else assert(detail.body.includes('INTERSTATE 90 WB') && detail.body.includes('not a verified incident site'),detail.body);
      }
      await screenshot('verona-'+street.toLowerCase().replaceAll(' ','-'));
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);
    console.log('PASS: Verona highway aliases and facilities disclose estimates on mobile; generic ramps and turnarounds remain approximate');

    await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
    for(const street of ['ONEIDA SERVICE CENTER','NY STATE THRUWAY RAMP']) {
      await navigate(pageUrl+'?place=T%3AWESTMORELAND');
      await evaluate(`(()=>{const q=document.querySelector('#q');q.value=${JSON.stringify(street)};q.dispatchEvent(new Event('input'));const d=window.oneidaData,option=[...document.querySelectorAll('#sugg [data-i]')].find(e=>{const l=d.locations[+e.dataset.i];return l[2]===${JSON.stringify(street)}&&l[3]==='WESTMORELAND'});option.click()})()`);
      await delay(1100);
      const detail=await evaluate(`(()=>{const p=document.querySelector('#chart-help-dialog'),r=p.getBoundingClientRect();return {open:p.open,left:r.left,right:r.right,body:document.querySelector('#chart-help-body').textContent}})()`);
      assert(detail.open && detail.left>=0 && detail.right<=320,JSON.stringify(detail));
      assert(detail.body.includes(street),detail.body);
      if(street.endsWith('RAMP')) assert(detail.body.includes('no exit number or direction') && detail.body.includes('not an incident site'),detail.body);
      else assert(detail.body.includes('Oneida County CAD') && detail.body.includes('not independently verified') && !detail.body.includes('Unmatched street'),detail.body);
      await screenshot('westmoreland-'+street.toLowerCase().replaceAll(' ','-'));
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);
    console.log('PASS: Westmoreland service areas disclose approximate placement on mobile; unspecified ramps remain approximate');

    await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
    for(const [street,city,place] of [['UTICA ST','CLINTON VILLAGE','V:KIRKLAND|CLINTON'],['NEW CARRIAGE HOUSE APTS','KIRKLAND','T:KIRKLAND']]) {
      await navigate(pageUrl+'?place='+encodeURIComponent(place));
      await evaluate(`(()=>{const q=document.querySelector('#q');q.value=${JSON.stringify(street)};q.dispatchEvent(new Event('input'));const d=window.oneidaData,option=[...document.querySelectorAll('#sugg [data-i]')].find(e=>{const l=d.locations[+e.dataset.i];return l[2]===${JSON.stringify(street)}&&l[3]===${JSON.stringify(city)}});option.click()})()`);
      await delay(1100);
      const detail=await evaluate(`(()=>{const p=document.querySelector('#chart-help-dialog'),r=p.getBoundingClientRect();return {open:p.open,left:r.left,right:r.right,body:document.querySelector('#chart-help-body').textContent}})()`);
      assert(detail.open && detail.left>=0 && detail.right<=320,JSON.stringify(detail));
      assert(detail.body.includes(street) && detail.body.includes('Kirkland'),detail.body);
      assert(detail.body.includes('Oneida County CAD') && !detail.body.includes('Unmatched street'),detail.body);
      if(city==='CLINTON VILLAGE') assert(detail.body.includes('Clinton'),detail.body);
      else assert(detail.body.includes('not independently verified'),detail.body);
      await screenshot('kirkland-'+street.toLowerCase().replaceAll(' ','-'));
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);
    console.log('PASS: Clinton village street labels and Kirkland apartments retain reporting areas and source caveats on mobile');

    await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
    await navigate(pageUrl+'?place='+encodeURIComponent('V:CAMDEN|CAMDEN'));
    await evaluate(`(()=>{const q=document.querySelector('#q');q.value='RIPLEY DR';q.dispatchEvent(new Event('input'));const d=window.oneidaData,option=[...document.querySelectorAll('#sugg [data-i]')].find(e=>{const l=d.locations[+e.dataset.i];return l[2]==='RIPLEY DR'&&l[3]==='CAMDEN VILLAGE'});option.click()})()`);
    await delay(1100);
    const camdenDetail=await evaluate(`(()=>{const p=document.querySelector('#chart-help-dialog'),r=p.getBoundingClientRect();return {open:p.open,left:r.left,right:r.right,body:document.querySelector('#chart-help-body').textContent}})()`);
    assert(camdenDetail.open && camdenDetail.left>=0 && camdenDetail.right<=320,JSON.stringify(camdenDetail));
    assert(camdenDetail.body.includes('RIPLEY DR') && camdenDetail.body.includes('Camden (village)'),camdenDetail.body);
    assert(camdenDetail.body.includes('Oneida County CAD') && camdenDetail.body.includes('not a verified incident site') && !camdenDetail.body.includes('Unmatched street'),camdenDetail.body);
    await screenshot('camden-ripley-mobile');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);
    console.log('PASS: Camden village street details retain village labels and road-estimate caveats on mobile');

    for (const width of [390, 1440]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<600});
      await navigate(pageUrl);
      for (const [street,city,ambiguity] of [['E MAIN ST','VERONA',false],['ROUTE 291 RAMP','MARCY',false],['ERIE BLVD W','ROME INSIDE',true]]) {
        await evaluate(`(()=>{const q=document.querySelector('#q');q.value=${JSON.stringify(street)};q.dispatchEvent(new Event('input'));
          const d=window.oneidaData,option=[...document.querySelectorAll('#sugg [data-i]')].find(e=>{const l=d.locations[+e.dataset.i];return l[2]===${JSON.stringify(street)}&&l[3]===${JSON.stringify(city)}});option.click()})()`);
        const detail=await evaluate(`(()=>{const p=document.querySelector('#chart-help-dialog'),r=p.getBoundingClientRect();return {open:p.open,left:r.left,right:r.right,body:document.querySelector('#chart-help-body').textContent}})()`);
        assert(detail.open && detail.left>=0 && detail.right<=width,JSON.stringify(detail));
        assert(detail.body.includes(street),detail.body);
        assert(detail.body.includes(ambiguity?'Ambiguous match':'Oneida County CAD'),detail.body);
        await evaluate(`document.querySelector('#chart-help-dialog').close()`);
      }
    }
    console.log('PASS: directional roads, ramps and separate matching stretches disclose source and ambiguity on mobile and desktop');

    const overlap = await evaluate(`(()=>{const a=document.querySelector('#cmp-a'),b=document.querySelector('#cmp-b');
      a.value='T:WHITESTOWN';a.dispatchEvent(new Event('change'));b.value='V:WHITESTOWN|WHITESBORO';b.dispatchEvent(new Event('change'));
      const first=[...document.querySelectorAll('#cmp-out .cmp-summary tbody tr:first-child td')].slice(1).map(e=>e.textContent);
      a.value='V:WHITESTOWN|WHITESBORO';a.dispatchEvent(new Event('change'));b.value='T:WHITESTOWN';b.dispatchEvent(new Event('change'));
      const reverse=[...document.querySelectorAll('#cmp-out .cmp-summary tbody tr:first-child td')].slice(1).map(e=>e.textContent);return {first,reverse}})()`);
    assert.deepEqual(overlap.first, [fmt(expected.whitestown), fmt(expected.whitesboro)]);
    assert.deepEqual(overlap.reverse, [fmt(expected.whitesboro), fmt(expected.whitestown)]);
    console.log('PASS: overlapping comparison populations are independent');

    const readComparison=()=>evaluate(`Object.fromEntries([...document.querySelectorAll('#cmp-out .cmp-summary tbody tr')].map(r=>[r.children[0].textContent,[r.children[1].textContent,r.children[2].textContent]]))`);
    await navigate(pageUrl);
    const summary=await readComparison();
    for(const [k,name] of ['UTICA','ROME'].entries()) {
      const a=expected.comparison.towns[name];
      assert.equal(summary['Dispatches'][k],fmt(a.n));
      assert.equal(summary['Medical share'][k],(100*a.medical/a.n).toFixed(1)+'%');
      assert.equal(summary['Medical dispatches without a priority code'][k],fmt(a.medical-a.priority));
      assert.equal(summary['Delta/Echo among priority-coded medical dispatches'][k],(100*a.de/a.priority).toFixed(1)+'%');
    }
    const fullDay=await evaluate(`document.querySelector('#cmp-out .la').getAttribute('d')`);
    await navigate(pageUrl+'?hour=3');
    assert.equal(await evaluate(`document.querySelector('#cmp-out .la').getAttribute('d')`),fullDay);
    const keyboardHour=await evaluate(`(()=>{const r=document.querySelector('#cmp-out [data-compare-hour="0"]');r.focus();r.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));return {hour:document.activeElement.dataset.compareHour,detail:document.querySelector('#cmp-hour-detail').textContent}})()`);
    assert.equal(keyboardHour.hour,'1');assert(keyboardHour.detail.startsWith('01:00:'));
    const openHours=await evaluate(`(()=>{const d=document.querySelector('#cmp-out details');d.open=true;return d.querySelectorAll('tbody tr').length})()`);
    assert.equal(openHours,24);await delay(100);
    assert(await evaluate(`document.querySelector('#cmp-out details').open`));
    for(const query of ['cat=MEDICAL','type=EMS%20CALL']) {
      await navigate(pageUrl+'?'+query);
      assert.deepEqual((await readComparison())['Medical share'],['100.0%','100.0%']);
    }
    console.log('PASS: comparison medical counts match CSV classifications; full-day hourly values support keyboard inspection and stay expanded');

    await navigate(pageUrl+'?year=2025&month=8');
    assert(await evaluate(`Array.from(document.querySelectorAll('[data-report-warning]')).every(el => !el.hidden)`));
    await navigate(pageUrl+'?year=2025&month=6');
    assert(await evaluate(`Array.from(document.querySelectorAll('[data-report-warning]')).every(el => el.hidden)`));
    await navigate(pageUrl+'?surge=2025-08-01');
    assert(await evaluate(`!document.querySelector('#surge-report-warning').hidden`));
    await navigate(pageUrl+'?compare=year&compareA=2024&compareB=2025&month=8');
    assert((await evaluate(`document.querySelector('[data-change-warning]').innerText`)).includes('not directly comparable'));
    await navigate(pageUrl+'?compare=year&compareA=2024&compareB=2025&month=6');
    assert(!await evaluate(`!!document.querySelector('[data-change-warning]')`));

    const yearQuery='?compare=year&compareA=2024&compareB=2026';
    const dateEntries=Object.entries(expected.comparison.dates);
    await navigate(pageUrl+yearQuery);const yearSummary=await readComparison();
    await navigate(pageUrl+yearQuery+'&date=2024-01-01');
    assert.deepEqual(await readComparison(),yearSummary);
    assert((await evaluate(`document.querySelector('#cmp-scope').textContent`)).includes('2024-01-01 remains selected elsewhere'));
    const missingMonth=Array.from({length:12},(_,m)=>m+1).find(m=>dateEntries.some(([iso])=>iso.startsWith('2024')&&+iso.slice(5,7)===m)&&!dateEntries.some(([iso])=>iso.startsWith('2026')&&+iso.slice(5,7)===m));
    if(missingMonth) {
      await navigate(pageUrl+yearQuery+'&month='+missingMonth);
      const missing=await readComparison();
      assert.equal(missing['Dispatches'][1],'No reports available');
      assert.equal(missing['Report days'][1],'0');
      assert(!await evaluate(`!!document.querySelector('#cmp-out .cmp-chart path.lb')`));
      assert(!await evaluate(`!!document.querySelector('[data-change-warning]')`)); // No newer-format dates on either side in this month.
    }
    await navigate(pageUrl+yearQuery);
    const commonLink=await evaluate(`(()=>{const c=document.querySelector('#cmp-common');c.click();return location.href})()`);
    assert(new URL(commonLink).searchParams.get('comparePeriod')==='common');
    const commonSummary=await readComparison();
    const mdSets=[2024,2026].map(y=>new Set(dateEntries.filter(([iso])=>iso.startsWith(String(y))).map(([iso])=>iso.slice(5))));
    const sharedDates=new Set([...mdSets[0]].filter(md=>mdSets[1].has(md)));
    for(const [k,y] of [2024,2026].entries()) {
      const dates=dateEntries.filter(([iso])=>iso.startsWith(String(y))&&sharedDates.has(iso.slice(5)));
      assert.equal(commonSummary['Report days'][k],fmt(dates.length));
      assert.equal(commonSummary['Dispatches'][k],fmt(dates.reduce((s,[,a])=>s+a.n,0)));
    }
    await navigate(commonLink);
    assert(await evaluate(`document.querySelector('#cmp-common').checked`));
    assert.deepEqual(await readComparison(),commonSummary);
    await evaluate(`document.querySelector('#reset').click()`);
    assert(!await evaluate(`document.querySelector('#cmp-common').checked`));
    assert(!new URL(await evaluate('location.href')).searchParams.has('comparePeriod'));
    console.log('PASS: year comparisons disclose ignored dates, suppress missing-report lines and share/reset matched calendar periods');

    const agency = await evaluate(`(()=>{document.querySelector('#reset').click();
      const d=window.oneidaData,u=d.agencies.indexOf('AmCare Ambulance');
      const bytes=s=>s;const units=bytes(d.records.u),ids=d.records.i;
      const expected=new Set();let n=0;for(let i=0;i<units.length;i++)if(units[i]===u){expected.add(ids[i]);n++}
      document.querySelector('#resp-list [data-u="'+u+'"]').click();
      return {n,incidents:expected.size,total:document.querySelector('#total').textContent,kpis:[...document.querySelectorAll('#resp-kpis b')].map(e=>e.textContent)}})()`);
    assert.equal(agency.total, agency.n.toLocaleString('en-US'));
    assert.equal(agency.kpis[0], agency.total);
    assert.equal(agency.kpis[1], '≈ ' + agency.incidents.toLocaleString('en-US'));
    console.log('PASS: individual agency summaries count matching dispatches and distinct incidents');

    const rates = await evaluate(`(()=>{document.querySelector('#reset').click();document.querySelector('#heat [data-k="dow:0"]').click();
      const ranking=document.querySelector('#pc-list [data-place="T:UTICA"] .v').textContent;
      const row=[...document.querySelectorAll('#cmp-out tbody tr')].find(e=>e.firstChild.textContent.startsWith('Per 1,000'));
      return {ranking,comparison:row.children[1].textContent}})()`);
    assert.equal(rates.ranking, rates.comparison);
    console.log('PASS: population ranking and comparison use the same observed weekday counts');

    await navigate(pageUrl);
    const pcObserved=await evaluate(`(()=>{
      const d=window.oneidaData;
      return {pop:d.population,county:document.querySelector('#pc-list .v').childNodes[0].textContent,
        utica:document.querySelector('#pc-list [data-place="T:UTICA"] .v').textContent,
        note:document.querySelector('#pc-location-note').textContent,coverage:document.querySelector('#pc-coverage').textContent};
    })()`);
    const fmt1=n=>n>=100 ? fmt(Math.round(n)) : n>=10 ? n.toFixed(1) : n.toFixed(2);
    assert.equal(pcObserved.county,fmt1(expected.population.all.known/pcObserved.pop.ALL*1000));
    assert.equal(pcObserved.utica,fmt1(expected.population.all.utica/pcObserved.pop['T:UTICA']*1000));
    assert(pcObserved.note.includes(fmt(expected.population.all.unknown)+' dispatches without an assigned town'));
    assert(pcObserved.coverage.includes('not annual rates'));
    const afterPlace=await evaluate(`(()=>{const c=document.querySelector('#city');c.value='T:UTICA';c.dispatchEvent(new Event('change'));return document.querySelector('#pc-list .v').childNodes[0].textContent})()`);
    assert.equal(afterPlace,pcObserved.county);
    const placeProfile = await evaluate(`(()=>{
      const get = id => document.getElementById(id);
      const days = [...get('week-days').querySelectorAll('button')];
      const result = {
        place:get('profile-place').value, total:get('profile-stats').querySelector('b').textContent,
        link:get('profile-link').href, days:days.length, week:get('week-stats').querySelector('b').textContent,
        sum:days.filter(b=>!b.disabled).reduce((n,b)=>n+Number(b.querySelector('b').textContent.replaceAll(',','')),0),
        last:days.at(-1).querySelector('b').textContent
      };
      days.at(-1).click();
      result.map=get('total').textContent;
      get('profile-place').value='T:ROME';
      get('profile-place').dispatchEvent(new Event('change'));
      result.city=get('city').value;
      return result;
    })()`);
    assert.equal(placeProfile.place,'T:UTICA');
    assert.equal(placeProfile.total,fmt(expected.population.all.utica));
    assert.equal(new URL(placeProfile.link).searchParams.get('place'),'T:UTICA');
    assert.equal(new URL(placeProfile.link).hash,'#profile-section');
    assert.equal(placeProfile.days,7);
    assert.equal(placeProfile.week,fmt(placeProfile.sum));
    assert.equal(placeProfile.last,placeProfile.map);
    assert.equal(placeProfile.city,'T:ROME');
    await navigate(pageUrl+'?year=2024&rate=annual');
    const pcAnnual=await evaluate(`({value:document.querySelector('#pc-list [data-place="T:UTICA"] .v').textContent,coverage:document.querySelector('#pc-coverage').textContent,mode:document.querySelector('#pc-scale [aria-pressed="true"]').dataset.scale})`);
    const yearDays=expected.seasonal['2024'].reduce((s,a)=>s+a.days,0);
    assert.equal(pcAnnual.value,fmt1(expected.population.years['2024'].utica/pcObserved.pop['T:UTICA']*1000*366/yearDays));
    assert.equal(pcAnnual.mode,'annual');
    assert(pcAnnual.coverage.includes('not a measured full-year total'));
    const incompleteYear=Object.keys(expected.seasonal).find(y=>{
      const months=expected.seasonal[y];
      const totalDays=(Date.UTC(+y+1,0,1)-Date.UTC(+y,0,1))/864e5;
      return months.reduce((s,a)=>s+a.days,0)/totalDays<.9 || months.slice(1).some((a,m)=>a.days/new Date(Date.UTC(+y,m+1,0)).getUTCDate()<.8);
    });
    for (const query of ['rate=annual',...(incompleteYear ? ['year='+incompleteYear+'&rate=annual'] : []),'year=2024&month=1&rate=annual','year=2024&day=mon&rate=annual','year=2024&hour=0&rate=annual','date=2024-01-01&rate=annual']) {
      await navigate(pageUrl+'?'+query);
      const withheld=await evaluate(`({value:document.querySelector('#pc-list [data-place="T:UTICA"] .v').textContent,coverage:document.querySelector('#pc-coverage').textContent,bars:[...document.querySelectorAll('#pc-list .bar')].every(b=>b.hidden)})`);
      assert.equal(withheld.value,'\u2014',query);
      assert(withheld.coverage.includes('Rates withheld') && withheld.bars,query);
    }
    await evaluate(`document.querySelector('#reset').click()`);
    assert.equal(await evaluate(`document.querySelector('#pc-scale [aria-pressed="true"]').dataset.scale`),'observed');
    assert(!await evaluate(`location.search.includes('rate=annual')`));
    console.log('PASS: population rates match independent CSV totals, use assigned-location benchmarks and guard annual scaling including leap years');

    const group = await evaluate(`(()=>{document.querySelector('#reset').click();const c=document.querySelector('#cat');c.value='MEDICAL';c.dispatchEvent(new Event('change'));
      const before=document.querySelector('#total').textContent;document.querySelector('#mix button[data-mix^="g:"]').click();
      return {before,after:document.querySelector('#total').textContent,url:location.href,type:document.querySelector('#type').value}})()`);
    assert.notEqual(group.after, group.before);
    assert(group.type.startsWith('group:'));
    await navigate(group.url);
    assert.equal(await evaluate(`document.querySelector('#total').textContent`), group.after);
    console.log('PASS: grouped medical complaint filters and share links');

    const downloads = await evaluate(`(async()=>{document.querySelector('#reset').click();let blob;
      const create=URL.createObjectURL,click=HTMLAnchorElement.prototype.click;
      try {URL.createObjectURL=b=>{blob=b;return 'blob:review'};HTMLAnchorElement.prototype.click=function(){};
      document.querySelector('#dl-dispatches').click();const csv=await blob.text(),lines=csv.split('\\r\\n');
      document.querySelector('#dl-places').click();const places=await blob.text();
      return {rows:lines.length-1,header:lines[0],placesRows:places.split('\\r\\n').length-1}} finally {URL.createObjectURL=create;HTMLAnchorElement.prototype.click=click}})()`);
    assert.equal(downloads.rows, expected.total);
    for (const name of ['call_datetime', 'agency', 'reported_latitude', 'source_file', 'incident_cluster_id', 'reported_city_raw', 'matched_reference_name', 'matched_stretches']) assert(downloads.header.includes(name));
    assert(downloads.placesRows > 0);
    console.log('PASS: downloads retain all matching dispatches and source metadata');

    const keyboard = await evaluate(`(()=>{const cell=document.querySelector('#heat .cell[tabindex="0"]');cell.focus();
      cell.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));const next=document.activeElement.dataset.k;
      const date=document.querySelector('#cal .day.has[tabindex="0"]');date.focus();date.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
      const dated=location.search.includes('date=');document.querySelector('#reset').click();
      const urgency=document.querySelector('#urg-stack .col');urgency.focus();urgency.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
      const hourly=location.search.includes('hour=0');document.querySelector('#reset').click();
      const q=document.querySelector('#q');q.value='GENESEE';q.dispatchEvent(new Event('input'));
      const active=q.getAttribute('aria-activedescendant');
      const unnamed=[...document.querySelectorAll('[role="button"]')].filter(e=>!(e.innerText||e.textContent||'').trim()&&!e.getAttribute('aria-label')&&!e.title).length;
      return {next,dated,hourly,active,validActive:!!document.getElementById(active),unnamed}})()`);
    assert.equal(keyboard.next, 'cell:0:1');
    assert(keyboard.dated && keyboard.hourly && keyboard.validActive);
    assert.equal(keyboard.unnamed, 0);
    console.log('PASS: chart keyboard navigation, names and search active descendant');

    const shared = await evaluate(`(()=>{document.querySelector('#cmp-mode [data-m="year"]').click();document.querySelector('#pc-mode [data-m="V"]').click();return location.href})()`);
    await navigate(shared);
    assert.equal(await evaluate(`document.querySelector('#cmp-mode [aria-pressed="true"]').textContent`), 'Years');
    assert.equal(await evaluate(`document.querySelector('#pc-mode [aria-pressed="true"]').textContent`), 'Villages');
    // An explicit camera position must survive a link even when a town is selected.
    const cameraLink = new URL(shared);
    cameraLink.searchParams.set('view', '43.11,-75.25,15');
    cameraLink.searchParams.set('place', 'T:UTICA');
    await navigate(cameraLink.href);
    const camera = await evaluate(`(()=>{const url=new URL(location.href);return url.searchParams.get('view')})()`);
    const [latitude, longitude, zoom] = camera.split(',').map(Number);
    // Leaflet rounds projected centers to pixels; allow one pixel at this zoom.
    assert(Math.abs(latitude - 43.11) < 0.00004 && Math.abs(longitude + 75.25) < 0.00004);
    assert.equal(zoom, 15);
    console.log('PASS: comparison and population display modes survive shared links');

    for (const [width, height, mobile] of [[800, 600, false], [390, 844, true]]) {
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile });
      await evaluate(`scrollTo(0,0)`);
      await delay(200);
      const geometry = await evaluate(`({mapBottom:document.querySelector('#map').getBoundingClientRect().bottom,patternsTop:document.querySelector('#patterns').getBoundingClientRect().top,
        width:innerWidth,scrollWidth:document.body.scrollWidth,filterWidths:[...document.querySelectorAll('.filters select')].map(e=>e.getBoundingClientRect().width)})`);
      assert(geometry.mapBottom <= geometry.patternsTop + 1, JSON.stringify(geometry));
      assert(geometry.scrollWidth <= geometry.width);
      if (mobile) assert(Math.max(...geometry.filterWidths) - Math.min(...geometry.filterWidths) < 1);
    }
    await evaluate(`document.querySelector('#reset').click();document.documentElement.style.scrollBehavior='auto';document.activeElement.blur();scrollTo(0,0)`);
    await screenshot('mobile');
    const themes = await evaluate(`(()=>{document.querySelector('#theme [data-theme="light"]').click();const light=getComputedStyle(document.body).backgroundColor;
      document.querySelector('#theme [data-theme="dark"]').click();return [light,getComputedStyle(document.body).backgroundColor]})()`);
    assert.notEqual(themes[0], themes[1]);
    assert.deepEqual(errors, []);
    console.log('PASS: desktop/mobile layouts, themes and no JavaScript exceptions');

    await navigate(pageUrl);
    const medicalRead=()=>evaluate(`({summary:document.querySelector('#urg-insight').innerText,rows:[...document.querySelectorAll('#urg-table tr')].map(r=>[...r.children].slice(1).map(c=>c.textContent)),benchmark:document.querySelector('#urg-towns .avgmark')?.title})`);
    const medical=await medicalRead(), codedMedical=c=>c.slice(1).reduce((a,b)=>a+b,0);
    assert(await evaluate(`document.querySelector('#urg-hour-detail').getBoundingClientRect().height>0`),'Hourly medical details must remain visible outside the help popup');
    assert((await evaluate(`document.querySelector('#urg-table tr th').textContent`)).includes('00:00\u201301:00'));
    assert.equal(medical.rows.length,24);
    expected.medical.hours.forEach((c,h)=>{
      assert.equal(medical.rows[h][0],fmt(codedMedical(c)));
      assert.equal(medical.rows[h][1],fmt(c[0]));
      c.slice(1).forEach((n,k)=>assert(medical.rows[h][k+2].startsWith(fmt(n)+' (')));
    });
    const coded=expected.medical.hours.reduce((n,c)=>n+codedMedical(c),0),missing=expected.medical.hours.reduce((n,c)=>n+c[0],0);
    assert(medical.summary.includes(fmt(coded)+' with a priority code and '+fmt(missing)+' without one'));
    const [countyCoded,countyDE]=expected.medical.county;
    assert(medical.benchmark.includes((100*countyDE/countyCoded).toFixed(1)+'%') && medical.benchmark.includes(fmt(countyDE)+' of '+fmt(countyCoded)));
    await evaluate(`document.querySelector('#urg-table').closest('details').open=true;document.querySelector('#urg-stack [data-k="hour:7"]').click()`);
    const selectedMedical=await medicalRead(),h7=expected.medical.hours[7];
    assert(selectedMedical.summary.includes(fmt(codedMedical(h7))+' with a priority code and '+fmt(h7[0])+' without one'));
    assert.deepEqual(selectedMedical.rows,medical.rows,'Full-day table must remain visible under the hour filter');
    assert(await evaluate(`document.querySelector('#urg-table').closest('details').open`));
    await navigate(pageUrl+'?day=mon');
    const medKeyboard=await evaluate(`(()=>{const el=document.querySelector('#urg-stack [data-k="hour:6"]');el.focus();el.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));const moved=document.activeElement.dataset.k,detail=document.querySelector('#urg-hour-detail').innerText;document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));return {moved,detail,url:location.href}})()`);
    assert.equal(medKeyboard.moved,'hour:7');assert(medKeyboard.detail.includes('Delta:')&&medKeyboard.detail.includes('without a priority code'));
    assert.equal(new URL(medKeyboard.url).searchParams.get('day'),'mon');
    assert.equal(new URL(medKeyboard.url).searchParams.get('hour'),'7');
    const monday=expected.medical.mondayHours[7];
    assert((await medicalRead()).summary.includes(fmt(codedMedical(monday))+' with a priority code and '+fmt(monday[0])+' without one'));
    await evaluate(`(()=>{const e=document.querySelector('#medical-section [data-hour-picker]');e.value='8';e.dispatchEvent(new Event('change'))})()`);
    assert.equal(new URL(await evaluate('location.href')).searchParams.get('day'),'mon');
    await navigate(pageUrl+'?type=EMS%20CALL');
    const uncodedMedical=await medicalRead();
    assert(uncodedMedical.summary.includes('0 with a priority code')&&uncodedMedical.summary.includes('Priority shares unavailable.'));
    assert(!uncodedMedical.summary.includes('No medical dispatches'));
    assert(uncodedMedical.rows[0][2].includes('\u2014'),'Unavailable shares must use a dash');
    for(const [width,mobile] of [[1440,false],[320,true]]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile});
      await navigate(pageUrl);
      await evaluate(`document.querySelector('#medical-section').scrollIntoView({behavior:'instant',block:'start'})`);
      const bounds=await evaluate(`({width:innerWidth,scroll:document.body.scrollWidth,detail:document.querySelector('#urg-hour-detail').getBoundingClientRect().right})`);
      assert(bounds.scroll<=bounds.width&&bounds.detail<=bounds.width,JSON.stringify(bounds));
      await screenshot('medical-'+width);
    }
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl);
    console.log('PASS: medical priority counts, missing codes and county benchmark match CSV; hour/weekday filters, keyboard details, table and mobile layout work');
    const policeSummary=await evaluate(`document.querySelector('#pol-insight').innerText`);
    const policeTotal=expected.policeCounts.reduce((a,b)=>a+b,0);
    assert(policeSummary.includes('Of '+fmt(policeTotal)+' police dispatches,'));
    for(const count of expected.policeCounts) {
      const pct=100*count/policeTotal;
      const formatted=count===0?'0%':count===policeTotal?'100%':pct<0.1?'<0.1%':pct>99.9?'>99.9%':pct.toFixed(1)+'%';
      assert(policeSummary.includes(formatted+' ('+fmt(count)+')'));
    }
    assert(policeSummary.includes('This compares proportions, not dispatch volume.'));
    console.log('PASS: police summary percentages and counts match the CSV without rounding small shares to zero');
    const policeHour = await evaluate(`(()=>{
      const d=window.oneidaData,bytes=s=>s;
      const units=bytes(d.records.u),hours=bytes(d.records.h),police=new Set(['LOCAL_POLICE','SHERIFF','STATE_POLICE','CAMPUS_POLICE']);
      let expected=0;for(let i=0;i<units.length;i++)if(hours[i]===7&&police.has(d.agencyKind[units[i]]))expected++;
      document.querySelector('#pol-hour [data-k="hour:7"]').click();
      return {expected,text:document.querySelector('#pol-insight').innerText,legend:document.querySelector('#pol-list').parentElement.innerText};
    })()`);
    assert(policeHour.text.includes('Of ' + policeHour.expected.toLocaleString('en-US') + ' police dispatches,'));
    assert(policeHour.legend.includes('Other dispatch types'));
    assert(!policeHour.legend.includes('calls from the public'));
    console.log('PASS: police summary uses the selected hour and describes estimated dispatch types');

    const zeroMonth=Object.keys(expected.policeMonths).find(m=>expected.policeMonths[m].some(v=>v.n>=20&&v.initiated===0));
    await navigate(pageUrl + '?agency=Utica%20Police%20Department&year=2026&month='+zeroMonth);
    const zeroHour=expected.policeMonths[zeroMonth].findIndex(v=>v.n>=20 && v.initiated===0);
    assert(zeroHour>=0,'Expected an eligible hour with a genuine zero officer-initiated share');
    const policeMinimum = await evaluate(`({text:document.querySelector('#pol-insight').innerText,
      zero:document.querySelector('#pol-hour [data-k="hour:${zeroHour}"]').getAttribute('aria-label')})`);
    const range=String(zeroHour).padStart(2,'0')+':00\u2013'+String((zeroHour+1)%24).padStart(2,'0')+':00';
    assert(policeMinimum.text.includes('lowest during '+range+' (0%)') || policeMinimum.text.includes('0% at every hour with at least 20 dispatches.'));
    assert(policeMinimum.zero.includes('0% likely officer-initiated'));
    const sparseDate=Object.keys(expected.policeDates).sort().find(d=>expected.policeDates[d].some(n=>n>0&&n<20));
    const sparseHour=expected.policeDates[sparseDate].findIndex(n=>n>0&&n<20);
    await navigate(pageUrl+'?agency=Utica%20Police%20Department&date='+sparseDate);
    assert((await evaluate(`document.querySelector('#pol-hour [data-k="hour:${sparseHour}"]').getAttribute('aria-label')`)).includes('insufficient data'));
    console.log('PASS: genuine zero shares remain eligible and sparse hours are marked insufficient');

    await navigate(pageUrl + '?cat=MEDICAL&responder=EMS');
    const policeClick = await evaluate(`(()=>{
      // EMS hides police rows; restore responder while retaining the ignored medical filter.
      const a=document.querySelector('#agency');a.value='-1';a.dispatchEvent(new Event('change'));
      document.querySelector('#pol-list [data-u]').click();return {category:document.querySelector('#cat').value,total:document.querySelector('#total').innerText}})()`);
    assert.equal(policeClick.category, 'ALL');
    assert.notEqual(policeClick.total, '0');
    await navigate(pageUrl + '?cat=MEDICAL&responder=FIRE');
    const incompatibleClick = await evaluate(`(()=>{document.querySelector('#flow-kind [data-k="EMS"]').click();
      document.querySelector('#flow-list [data-dest]').click();return {responder:document.querySelector('#agency').value,total:document.querySelector('#total').innerText}})()`);
    assert.equal(incompatibleClick.responder, '-1');
    assert.notEqual(incompatibleClick.total, '0');
    console.log('PASS: analysis selections clear incompatible category and responder filters');

    await navigate(pageUrl);
    const outside = await evaluate(`(()=>{const before=document.querySelector('#out-list').innerText;
      const unknown=document.querySelector('#flow-insight').innerText;
      const c=document.querySelector('#city');c.value='T:UTICA';c.dispatchEvent(new Event('change'));
      const changed=document.querySelector('#out-list').innerText!==before;
      document.querySelector('#reset').click();const a=document.querySelector('#agency');
      const d=window.oneidaData;a.value=d.agencyTypes.indexOf('FIRE');a.dispatchEvent(new Event('change'));
      return {changed,unknown,out:document.querySelector('#out-list').innerText,
        kinds:[...document.querySelectorAll('#out-list [data-u]')].map(e=>d.agencyKind[+e.dataset.u])}})()`);
    assert(outside.changed);
    assert(outside.kinds.length > 0 && outside.kinds.every(k => k === 'FIRE'));
    assert(outside.unknown.includes('with known destinations'));
    assert(outside.unknown.includes(fmt(expected.fireUnknown) + ' dispatches with unknown destinations excluded'), outside.unknown + ' / expected ' + expected.fireUnknown);
    assert(outside.out.includes(fmt(expected.fireUnknown) + ' dispatches with unknown destinations excluded'), outside.out.slice(-120) + ' / expected ' + expected.fireUnknown);
    console.log('PASS: outside-town ranking applies place/responders and discloses unknown destinations');

    await navigate(pageUrl);
    const outsideAll = await evaluate(`(()=>{
      document.querySelector('#out-expand').click();
      const d=window.oneidaData;
      return [...document.querySelectorAll('#out-list [data-u]')].map(r=>({name:d.agencies[+r.dataset.u],text:r.innerText,value:r.querySelector('.v').innerText}));
    })()`);
    assert.equal(outsideAll.length, Object.values(expected.outside).filter(a => a.known >= 40).length);
    for (const row of outsideAll) {
      const a=expected.outside[row.name];
      assert(row.value.startsWith((100*a.out/a.known).toFixed(0)+'%'), row.name);
      assert(row.value.includes(`${fmt(a.out)} of ${fmt(a.known)} known`), row.name);
      assert(row.text.includes(`${fmt(a.unknown)} of ${fmt(a.known+a.unknown)} destinations unknown`), row.name);
      assert.equal(row.text.includes('Limited location coverage.'), a.unknown/(a.known+a.unknown)>=.2, row.name);
    }
    const townOutside = await evaluate(`(()=>{
      const c=document.querySelector('#city');c.value='T:WHITESTOWN';c.dispatchEvent(new Event('change'));
      const d=window.oneidaData;
      return [...document.querySelectorAll('#out-list [data-u]')].map(r=>({name:d.agencies[+r.dataset.u],value:r.querySelector('.v').innerText}));
    })()`);
    for (const name of ['COCVAC Ambulance','New York Mills Fire Department']) {
      const row=townOutside.find(r=>r.name===name), a=expected.outside[name];
      assert(row, name);
      assert(row.value.startsWith((100*a.out/a.known).toFixed(0)+'%'), name+' must retain its all-destination percentage');
    }
    await navigate(pageUrl);
    const retained = await evaluate(`(()=>{
      const button=document.querySelector('#out-expand');button.click();
      const rows=[...document.querySelectorAll('#out-list [data-u]')],last=rows.at(-1),u=last.dataset.u;
      last.click();button.click();
      const selected=document.querySelector('#out-list [data-u="'+u+'"]');
      return {name:window.oneidaData.agencies[+u],selected:!!selected?.classList.contains('on'),expanded:button.getAttribute('aria-expanded'),count:document.querySelectorAll('#out-list [data-u]').length,text:document.querySelector('#out-list').innerText};
    })()`);
    assert(retained.selected);
    assert.equal(retained.expanded,'false');
    assert.equal(retained.count,13);
    assert(retained.text.includes('Selected agency also shown.'));
    await navigate(pageUrl+'?date=2024-01-01&agency='+encodeURIComponent(retained.name));
    const sparseOutside=await evaluate(`(()=>{const r=document.querySelector('#out-list .on');return {text:r?.innerText,value:r?.querySelector('.v').innerText}})()`);
    assert(sparseOutside.text.includes('Fewer than 40 known destinations; percentage withheld.'));
    assert(!sparseOutside.value.includes('%'));
    await navigate(pageUrl);
    for (const width of [1440,320]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width===320});
      for (const theme of ['light','dark']) {
        const layout=await evaluate(`(()=>{
          document.documentElement.dataset.theme='${theme}';
          const panel=document.querySelector('#outside-section');panel.scrollIntoView({behavior:'instant',block:'start'});
          const box=panel.getBoundingClientRect();
          return {fits:panel.scrollWidth<=panel.clientWidth,rows:[...panel.querySelectorAll('.rank-row')].every(r=>r.scrollWidth<=r.clientWidth),left:box.left,right:box.right,width:innerWidth};
        })()`);
        assert(layout.fits && layout.rows && layout.left>=0 && layout.right<=layout.width, JSON.stringify(layout));
        await screenshot('agency-coverage-'+width+'-'+theme);
      }
    }
    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    console.log('PASS: agency coverage percentages retain all destinations, disclose missing locations, expand fully and retain sparse selections');

    await navigate(pageUrl + '?place=C%3AHERKIMER');
    const countyRoute = await evaluate(`(()=>{const row=document.querySelector('#flow-list [data-dest="C:HERKIMER"]');
      if(!row)return null;row.click();return {place:document.querySelector('#city').value,url:location.href}})()`);
    assert(countyRoute);
    assert.equal(countyRoute.place, 'C:HERKIMER');
    assert(new URL(countyRoute.url).searchParams.get('place') === 'C:HERKIMER');
    // A county route must also work when selected from a different place filter.
    await navigate(pageUrl);
    const countyClick = await evaluate(`(()=>{const list=document.querySelector('#flow-list');
      const row=document.createElement('div');row.dataset.dest='C:HERKIMER';list.append(row);row.click();return document.querySelector('#city').value})()`);
    assert.equal(countyClick, 'C:HERKIMER');
    console.log('PASS: county destinations can be selected through route controls');

    const smallSample = await evaluate(`(()=>{const d=window.oneidaData,bytes=s=>s;
      const units=bytes(d.records.u),dates=d.records.d,counts=new Map();
      for(let i=0;i<units.length;i++)if(d.agencyKind[units[i]]==='CAMPUS_POLICE'){
        const key=dates[i]+':'+units[i];counts.set(key,(counts.get(key)||0)+1)}
      const days=[...new Set([...counts.keys()].map(k=>+k.split(':')[0]))];
      return d.dates[days.find(day=>[...counts].filter(([k])=>+k.split(':')[0]===day).every(([,n])=>n<20))];})()`);
    assert(smallSample);
    await navigate(pageUrl + '?responder=CAMPUS_POLICE&date=' + smallSample);
    const sampleText = await evaluate(`document.querySelector('#pol-list').innerText`);
    assert(sampleText.includes('fewer than 20'));
    assert(!sampleText.includes('No police dispatches'));
    assert.deepEqual(errors, []);
    console.log('PASS: department ranking distinguishes a small sample from no matching dispatches');

    await navigate(pageUrl);
    await evaluate(`document.documentElement.style.scrollBehavior='auto';document.querySelector('#pol-hour').scrollIntoView({behavior:'instant',block:'center'})`);
    await screenshot('policing-mobile');
    await evaluate(`document.querySelector('#flowmap').scrollIntoView({behavior:'instant',block:'center'})`);
    await screenshot('flows-mobile');

    await navigate(pageUrl);
    await evaluate(`(()=>{const q=document.querySelector('#q');q.value='GENESEE';q.dispatchEvent(new Event('input'));
      q.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));q.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));})()`);
    assert.equal(await evaluate(`document.querySelector('#q').getAttribute('aria-expanded')`), 'false');
    assert.deepEqual(errors, []);
    console.log('PASS: Escape then Enter safely closes street suggestions');

    await navigate(pageUrl + '?year=2026');
    const yearTrend = await evaluate(`({years:[...document.querySelectorAll('#trend svg')].map(e=>e.dataset.year),text:document.querySelector('#trend-insight').innerText})`);
    assert.deepEqual(yearTrend.years, ['2026']);
    assert(!yearTrend.text.includes('2024'));
    const trendKeys = await evaluate(`(()=>{const chart=document.querySelector('#trend svg');chart.focus();
      chart.dispatchEvent(new KeyboardEvent('keydown',{key:'Home',bubbles:true}));
      chart.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));
      const detail=document.querySelector('#trend-detail-2026').innerText;
      chart.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
      const d=window.oneidaData;
      return {date:new URL(location.href).searchParams.get('date'),expected:d.dates.filter(s=>s.startsWith('2026'))[1],detail,focused:document.activeElement.dataset.year}})()`);
    assert.equal(trendKeys.date, trendKeys.expected);
    assert.equal(trendKeys.focused, '2026');
    assert(trendKeys.detail.includes('dispatches'));
    console.log('PASS: trend honors year filters and supports keyboard exploration and selection');

    await navigate(pageUrl);
    const rankFocus = await evaluate(`(()=>{const row=document.querySelector('#resp-list [data-u]');const unit=row.dataset.u;row.focus();
      row.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
      return {unit,focused:document.activeElement.dataset.u}})()`);
    assert.equal(rankFocus.focused, rankFocus.unit);
    await send('Input.dispatchKeyEvent', { type:'keyDown',key:'Tab',code:'Tab',windowsVirtualKeyCode:9 });
    await send('Input.dispatchKeyEvent', { type:'keyUp',key:'Tab',code:'Tab',windowsVirtualKeyCode:9 });
    const focusStyle = await evaluate(`({style:getComputedStyle(document.activeElement).outlineStyle,width:getComputedStyle(document.activeElement).outlineWidth})`);
    assert.equal(focusStyle.style, 'solid');
    assert.equal(focusStyle.width, '2px');
    console.log('PASS: agency filtering preserves keyboard focus and visible focus styling');

    await navigate(pageUrl + '?place=T%3AROME');
    const resetSearch = await evaluate(`(()=>{const q=document.querySelector('#q');q.value='GENESEE';q.dispatchEvent(new Event('input'));document.querySelector('#sugg li').click();
      const before=document.querySelector('#qnote').innerText;document.querySelector('#reset').click();
      return {before,query:q.value,note:document.querySelector('#qnote').innerText,suggestions:document.querySelector('#sugg').childElementCount}})()`);
    assert(resetSearch.before.includes('No dispatches'));
    assert.equal(resetSearch.query, '');assert.equal(resetSearch.note, '');assert.equal(resetSearch.suggestions, 0);
    console.log('PASS: reset clears search text, suggestions and stale messages');

    const flowLink = await evaluate(`(()=>{document.querySelector('#flow-kind [data-k="EMS"]').click();return {url:location.href,reset:document.querySelector('#reset').hidden}})()`);
    assert.equal(flowLink.reset, false);
    await navigate(flowLink.url);
    assert.equal(await evaluate(`document.querySelector('#flow-kind [aria-pressed="true"]').dataset.k`), 'EMS');
    await evaluate(`document.querySelector('#reset').click()`);
    assert.equal(await evaluate(`document.querySelector('#flow-kind [aria-pressed="true"]').dataset.k`), 'FIRE');
    assert.equal(new URL(await evaluate(`location.href`)).searchParams.get('flow'), null);
    console.log('PASS: response-flow mode survives sharing and returns to fire on reset');

    await navigate(pageUrl + '?cat=PROPERTY_CRIME&responder=EMS');
    assert.equal(await evaluate(`document.querySelector('#total').innerText`), '0');
    const emptyHeat = await evaluate(`document.querySelector('#heat-insight').innerText`);
    assert(emptyHeat.includes('No dispatches'));
    assert(!emptyHeat.includes('Busiest') && !emptyHeat.includes('peak'));
    console.log('PASS: empty heatmap suppresses busiest/quietest claims');

    await navigate(pageUrl);
    for (const theme of ['light','dark']) {
      await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click()`);await delay(100);
      const ratios = await evaluate(`(()=>{const rgb=s=>s.match(/[\\d.]+/g).slice(0,3).map(Number);
        const lum=s=>rgb(s).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
        const contrast=(a,b)=>{const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)};
        const labels=[...document.querySelectorAll('#resp-size span')].filter(e=>e.innerText.trim()).map(e=>{const s=getComputedStyle(e);return contrast(s.color,s.backgroundColor)});
        const avg=getComputedStyle(document.querySelector('#trend .avg')).stroke,bg=getComputedStyle(document.querySelector('#trend').closest('.card')).backgroundColor;
        return {labels,average:contrast(avg,bg)}})()`);
      assert(ratios.labels.every(r=>r>=4.5), JSON.stringify(ratios));
      assert(ratios.average>=3, JSON.stringify(ratios));
    }
    console.log('PASS: incident percentages and trend averages have readable contrast in both themes');

    const archiveYears = Object.keys(expected.seasonal).sort();
    const yearControls = await evaluate(`[...document.querySelectorAll('#year button')]
      .slice(1).map(b=>b.firstChild.textContent)`);
    assert.deepEqual(yearControls, archiveYears);
    const archiveRange = archiveYears.length === 1 ? archiveYears[0] : archiveYears[0]+'-'+archiveYears.at(-1);
    assert((await evaluate(`document.querySelector('meta[name=description]').content`)).includes(archiveRange));

    for (const width of [320,390]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:true});await delay(150);
      const narrow = await evaluate(`({inner:innerWidth,scroll:document.documentElement.scrollWidth,
        cards:[...document.querySelectorAll('.card')].filter(e=>e.scrollWidth>e.clientWidth+2).map(e=>e.querySelector('h2')?.innerText),
        pickerHeights:[...document.querySelectorAll('[data-hour-picker],#report-date')].map(e=>e.getBoundingClientRect().height),
        years:[...document.querySelectorAll('#trend svg')].map(e=>e.dataset.year),
        mobileSpikeLabels:document.querySelectorAll('#trend .spike text').length})`);
      assert(narrow.inner<=width && narrow.scroll<=width, JSON.stringify(narrow));
      assert.deepEqual(narrow.cards, []);
      assert(narrow.pickerHeights.every(h=>h>=44));
      assert.deepEqual(narrow.years, Object.keys(expected.seasonal).sort());
    }
    await screenshot('narrow-mobile');
    await evaluate(`document.documentElement.style.scrollBehavior='auto';document.querySelector('#trend').scrollIntoView({behavior:'instant',block:'start'})`);
    await screenshot('yearly-trends-mobile');
    await send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:1});
    const tapPoint = await evaluate(`(()=>{const svg=document.querySelector('#trend svg');svg.scrollIntoView({behavior:'instant',block:'center'});const r=svg.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
    await send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[tapPoint]});await send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    assert(new URL(await evaluate(`location.href`)).searchParams.has('date'));
    await send('Emulation.setTouchEmulationEnabled',{enabled:false});
    const pickers = await evaluate(`(()=>{document.querySelector('#reset').click();const hour=document.querySelector('[data-hour-picker]');hour.value='7';hour.dispatchEvent(new Event('change'));
      const day=document.querySelector('#report-date');day.value=day.options[1].value;day.dispatchEvent(new Event('change'));
      return {url:location.href,hours:[...document.querySelectorAll('[data-hour-picker]')].map(e=>e.value)}})()`);
    assert(new URL(pickers.url).searchParams.has('date'));
    assert.deepEqual(pickers.hours, ['7','7','7']);
    assert.deepEqual(errors, []);
    console.log('PASS: narrow layouts, separate yearly trends, mobile taps and large date/hour pickers');

    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await navigate(pageUrl + '?cat=MEDICAL');
    await evaluate(`document.querySelector('#reset-map').click()`);
    const countyCamera = await evaluate(`new URL(location.href).searchParams.get('view').split(',').map(Number)`);
    await navigate(pageUrl + '?cat=MEDICAL&view=0,0,15');
    const limitedCamera = await evaluate(`(()=>{const view=new URL(location.href).searchParams.get('view').split(',').map(Number),d=window.oneidaData,points=[];
      function collect(a){if(typeof a[0]==='number'){points.push(a);return}a.forEach(collect)}d.basemap.towns.forEach(t=>collect(t.rings));
      return {view,south:Math.min(...points.map(p=>p[0])),north:Math.max(...points.map(p=>p[0])),west:Math.min(...points.map(p=>p[1])),east:Math.max(...points.map(p=>p[1]))}})()`);
    const nearCounty = view => view[0] >= limitedCamera.south - (limitedCamera.north-limitedCamera.south)*.15 - .001 &&
      view[0] <= limitedCamera.north + (limitedCamera.north-limitedCamera.south)*.15 + .001 &&
      view[1] >= limitedCamera.west - (limitedCamera.east-limitedCamera.west)*.15 - .001 &&
      view[1] <= limitedCamera.east + (limitedCamera.east-limitedCamera.west)*.15 + .001;
    assert(nearCounty(limitedCamera.view), JSON.stringify(limitedCamera));
    const mapPoint=await evaluate(`(()=>{const r=document.querySelector('#map').getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
    await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:mapPoint.x,y:mapPoint.y});
    await send('Input.dispatchMouseEvent',{type:'mousePressed',x:mapPoint.x,y:mapPoint.y,button:'left',buttons:1,clickCount:1});
    for(let step=1;step<=6;step++)await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:mapPoint.x+step*500,y:mapPoint.y+step*300,button:'left',buttons:1});
    await send('Input.dispatchMouseEvent',{type:'mouseReleased',x:mapPoint.x+3000,y:mapPoint.y+1800,button:'left',clickCount:1});await delay(250);
    const dragged=await evaluate(`new URL(location.href).searchParams.get('view').split(',').map(Number)`);
    assert(nearCounty(dragged), JSON.stringify(dragged));
    const resetCounty = await evaluate(`(()=>{document.querySelector('#reset-map').click();return {view:new URL(location.href).searchParams.get('view').split(',').map(Number),category:document.querySelector('#cat').value}})()`);
    // Leaflet rounds projected centers to pixels when fitting after a drag.
    const countyPixel = 360 / (256 * 2 ** countyCamera[2]);
    assert(Math.abs(resetCounty.view[0]-countyCamera[0])<=countyPixel && Math.abs(resetCounty.view[1]-countyCamera[1])<=countyPixel,JSON.stringify(resetCounty));
    assert.equal(resetCounty.view[2],countyCamera[2]);
    assert.equal(resetCounty.category,'MEDICAL');
    console.log('PASS: county bounds constrain shared cameras and large drags; Show county preserves filters');

    for(const [width,height,mobile] of [[390,844,true],[1440,900,false]]){
      await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile});await delay(200);
      const resized=await evaluate(`new URL(location.href).searchParams.get('view').split(',').map(Number)`);
      assert(Math.abs(resized[0]-countyCamera[0])<.02 && Math.abs(resized[1]-countyCamera[1])<.02,JSON.stringify(resized));
      await evaluate(`document.querySelector('#reset-flow-map').click()`);
      assert.equal(await evaluate(`document.querySelector('#reset-flow-map').getAttribute('aria-label')`),'Reset map to show all of Oneida County');
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: county overview remains centered across mobile/desktop resizing and both maps expose reset controls');

    // Preserve the Seasons checks for when the panel is restored.
    if (await evaluate(`!!document.querySelector('#seasons-section')`)) {
    async function checkSeasons(stats, years) {
      const actual = await evaluate(`({years:[...document.querySelectorAll('#season-coverage tbody tr')].map(e=>e.dataset.year),
        bars:[...document.querySelectorAll('#season-top button')].map(e=>({rate:e.dataset.rate,days:+e.dataset.days,disabled:e.disabled})),
        cells:[...document.querySelectorAll('#season-coverage tbody tr')].map(e=>[...e.querySelectorAll('td')].map(c=>c.innerText))})`);
      assert.deepEqual(actual.years, years);
      for (let m=1;m<=12;m++) {
        const n=years.reduce((s,y)=>s+(stats[y]?.[m].n||0),0), days=years.reduce((s,y)=>s+(stats[y]?.[m].days||0),0);
        assert.equal(actual.bars[m-1].days,days);
        assert.equal(actual.bars[m-1].disabled,days===0);
        if(days) assert(Math.abs(+actual.bars[m-1].rate-n/days)<1e-9);
        else assert.equal(actual.bars[m-1].rate,'');
        years.forEach((y,i)=>{
          const v=stats[y]?.[m];
          assert(actual.cells[i][m-1].startsWith(v?.days ? (v.n/v.days).toLocaleString('en-US',{minimumFractionDigits:1,maximumFractionDigits:1}) : 'No reports'),actual.cells[i][m-1]);
        });
      }
    }
    const seasonYears=Object.keys(expected.seasonal).sort();
    await navigate(pageUrl);
    await checkSeasons(expected.seasonal,seasonYears);
    assert(await evaluate(`!!document.querySelector('.section-nav a[href="#seasons-section"]')`));
    await evaluate(`document.querySelector('#seasons-section').scrollIntoView({behavior:'instant',block:'start'})`);
    await screenshot('seasons-desktop');
    console.log('PASS: pooled monthly rates and per-year coverage match independent CSV counts');

    await navigate(pageUrl+'?year=2025');
    await checkSeasons(expected.seasonal,['2025']);
    const months2025=expected.seasonal['2025'].slice(1).filter((v,k)=>v.days/new Date(Date.UTC(2025,k+1,0)).getUTCDate()>=.8).length;
    if(months2025<6) assert.equal(await evaluate(`document.querySelectorAll('#season-grid .season-card').length`),0);
    await navigate(pageUrl+'?day=mon');
    await checkSeasons(expected.seasonalMonday,seasonYears);
    console.log('PASS: selected years, missing months and weekday denominators are handled correctly');

    await navigate(pageUrl+'?month=11&compare=year&compareA=2024&compareB=2025');
    assert.equal(await evaluate(`document.querySelector('#total').textContent`),fmt(seasonYears.reduce((s,y)=>s+expected.seasonal[y][11].n,0)));
    const november=await evaluate(`({counts:[...document.querySelectorAll('#cmp-out .cmp-summary tbody tr:first-child td')].slice(1).map(e=>e.textContent),
      trendDates:[...document.querySelectorAll('#trend svg')].map(e=>e.dataset.year),chip:document.querySelector('[data-clear="month"]').innerText})`);
    assert.deepEqual(november.counts,['2024','2025'].map(y=>expected.seasonal[y][11].days ? fmt(expected.seasonal[y][11].n) : 'No reports available'));
    assert(november.chip.includes('November'));
    await checkSeasons(expected.seasonal,seasonYears); // The month axis retains context.
    await evaluate(`document.querySelector('#season-top [data-month="6"]').focus();document.activeElement.click()`);
    assert.equal(new URL(await evaluate('location.href')).searchParams.get('month'),'6');
    assert.equal(await evaluate(`document.activeElement.dataset.month`),'6');
    await evaluate(`document.querySelector('[data-clear="month"]').click()`);
    assert(!new URL(await evaluate('location.href')).searchParams.has('month'));
    console.log('PASS: month filtering, year comparisons, shared links and keyboard focus stay consistent');

    const oneDate=[...fs.readFileSync(path.resolve(__dirname,'../output/oneida_911_records.csv'),'utf8').matchAll(/2024-11-\d\d/g)][0][0];
    await navigate(pageUrl+'?date='+oneDate+'&month=11');
    await evaluate(`document.querySelector('#season-top [data-month="11"]').click()`);
    assert.equal(new URL(await evaluate('location.href')).searchParams.get('date'),oneDate);
    assert(!new URL(await evaluate('location.href')).searchParams.has('month'));
    assert.equal(await evaluate(`document.querySelectorAll('#season-grid .season-card').length`),0);
    console.log('PASS: single-date selections do not fabricate seasonal patterns or disappear when clearing the month');

    await navigate(pageUrl);
    const groupName=await evaluate(`(()=>{const b=document.querySelector('#season-grid [data-g]');const t=b.textContent;b.click();return t})()`);
    const seasonalFilter=new URL(await evaluate('location.href')).searchParams;
    assert(seasonalFilter.has('group') || seasonalFilter.has('type'));
    assert.equal(await evaluate(`document.querySelector('#season-grid [data-g]').textContent`),groupName);
    await evaluate(`document.querySelector('#reset').click()`);
    for(const theme of ['light','dark']) {
      await send('Emulation.setDeviceMetricsOverride',{width:320,height:844,deviceScaleFactor:1,mobile:true});
      await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click();document.querySelector('#seasons-section').scrollIntoView({behavior:'instant',block:'start'})`);
      const overflow=await evaluate(`({width:innerWidth,scroll:document.documentElement.scrollWidth,card:document.querySelector('#seasons-section').clientWidth,content:document.querySelector('#seasons-section').scrollWidth})`);
      assert(overflow.scroll<=overflow.width && overflow.content<=overflow.card+2,JSON.stringify(overflow));
      await screenshot('seasons-mobile-'+theme);
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: seasonal call filters and 320px layouts work in both themes without JavaScript errors');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});

    } else {
      await navigate(pageUrl);
      assert.equal(await evaluate(`document.querySelectorAll('#seasons-section,.section-nav a[href="#seasons-section"]').length`),0);
      await navigate(pageUrl+'?month=11&compare=year&compareA=2024&compareB=2025');
      const years=Object.keys(expected.seasonal);
      assert.equal(await evaluate(`document.querySelector('#total').textContent`),fmt(years.reduce((n,y)=>n+expected.seasonal[y][11].n,0)));
      assert.deepEqual(await evaluate(`[...document.querySelectorAll('#cmp-out .cmp-summary tbody tr:first-child td')].slice(1).map(e=>e.textContent)`),
        ['2024','2025'].map(y=>expected.seasonal[y][11].days ? fmt(expected.seasonal[y][11].n) : 'No reports available'));
      await evaluate(`document.querySelector('[data-clear="month"]').click()`);
      assert(!new URL(await evaluate('location.href')).searchParams.has('month'));
      assert.deepEqual(errors,[]);
      console.log('PASS: Seasons panel and navigation are disabled; saved month filters still work');
    }

    await navigate(pageUrl);
    for (const [width,height,mobile] of [[1440,900,false],[800,600,false],[390,844,true],[320,844,true]]) {
      await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile});
      for(const theme of ['light','dark']) {
        await evaluate(`document.querySelector('#theme [data-theme="${theme}"]').click();document.querySelector('#coverage-section').scrollIntoView({behavior:'instant',block:'start'})`);
        const layout=await evaluate(`(()=>{const card=document.querySelector('#coverage-section'),c=card.getBoundingClientRect(),p=document.querySelector('#patterns').getBoundingClientRect(),
          t=document.querySelector('#time-patterns-section').getBoundingClientRect(),f=document.querySelector('#flows-section').getBoundingClientRect(),
          year=document.querySelector('#cal .cal-year:not([hidden]) .cal'),labels=year.querySelectorAll('.mlab');
          return {width:innerWidth,scroll:document.documentElement.scrollWidth,cardWidth:c.width,available:p.width,height:c.height-document.querySelector('#coverage-weather').offsetHeight,years:document.querySelectorAll('#cal .cal-year:not([hidden])').length,
            ordered:t.bottom<=c.top+1&&c.bottom<=f.top+1,grids:[...document.querySelectorAll('#cal .cal')].map(g=>({width:g.clientWidth,scroll:g.scrollWidth})),
            months:[...labels].map(e=>({left:e.getBoundingClientRect().left,right:e.getBoundingClientRect().right,top:e.getBoundingClientRect().top})),
            left:c.left,right:c.right,days:document.querySelectorAll('#cal .day').length,picker:document.querySelector('#report-date').getBoundingClientRect().height}})()`);
        assert(layout.ordered,JSON.stringify(layout));
        assert(Math.abs(layout.cardWidth-layout.available)<2,JSON.stringify(layout));
        assert(layout.scroll<=width && layout.height<=height-24,JSON.stringify(layout));
        // Older years collapse, so the card must fit whatever the number of years.
        assert.equal(layout.years,Math.min(Object.keys(expected.seasonal).length,Object.keys(expected.seasonal).length>3 ? 2 : 3));
        assert(layout.grids.every(g=>g.scroll<=g.width+1),JSON.stringify(layout));
        assert(layout.months.every(m=>m.left>=layout.left && m.right<=layout.right),JSON.stringify(layout));
        assert.equal(layout.days,Object.keys(expected.seasonal).reduce((n,y)=>n+(Date.UTC(+y+1,0,1)-Date.UTC(+y,0,1))/864e5,0));
        assert(layout.picker>=44);
        assert.equal(layout.months[6].top>layout.months[0].top,width<=600);
        await screenshot('coverage-'+width+'-'+theme);
        await evaluate(`document.querySelector('#population-section').scrollIntoView({behavior:'instant',block:'start'})`);
        const pcLayout=await evaluate(`(()=>{const p=document.querySelector('#population-section'),r=p.getBoundingClientRect();return {fits:p.scrollWidth<=p.clientWidth,left:r.left,right:r.right,width:innerWidth,rows:[...p.querySelectorAll('.rank-row')].every(e=>e.scrollWidth<=e.clientWidth),buttons:[...p.querySelectorAll('#pc-scale button')].every(e=>e.scrollHeight<=e.clientHeight && e.getBoundingClientRect().height>=42)}})()`);
        assert(pcLayout.fits && pcLayout.rows && pcLayout.buttons && pcLayout.left>=0 && pcLayout.right<=pcLayout.width,JSON.stringify(pcLayout));
        await screenshot('population-'+width+'-'+theme);
        await evaluate(`document.querySelector('#compare-section').scrollIntoView({behavior:'instant',block:'start'})`);
        const compareLayout=await evaluate(`(()=>{const p=document.querySelector('#compare-section'),r=p.getBoundingClientRect();return {fits:p.scrollWidth<=p.clientWidth,left:r.left,right:r.right,width:innerWidth,summary:p.querySelector('.cmp-summary').getBoundingClientRect().width,available:p.clientWidth}})()`);
        assert(compareLayout.fits && compareLayout.left>=0 && compareLayout.right<=compareLayout.width && compareLayout.summary<=compareLayout.available,JSON.stringify(compareLayout));
        await screenshot('compare-'+width+'-'+theme);
        if(width===1440 || width===390) {
          await evaluate(`document.querySelector('#flows-section').scrollIntoView({behavior:'instant',block:'start'})`);
          await screenshot('connections-'+width+'-'+theme);
        }
      }
    }
    await send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:1});
    const older=await evaluate(`(()=>{const all=document.querySelector('#cal-all'),shown=()=>document.querySelectorAll('#cal .cal-year:not([hidden])').length;
      const tabStop=()=>[...document.querySelectorAll('#cal .day[tabindex="0"]')].map(e=>e.offsetWidth>0);
      const out={collapsed:shown(),stops:[tabStop()],offered:!all.hidden,label:all.textContent};
      all.click();out.open=shown();out.expanded=all.getAttribute('aria-expanded');out.stops.push(tabStop());out.scroll=document.documentElement.scrollWidth;out.width=innerWidth;
      all.click();out.closed=shown();
      document.querySelector('#year [data-v="0"]').click();out.first=!document.querySelector('#cal .cal-year').hidden;out.filtered=shown();out.stops.push(tabStop());
      document.querySelector('#year [data-v="-1"]').click();return out})()`);
    const yearCount=Object.keys(expected.seasonal).length;
    assert.equal(older.offered,yearCount>3);
    assert.equal(older.open,yearCount);
    assert.equal(older.closed,older.collapsed);
    assert(older.first && older.filtered===older.collapsed,'Choosing an older year shows it without growing the card');
    assert(older.stops.every(s=>s.length===1 && s[0]),'Tab must reach one visible day');
    assert(older.scroll<=older.width);
    if(older.offered) { assert.equal(older.expanded,'true'); assert(older.label.includes(yearCount)); }
    const coverageTap=await evaluate(`(()=>{const e=document.querySelector('#cal .day.has[aria-label*="Jul 1, 2024"]');if(!e.offsetWidth)document.querySelector('#cal-all').click();e.scrollIntoView({behavior:'instant',block:'center'});const r=e.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
    await send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[coverageTap]});
    await send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    assert.equal(new URL(await evaluate('location.href')).searchParams.get('date'),'2024-07-01');
    await send('Emulation.setTouchEmulationEnabled',{enabled:false});
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    assert.deepEqual(errors,[]);
    console.log('PASS: coverage fills the screen without horizontal scrolling in both themes; connections follow both time panels and calendar taps work');

    const injected = await send('Page.addScriptToEvaluateOnNewDocument', { source: `const originalParse=JSON.parse;JSON.parse=function(...args){const d=originalParse.apply(this,args);if(d&&d.records&&d.population)d.population={};return d}` });
    await navigate(pageUrl + '?test=missing-population');
    assert((await evaluate(`document.querySelector('#pc-list').innerText`)).includes('unavailable'));
    assert.equal(await evaluate(`document.querySelector('#total').textContent`), fmt(expected.total));
    assert.deepEqual(errors, []);
    await send('Page.removeScriptToEvaluateOnNewDocument', { identifier: injected.identifier });
    console.log('PASS: missing optional population data does not interrupt initialization');

    const slow = await send('Page.addScriptToEvaluateOnNewDocument', { source: `const originalFetch=fetch;window.fetch=(...args)=>new Promise(resolve=>setTimeout(resolve,1200)).then(()=>originalFetch(...args));` });
    await send('Page.navigate', { url: pageUrl + '?test=loading' });
    for (let i=0;i<40;i++) { if(await evaluate(`!!document.querySelector('#load-message')`)) break; await delay(50); }
    assert(await evaluate(`!document.querySelector('#load-status').hidden && document.querySelector('.app').inert && document.querySelector('h1').textContent.includes('Oneida')`));
    for(let i=0;i<80;i++) { if(await evaluate(`document.querySelector('#load-status').hidden`)) break; await delay(100); }
    assert.equal(await evaluate(`document.querySelector('#total').textContent`),fmt(expected.total));
    await send('Page.removeScriptToEvaluateOnNewDocument', { identifier: slow.identifier });

    const broken = await send('Page.addScriptToEvaluateOnNewDocument', { source: `window.fetch=()=>Promise.resolve(new Response('',{status:503}));` });
    await send('Page.navigate', { url: pageUrl + '?test=failed-download' });
    for(let i=0;i<80;i++) { if(await evaluate(`document.querySelector('#load-status')?.getAttribute('role')==='alert'`)) break; await delay(100); }
    assert(await evaluate(`!document.querySelector('#load-retry').hidden && document.querySelector('.app').inert && document.querySelector('#load-message').textContent.includes('could not load')`));
    await send('Page.removeScriptToEvaluateOnNewDocument', { identifier: broken.identifier });
    await evaluate(`document.querySelector('#load-retry').click()`);
    for(let i=0;i<80;i++) { if(await evaluate(`document.querySelector('#load-status')?.hidden`)) break; await delay(100); }
    assert.equal(await evaluate(`document.querySelector('#total').textContent`),fmt(expected.total));
    console.log('PASS: shell appears while data loads; failed downloads show a working retry without enabling incomplete controls');

    await send('Network.setBlockedURLs', { urls: ['*fonts.googleapis.com*','*fonts.gstatic.com*','*cdnjs.cloudflare.com*','*assets/*'] });
    const blockedByPolicy = `(async()=>{
      const blocked=[];document.addEventListener('securitypolicyviolation',e=>blocked.push(e.effectiveDirective));
      const holder=document.createElement('div');
      holder.innerHTML='<img src="data:," onerror="window.policyBroken=1"><img src="https://example.invalid/x.png">';
      const script=document.createElement('script');script.textContent='window.policyBroken=1';
      document.body.append(holder,script);
      await fetch('https://example.invalid/').catch(()=>{});
      await new Promise(resolve=>setTimeout(resolve,300));
      holder.remove();script.remove();
      return {ran:!!window.policyBroken,blocked:[...new Set(blocked)].sort()};
    })()`;
    const policyWorks = async name => {
      assert.deepEqual(errors, []);
      const result = await evaluate(blockedByPolicy);
      assert(!result.ran, name + ' must not run injected code');
      assert.deepEqual(result.blocked, ['connect-src','img-src','script-src-attr','script-src-elem'], name);
      await delay(100);
      assert(errors.length, 'Blocked content must reach the error check');
      errors.length = 0; // The probes above are reported as errors on purpose.
    };
    await policyWorks('Hosted page');
    await navigate(pathToFileURL(path.resolve(__dirname, '../output/map/oneida_911_map.html')).href);
    assert.equal(await evaluate(`document.querySelector('#total').textContent`),fmt(expected.total));
    assert(await evaluate(`window.oneidaData.records.z instanceof Uint32Array && !document.querySelector('.app').inert`));
    await policyWorks('Offline copy');
    console.log('PASS: content policy blocks injected scripts, handlers and outside requests; page code runs without violations');
    console.log('PASS: standalone map initializes from a local file with all external data assets blocked');
    if (shots) console.log('Review screenshots: ' + shots);
  } finally {
    if (ws?.readyState === WebSocket.OPEN) { try { await send('Browser.close'); } catch (_) {} ws.close(); }
    else browser.kill();
    clearTimeout(watchdog);
    server.closeAllConnections(); server.close();
    // Remove only this run's profile, once its browser has let go of it.
    await Promise.race([exited, delay(10000)]);
    try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 20, retryDelay: 250 }); }
    catch (error) { console.error('Could not remove ' + profile + ': ' + error.message); }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
