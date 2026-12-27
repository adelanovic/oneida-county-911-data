// Builds both pages from a tiny made-up dataset, so it needs no private archive or browser.
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { spawnSync } = require('node:child_process');

const root = path.resolve(__dirname, '..');
const work = fs.mkdtempSync(path.join(os.tmpdir(), 'oneida-security-'));
const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const hostile = '</script><!--<script>window.injected=1</script>';
const widths = {t:2,a:1,c:1,d:2,h:1,l:2,u:1,m:1,i:4,k:2,s:2,z:4,q:1,p:1,f:2,v:2,r:2};

function build(sourceUrl) {
  const data = {
    total: 1, years: [2026], dates: ['2026-01-01'], agencies: [hostile],
    records: Object.fromEntries(Object.entries(widths).map(([key, width]) => [key, Buffer.alloc(width).toString('base64')])),
    weatherEvents: [{ source_url: sourceUrl }]
  };
  fs.writeFileSync(path.join(work, 'geo/map_data.json'), JSON.stringify(data));
  return spawnSync(python, ['-I', '-B', path.join(work, 'geo/make_map_page.py'), path.join(work, 'geo/vendor/leaflet-1.9.4.css')], { encoding: 'utf8' });
}

try {
  fs.mkdirSync(path.join(work, 'geo'));
  for (const name of ['make_map_page.py', 'map_template.html', 'data_loader.js', 'network.js', 'visits.js', 'vendor']) {
    fs.cpSync(path.join(root, 'geo', name), path.join(work, 'geo', name), { recursive: true });
  }
  const result = build('https://www.weather.gov/bgm/');
  assert.equal(result.status, 0, result.stderr);

  for (const [file, connect] of [['docs/index.html', "'self'"], ['output/map/oneida_911_map.html', "'none'"]]) {
    // Browsers normalize line endings before hashing.
    const page = fs.readFileSync(path.join(work, file), 'utf8').replace(/\r\n?/g, '\n');
    const metas = [...page.matchAll(/<meta http-equiv="Content-Security-Policy" content="([^"]*)">/g)];
    assert.equal(metas.length, 1, file);
    assert(metas[0].index < page.search(/<(script|style|link)\b/), 'The policy must come before anything it governs');
    const policy = Object.fromEntries(metas[0][1].split('; ').map(rule => [rule.split(' ')[0], rule.split(' ').slice(1)]));
    assert.deepEqual(policy['default-src'], ["'none'"]);
    assert.deepEqual(policy['connect-src'], [connect]);
    assert.deepEqual(policy['base-uri'], ["'none'"]);
    assert.deepEqual(policy['form-action'], ["'none'"]);
    const hashes = tag => [...page.matchAll(new RegExp(`<${tag}>([\\s\\S]*?)</${tag}>`, 'g'))]
      .map(([, text]) => `'sha256-${crypto.createHash('sha256').update(text).digest('base64')}'`);
    assert.deepEqual(policy['script-src'], hashes('script'), 'Only hashed scripts may run');
    const hosted = connect === "'self'";
    assert.deepEqual(policy['img-src'], hosted ? ['data:', 'https://oneida911.goatcounter.com/count'] : ['data:']);
    assert.equal(page.includes('goatcounter.com/count'), hosted, 'Only the hosted page counts visits');
    assert.equal(hashes('script').length, hosted ? 5 : 4);
    assert.deepEqual(policy['style-src-elem'], [...hashes('style'), 'https://fonts.googleapis.com']);
    assert.equal((page.match(/<script\b/g) || []).length, hosted ? 6 : 5, 'Data must not add or hide script tags');
    assert(!page.includes('<!--<script'));
    const markup = page.replace(/<script\b[^>]*>[\s\S]*?<\/script>/g, '');
    assert(!/<[a-z][^>]*\son[a-z]+\s*=/i.test(markup), 'Inline event handlers would be blocked');
    const embedded = page.split('<script id="data" type="application/json">')[1].split('</script>')[0];
    if (connect === "'none'") assert.equal(JSON.parse(embedded).agencies[0], hostile, 'Escaping must not change the data');
    for (const [, url] of markup.matchAll(/\shref="([a-z][a-z0-9+.-]*:[^"]*)"/gi)) {
      assert(url.startsWith('https://') || url.startsWith('data:image/svg+xml,'), 'Unexpected link: ' + url);
    }
  }
  console.log('PASS: both pages allow exactly their own hashed code; hostile text stays inert and unchanged');

  for (const url of ['javascript:alert(1)', 'http://www.weather.gov/', 'data:text/html,x', '//www.weather.gov/', 'https://user@example.com/', 'https:///x']) {
    const refused = build(url);
    assert.notEqual(refused.status, 0, url);
    assert(refused.stderr.includes('Unsafe source link'), refused.stderr);
  }
  const template = fs.readFileSync(path.join(root, 'geo/map_template.html'), 'utf8').replace(/\r\n/g, '\n');
  const helpers = template.match(/const esc = .*\n/)[0] + template.match(/const sourceLink = [\s\S]*?\n  };/)[0];
  const link = vm.runInNewContext(helpers + '\nsourceLink', { URL });
  assert.equal(link('https://www.weather.gov/bgm/a?x=1&y=2', 'A & B'),
    '<a href="https://www.weather.gov/bgm/a?x=1&amp;y=2" target="_blank" rel="noopener noreferrer">A &amp; B</a>');
  for (const url of ['javascript:alert(1)', ' JaVaScRiPt:alert(1)', 'http://example.com/', 'data:text/html,x', 'https://user:pass@example.com/', '/relative', '', undefined]) {
    assert.equal(link(url, '<b>'), '&lt;b&gt;', String(url));
  }
  console.log('PASS: source links must be plain HTTPS when built and when displayed');
  const visits = fs.readFileSync(path.join(root, 'geo/visits.js'), 'utf8');
  const visit = ({ host = 'adelanovic.github.io', referrer = '', state = 'visible', framed = false, webdriver = false }) => {
    const sent = [], listeners = new Set();
    const document = { referrer, visibilityState: state, addEventListener: (_, f) => listeners.add(f), removeEventListener: (_, f) => listeners.delete(f) };
    const window = {}; window.top = framed ? {} : window;
    const location = { hostname: host, origin: 'https://' + host, href: `https://${host}/oneida-county-911-data/?place=ROME`, search: '?place=ROME' };
    vm.runInNewContext(visits, { document, window, location, navigator: { webdriver }, screen: { width: 1280 }, URL, URLSearchParams,
      Image: class { set src(url) { sent.push(new URL(url)); } } });
    return { sent, show() { document.visibilityState = 'visible'; [...listeners].forEach(f => f()); } };
  };
  const [hit] = visit({ referrer: 'https://www.example.com/private?q=1' }).sent;
  assert.equal(hit.origin + hit.pathname, 'https://oneida911.goatcounter.com/count');
  assert.deepEqual([...hit.searchParams.keys()], ['p', 't', 'r', 's', 'b', 'rnd']);
  assert.equal(hit.searchParams.get('p'), '/oneida-county-911-data/');
  assert.equal(hit.searchParams.get('r'), 'https://www.example.com');
  assert(!hit.href.includes('ROME') && !hit.href.includes('private'), 'Filters and full referring addresses stay private');
  assert.equal(visit({ referrer: 'https://adelanovic.github.io/oneida-county-911-data/?place=ROME' }).sent[0].searchParams.get('r'), '');
  for (const skipped of [{ host: 'localhost' }, { host: '' }, { framed: true }, { webdriver: true }]) assert.equal(visit(skipped).sent.length, 0);
  const later = visit({ state: 'hidden' });
  assert.equal(later.sent.length, 0);
  later.show(); later.show();
  assert.equal(later.sent.length, 1, 'A background tab counts once, when first seen');
  console.log('PASS: the hosted page counts one visit without sharing filters; other copies count none');
  const cell = vm.runInNewContext(template.match(/const csvCell = [\s\S]*?\n  };/)[0] + '\ncsvCell');
  for (const entry of ['=1+1', '+SUM(A1)', '-2+1', ' @SUM(A1)', '\t=1']) {
    assert.equal(cell(entry), "'" + entry);
  }
  for (const coord of [-75.25, '-75.25', 43.1]) assert.equal(cell(coord), String(coord));
  assert.equal(cell('a\rb,"c"'), '"a\rb,""c"""');
  assert.equal(cell(null), '');
  console.log('PASS: CSV exports guard formula text and preserve coordinates');
} finally {
  fs.rmSync(work, { recursive: true, force: true });
}
