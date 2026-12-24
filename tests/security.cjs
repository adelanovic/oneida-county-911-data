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
  for (const name of ['make_map_page.py', 'map_template.html', 'data_loader.js', 'network.js', 'vendor']) {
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
    assert.equal(hashes('script').length, 4);
    assert.deepEqual(policy['style-src-elem'], [...hashes('style'), 'https://fonts.googleapis.com']);
    assert.equal((page.match(/<script\b/g) || []).length, 5, 'Data must not add or hide script tags');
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
