/* Independent website/app smoke tests + measurements. Run only inside an isolated QA container.
   mode 'static': serves /dist itself. mode 'url': tests a running app (baseUrl on the internal run network), incl. HTTP checks. */
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('/qa/node_modules/playwright');
const spec0 = JSON.parse(fs.readFileSync('/routes.json', 'utf8'));
const urlMode = !Array.isArray(spec0) && spec0.mode === 'url';
const dist = urlMode ? null : fs.realpathSync('/dist');
const out = '/report';
const spec = spec0;
const routes = Array.isArray(spec) ? spec : (spec.routes || (urlMode ? [] : ['/']));
const htmlChecks = Array.isArray(spec) ? true : spec.html_checks !== false;
const crawl = Array.isArray(spec) ? true : spec.crawl !== false;
const viewports = (!Array.isArray(spec) && Array.isArray(spec.viewports) && spec.viewports.length) ? spec.viewports.map(v => ({name: String(v[2]), width: v[0], height: v[1]})) : [{name:'desktop',width:1440,height:900},{name:'mobile',width:390,height:844}];
const httpChecks = Array.isArray(spec) ? [] : (spec.http || []);
const visibleSpec = Array.isArray(spec) ? {} : (spec.visible || {}); // route -> [css selectors] whose real on-screen visibility is measured
const selectors = Array.isArray(spec) ? {} : (spec.selectors || {}); // session criteria: CSS selectors that must exist on a page
const report = { ok: false, mode: urlMode ? 'url' : 'static', routes: [], http: [], errors: [], warnings: [], screenshots: [], webgl: null, started: new Date().toISOString() };
// Best-effort telemetry only. It never replaces qa.json or changes the verdict.
const activities=[];
let live = {started:report.started, step:'Browser starten', shot:null};
function progress(step, change={}) {
  live={...live,...change,step,at:new Date().toISOString(),done:report.routes.length,errors:report.errors.length};
  activities.push({at:live.at, route:String(live.route||'').split(/[?#]/)[0].slice(0,200), size:live.size, step, errors:live.errors});
  if(activities.length>40) activities.shift();
  try {
    const file=path.join(out,'qa-live.json');
    fs.writeFileSync(file+'.tmp',JSON.stringify({...live,activities}));
    fs.renameSync(file+'.tmp',file);
  } catch { /* a locked stats file must not block verification */ }
}
const mime = { '.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'application/javascript','.mjs':'application/javascript','.json':'application/json','.svg':'image/svg+xml','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp','.avif':'image/avif','.gif':'image/gif','.ico':'image/x-icon','.woff2':'font/woff2','.woff':'font/woff','.ttf':'font/ttf','.otf':'font/otf','.mp4':'video/mp4','.webm':'video/webm','.glb':'model/gltf-binary','.gltf':'model/gltf+json','.bin':'application/octet-stream','.wasm':'application/wasm','.ktx2':'image/ktx2','.txt':'text/plain; charset=utf-8','.xml':'application/xml','.webmanifest':'application/manifest+json','.pdf':'application/pdf' };
function findFile(url) {
  if (urlMode) return true; // links are checked over HTTP in url mode
  const u = new URL(url, 'http://127.0.0.1');
  const rel = decodeURIComponent(u.pathname).replace(/^\/+/, '');
  const p = path.resolve(dist, rel);
  if (p !== dist && !p.startsWith(dist + path.sep)) return null;
  for (const f of [p, path.join(p,'index.html'),p+'.html']) {
    try { const r = fs.realpathSync(f); if (r.startsWith(dist+path.sep) && fs.statSync(r).isFile()) return r; } catch {}
  }
  return null;
}
const server = http.createServer((req,res)=>{
  try { const f=findFile(req.url); if (!f){res.writeHead(404);res.end('Not found');return;}res.writeHead(200,{'Content-Type':mime[path.extname(f).toLowerCase()]||'application/octet-stream','Content-Length':fs.statSync(f).size,'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'});fs.createReadStream(f).pipe(res); }
  catch {res.writeHead(400);res.end('Bad request');}
});
// Visibility: share of pixels in an element screenshot that differ clearly from its dominant (background) colour.
// Measured in a separate blank page (PNG decoded by the browser itself), so no image library is needed.
let measurePage = null;
async function pixelStats(browser, png){
  if(!measurePage){ const c = await browser.newContext(); measurePage = await c.newPage(); }
  return await measurePage.evaluate(async (src) => {
    const img = new Image(); img.src = src; await img.decode();
    const w = img.naturalWidth, h = img.naturalHeight; if (!w || !h) return {pct: 0, w, h, unique: 0};
    const c = document.createElement('canvas'); c.width = w; c.height = h; const g = c.getContext('2d'); g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, w, h).data; const step = Math.max(1, Math.floor(Math.sqrt(w * h / 60000)));
    const hist = new Map(); const px = [];
    for (let y = 0; y < h; y += step) for (let x = 0; x < w; x += step) { const i = (y * w + x) * 4; const r = d[i], gg = d[i + 1], b = d[i + 2]; px.push([r, gg, b]); const k = (r >> 4) << 8 | (gg >> 4) << 4 | (b >> 4); hist.set(k, (hist.get(k) || 0) + 1); }
    let mode = 0, best = -1; for (const [k, n] of hist) if (n > best) { best = n; mode = k; }
    const mr = ((mode >> 8) & 15) * 16 + 8, mg = ((mode >> 4) & 15) * 16 + 8, mb = (mode & 15) * 16 + 8;
    let diff = 0; for (const [r, gg, b] of px) if (Math.abs(r - mr) + Math.abs(gg - mg) + Math.abs(b - mb) > 48) diff++;
    return {pct: Math.round(1000 * diff / px.length) / 10, w, h, unique: hist.size};
  }, 'data:image/png;base64,' + png.toString('base64'));
}
async function measureVisible(page, browser, sel){
  // Pixels of the element as the visitor sees them. A screenshot of the page REGION (clip) is used, not an element screenshot:
  // Playwright waits for an element to stop moving, and a floating/animated 3D hero never does (timeout -> wrongly "not found").
  const t0 = Date.now(); let last = {found: false}; let seen = false;
  while (Date.now() - t0 < 9000) {           // 3D scenes may need a few seconds (GLB download, software WebGL)
    try {
      const loc = page.locator(sel).first();
      if (await loc.count() === 0) {
        if (!seen) last = {found: false, candidates: await page.evaluate(() => [...document.querySelectorAll('canvas')].slice(0, 4).map(c => ({id: c.id || '', cls: String(c.className || '').slice(0, 60), w: c.clientWidth, h: c.clientHeight})))};
      } else {
        await scrollPage(page,0);
        const viewportPct = await loc.evaluate(el => {
          if (!el.checkVisibility({opacityProperty:true,visibilityProperty:true})) return 0;
          const b=el.getBoundingClientRect();
          let left=Math.max(0,b.left), top=Math.max(0,b.top);
          let right=Math.min(innerWidth,b.right), bottom=Math.min(innerHeight,b.bottom);
          for(let n=el.parentElement;n;n=n.parentElement){
            const s=getComputedStyle(n), r=n.getBoundingClientRect();
            if(s.overflowX!=='visible'){left=Math.max(left,r.left);right=Math.min(right,r.right);}
            if(s.overflowY!=='visible'){top=Math.max(top,r.top);bottom=Math.min(bottom,r.bottom);}
          }
          return Math.round(10000*Math.max(0,right-left)*Math.max(0,bottom-top)/(innerWidth*innerHeight))/100;
        }, undefined, {timeout:2000});
        seen = true; await loc.scrollIntoViewIfNeeded({timeout: 2000}).catch(() => {});
        const box = await loc.boundingBox(); const vp = page.viewportSize() || {width: 1440, height: 900};
        if (!box || box.width < 2 || box.height < 2) last = {found: true, pct: 0, w: Math.round(box?.width || 0), h: Math.round(box?.height || 0), note: 'geen afmetingen'};
        else {
          const x = Math.max(0, box.x), y = Math.max(0, box.y); const clip = {x, y, width: Math.min(box.x + box.width, vp.width) - x, height: Math.min(box.y + box.height, vp.height) - y};
          if (clip.width < 2 || clip.height < 2) last = {found: true, pct: 0, w: Math.round(box.width), h: Math.round(box.height), note: 'niet in beeld'};
          else { const png = await page.screenshot({clip, timeout: 5000}); last = Object.assign({found: true, viewportPct}, await pixelStats(browser, png), {w: Math.round(box.width), h: Math.round(box.height)}); if (last.pct >= 1) break; }
        }
      }
    } catch (e) { last = {found: seen, pct: 0, error: String(e).split('\n')[0].slice(0, 200)}; }
    await page.waitForTimeout(1000);
  }
  return last;
}
// Back to the top without smooth scrolling. Measuring elements scrolls the page; a screenshot afterwards must still show the top
// (12 December: the desktop screenshot showed the middle of the page for 12 cycles and the model kept hunting a 'stale' image).
async function scrollPage(page, y){
  await page.evaluate(async (y) => { window.scrollTo({top: y, left: 0, behavior: 'instant'}); await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }, y);
  await page.waitForTimeout(350);
}
const MAX_SECTIONS = 4;   // extra screens below the first one, per page and viewport
async function sectionShots(page, size, base){
  const height = await page.evaluate(() => Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0));
  const last = height - size.height; const shots = [];
  if (last < size.height * 0.15) return {height, shots};
  const n = Math.min(MAX_SECTIONS, Math.ceil(last / (size.height * 0.85)));
  fs.mkdirSync(path.join(out, 'screenshots', 'scroll'), {recursive: true});
  for (let i = 1; i <= n; i++) {
    const y = Math.round(last * i / n); await scrollPage(page, y);
    const file = `${base}-${i + 1}.png`;
    await page.screenshot({path: path.join(out, 'screenshots', 'scroll', file), fullPage: false, timeout: 10000, animations: 'disabled'});
    progress('Pagina verder bekijken',{shot:'scroll/'+file});
    shots.push({file, y: await page.evaluate(() => Math.round(window.scrollY))});
  }
  await scrollPage(page, 0); return {height, shots};
}
// Measurable design defects. A vision model misses a 20 px shift or weak contrast; the browser can calculate it.
// level 'fout' = clearly wrong, fails the design criterion; 'let op' = hint for the model only. When in doubt: not reported.
const DESIGN_AUDIT = ({mobile}) => {
  const vw = document.documentElement.clientWidth, sy = window.scrollY; const out = []; const per = {};
  const name = (e) => { const t = (e.innerText || e.getAttribute('alt') || e.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 45);
    const one = (n) => n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') + (typeof n.className === 'string' && n.className.trim() ? '.' + n.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
    return (e.parentElement && e.parentElement !== document.body ? one(e.parentElement) + ' > ' : '') + one(e) + (t ? ` ("${t}")` : ''); };
  const add = (kind, level, e, text) => { per[kind] = (per[kind] || 0) + 1; if (per[kind] <= 4) out.push({kind, level, where: name(e), text, y: Math.round(e.getBoundingClientRect().top + sy)}); };
  const vis = (e) => { for (let n = e; n && n !== document.documentElement; n = n.parentElement) { const c = getComputedStyle(n); if (c.display === 'none' || c.visibility === 'hidden' || +c.opacity < .05) return false; } const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  const hid = (e) => !!e.closest('[aria-hidden="true"],noscript,template,script,style');
  const float = (e) => { for (let n = e; n && n !== document.body; n = n.parentElement) { const p = getComputedStyle(n).position; if (p === 'fixed' || p === 'sticky') return true; } return false; };
  const moving = (e) => { for (let n = e; n && n !== document.body; n = n.parentElement) if (n.getAnimations && n.getAnimations().some(a => a.playState === 'running' && a.effect && a.effect.getComputedTiming().iterations === Infinity)) return true; return false; };
  const rgb = (v) => { const m = /rgba?\(([^)]+)\)/.exec(v); if (!m) return null; const a = m[1].split(/[ ,/]+/).map(Number); return [a[0], a[1], a[2], a.length > 3 ? a[3] : 1]; };
  const over = (f, b) => [0, 1, 2].map(i => f[i] * f[3] + b[i] * (1 - f[3])).concat(1);
  const lum = (k) => { const f = k.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const all = [...document.querySelectorAll('body *')].slice(0, 4000);
  const pictures = all.filter(e => (/^(IMG|CANVAS|VIDEO|svg|PICTURE)$/.test(e.tagName) || getComputedStyle(e).backgroundImage.includes('url(')) && vis(e)).map(e => [e, e.getBoundingClientRect()]);
  // text leaves with the box of the text itself, not of the block
  const texts = [];
  for (const e of all) {
    if (hid(e)) continue; const nodes = [...e.childNodes].filter(n => n.nodeType === 3 && n.data.trim().length > 1); if (!nodes.length || !vis(e)) continue;
    const g = document.createRange(); const rects = nodes.flatMap(n => { g.selectNodeContents(n); return [...g.getClientRects()]; }).filter(r => r.width > 1 && r.height > 1); if (!rects.length) continue;
    const box = {left: Math.min(...rects.map(r => r.left)), top: Math.min(...rects.map(r => r.top)), right: Math.max(...rects.map(r => r.right)), bottom: Math.max(...rects.map(r => r.bottom))};
    const cs = getComputedStyle(e); if (cs.clipPath !== 'none' && e.getBoundingClientRect().width < 4) continue;
    texts.push({e, cs, box, rects, text: nodes.map(n => n.data.trim()).join(' ')});
  }
  for (const t of texts) {
    const {e, cs, box} = t; const size = parseFloat(cs.fontSize), cx = (box.left + box.right) / 2, cy = (box.top + box.bottom) / 2;
    if (box.right < 0 || box.left > vw || box.bottom + sy < 0) continue;   // parked off screen (skip link, carousel)
    if (/lorem ipsum|dolor sit amet|\{\{.*\}\}|\[object Object\]|\bundefined\b|\bNaN\b|\[(jouw|your|korte|naam)\b[^\]]*\]/i.test(t.text)) add('invultekst', 'fout', e, 'onafgewerkte tekst zichtbaar');
    if (size < 11 && t.text.length > 2) add('kleine tekst', size < 10 ? 'fout' : 'let op', e, `tekst is ${size.toFixed(1)} px; gebruik minstens 12 px`);
    // contrast, only when the background is certain
    let bg = [], sure = true, dim = 1;
    for (let n = e; n; n = n.parentElement) { const s = getComputedStyle(n); dim *= +s.opacity; if (s.backgroundImage !== 'none' || s.mixBlendMode !== 'normal') { sure = false; break; } const k = rgb(s.backgroundColor); if (k && k[3] > 0) { bg.push(k); if (k[3] === 1) break; } }
    if (sure && (cs.webkitTextFillColor && cs.webkitTextFillColor !== cs.color || cs.backgroundClip === 'text')) sure = false;
    if (sure && pictures.some(([p, r]) => !p.contains(e) && !e.contains(p) && r.left <= cx && r.right >= cx && r.top <= cy && r.bottom >= cy)) sure = false;
    const fg = rgb(cs.color);
    if (sure && fg && !e.closest('[disabled],[aria-disabled="true"]')) {
      let base = [255, 255, 255, 1]; for (const k of bg.reverse()) base = over(k, base);
      const f = over([fg[0], fg[1], fg[2], fg[3] * dim], base); const a = lum(f), b = lum(base); const ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
      const big = size >= 24 || (size >= 18.6 && +cs.fontWeight >= 700); const need = big ? 3 : 4.5;
      if (ratio < need) add('contrast', ratio < need * .78 ? 'fout' : 'let op', e, `contrast ${ratio.toFixed(1)}:1, nodig ${need}:1 (tekst ${cs.color})`);
    }
    if (float(e) || moving(e)) continue;
    // cut off by the screen or by a clipping box
    const w = box.right - box.left, h = box.bottom - box.top;
    if (box.left < -2 || box.right > vw + 2) { const lost = Math.round(Math.max(-box.left, box.right - vw)); if (lost < w * .9) { let scroller = false; for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) { const o = getComputedStyle(n).overflowX; if (o === 'auto' || o === 'scroll' || (o !== 'visible' && n.scrollWidth > n.clientWidth * 1.5 && n.children.length > 2)) scroller = true; } if (!scroller) add('afgekapt', 'fout', e, `tekst valt ${lost} px buiten het scherm`); } }
    else for (let n = e; n && n !== document.body; n = n.parentElement) {
      const s = getComputedStyle(n); if (s.overflowX === 'visible' && s.overflowY === 'visible') continue;
      if (s.overflowX === 'auto' || s.overflowX === 'scroll' || s.overflowY === 'auto' || s.overflowY === 'scroll' || s.textOverflow === 'ellipsis' || s.webkitLineClamp !== 'none') break;
      const r = n.getBoundingClientRect(); if (r.width < 4 || r.height < 4 || n.scrollWidth > n.clientWidth * 1.8) break;
      const lx = Math.max(r.left - box.left, box.right - r.right), ly = Math.max(r.top - box.top, box.bottom - r.bottom);
      if ((lx > 3 && lx < w * .95) || (ly > size * .45 && ly < h * .95)) { add('afgekapt', 'fout', e, `tekst wordt ${Math.round(Math.max(lx, ly))} px afgesneden door ${name(n).split(' ("')[0]}`); break; }
    }
  }
  // text or buttons on top of each other
  const controls = all.filter(e => /^(A|BUTTON|INPUT|SELECT|TEXTAREA)$/.test(e.tagName) && vis(e) && !hid(e) && !float(e) && !moving(e));
  const boxes = texts.filter(t => !float(t.e) && !moving(t.e) && t.box.right > 0 && t.box.left < vw).map(t => ({e: t.e, rs: t.rects})).concat(controls.filter(e => { const c = getComputedStyle(e); return rgb(c.backgroundColor)?.[3] > 0 || parseFloat(c.borderTopWidth) > 0 || c.backgroundImage !== 'none'; }).map(e => ({e, rs: [e.getBoundingClientRect()]}))).slice(0, 500);
  // only what is really visible counts: a slider track clips its items
  for (const b of boxes) for (let n = b.e.parentElement; n && n !== document.body; n = n.parentElement) {
    const c = getComputedStyle(n); if (c.overflowX === 'visible' && c.overflowY === 'visible') continue; const q = n.getBoundingClientRect();
    b.rs = [...b.rs].map(r => { const left = Math.max(r.left, q.left), right = Math.min(r.right, q.right), top = Math.max(r.top, q.top), bottom = Math.min(r.bottom, q.bottom); return {left, right, top, bottom, width: right - left, height: bottom - top}; }).filter(r => r.width > 4 && r.height > 4);
  }
  const hit = new Set();
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const a = boxes[i], b = boxes[j]; if (a.e === b.e || a.e.contains(b.e) || b.e.contains(a.e) || hit.has(a.e) || hit.has(b.e)) continue;
    let worst = 0; for (const r of a.rs) for (const q of b.rs) { const x = Math.min(r.right, q.right) - Math.max(r.left, q.left), y = Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top); if (x > 4 && y > 4) worst = Math.max(worst, x * y / Math.min(r.width * r.height, q.width * q.height)); }
    if (worst > .15) { const own = (e) => e.closest('a,button'); if (own(a.e) && own(a.e) === own(b.e)) continue; hit.add(a.e); hit.add(b.e); add('overlap', 'fout', a.e, `ligt over ${name(b.e)} (${Math.round(worst * 100)}%)`); }
  }
  // pictures
  for (const e of document.images) {
    if (!vis(e)) continue; const r = e.getBoundingClientRect();
    if (e.complete && !e.naturalWidth) { add('beeld', 'fout', e, 'afbeelding laadt niet'); continue; }
    const svg = /\.svg(\?|$)|image\/svg/i.test(e.currentSrc || e.src); const cs = getComputedStyle(e); if (svg || !e.naturalHeight) continue;
    const iw = r.width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight), ih = r.height - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
    const off = (iw / ih) / (e.naturalWidth / e.naturalHeight); if (cs.objectFit === 'fill' && (off > 1.07 || off < .93)) add('beeld', 'fout', e, `afbeelding is ${Math.round(Math.abs(off - 1) * 100)}% uitgerekt; gebruik object-fit: cover of height: auto`);
    if (iw > e.naturalWidth * 1.4 && iw > 120) add('beeld', 'let op', e, `bron is ${e.naturalWidth} px breed en wordt op ${Math.round(iw)} px getoond (onscherp)`);
  }
  // rows of equal siblings: one that is out of line, unequal or far too small gaps
  const major = (v, tol) => { let best = null, n = 0; for (const x of v) { const k = v.filter(y => Math.abs(y - x) <= tol).length; if (k > n) { n = k; best = x; } } return [best, n]; };
  for (const p of all) {
    if (p.children.length < 2 || hid(p) || /^(svg|TR|TBODY|TABLE|P)$/i.test(p.tagName)) continue;
    const kids = [...p.children].filter(k => vis(k) && !['absolute', 'fixed'].includes(getComputedStyle(k).position) && !moving(k)); if (kids.length < 2) continue;
    const sig = (k) => k.tagName + '.' + (typeof k.className === 'string' ? k.className.split(/\s+/)[0] : ''); const same = kids.filter(k => sig(k) === sig(kids[0]));
    if (same.length === kids.length) {
      const r = kids.map(k => k.getBoundingClientRect()); const row = r.every(x => Math.min(x.bottom, r[0].bottom) - Math.max(x.top, r[0].top) > Math.min(x.height, r[0].height) * .5);
      if (row && kids.length >= 3) {
        const al = getComputedStyle(p).alignItems; const [top, n] = major(r.map(x => x.top), 1.5); const [mid, m] = major(r.map(x => x.top + x.height / 2), 1.5); const [bot, b] = major(r.map(x => x.bottom), 1.5);
        if (n < kids.length && m < kids.length && b < kids.length && n === kids.length - 1) { const i = r.findIndex(x => Math.abs(x.top - top) > 1.5); const d = Math.round(r[i].top - top); if (Math.abs(d) >= 3 && Math.abs(d) < 80) add('uitlijning', 'fout', kids[i], `staat ${Math.abs(d)} px ${d > 0 ? 'lager' : 'hoger'} dan de andere ${kids.length - 1} in dezelfde rij`); }
        const o = r.map((x, i) => [x, i]).sort((x, y) => x[0].left - y[0].left); const gaps = o.slice(1).map((x, i) => x[0].left - o[i][0].right); const lo = Math.min(...gaps), hi = Math.max(...gaps);
        if (hi - lo > 6 && lo > -1 && hi < 160) add('tussenruimte', 'fout', p, `ongelijke ruimte tussen de items: ${gaps.map(g => Math.round(g)).join(' / ')} px`);
      }
      if (row) { const card = (k) => { const c = getComputedStyle(k); return (rgb(c.backgroundColor)?.[3] > 0 || parseFloat(c.borderTopWidth) > 0) && k.getBoundingClientRect().height > 80; };
        const o = kids.filter(card).map(k => k.getBoundingClientRect()).sort((x, y) => x.left - y.left); if (o.length === kids.length) { const g = Math.min(...o.slice(1).map((x, i) => x.left - o[i].right)); if (g > 1.5 && g < 8 && parseFloat(getComputedStyle(kids[0]).borderTopLeftRadius) > 0) add('tussenruimte', 'fout', p, `kaarten staan maar ${Math.round(g)} px uit elkaar`); } }
    }
    // a column of left aligned blocks with one that starts elsewhere
    const col = kids.filter(k => /^(H[1-6]|P|UL|OL|DIV|FORM)$/.test(k.tagName) && (k.innerText || '').trim() && !['center', 'right', 'end'].includes(getComputedStyle(k).textAlign));
    if (col.length >= 3 && col.length >= kids.length - 1) { const r = col.map(k => k.getBoundingClientRect()); const down = r.every((x, i) => !i || x.top >= r[i - 1].bottom - 4); const [left, n] = major(r.map(x => x.left), 1.5);
      if (down && n === col.length - 1 && n >= 2) { const i = r.findIndex(x => Math.abs(x.left - left) > 1.5); const d = Math.round(r[i].left - left); if (Math.abs(d) >= 3 && Math.abs(d) <= 60 && /^(H[1-6]|P)$/.test(col[i].tagName)) add('uitlijning', 'fout', col[i], `begint ${Math.abs(d)} px ${d < 0 ? 'links' : 'rechts'} van de rest van het blok`); } }
  }
  // a web component draws inside its own shadow root, where querySelectorAll does not look
  const inShadow = (e) => [e, ...e.querySelectorAll('*')].some(n => n.shadowRoot && [...n.shadowRoot.querySelectorAll('canvas,img,svg,video,picture')].some(c => vis(c)));
  // large empty parts
  for (const e of document.querySelectorAll('main > *, body > section, main section')) {
    const r = e.getBoundingClientRect(); if (r.height < innerHeight * .45 || !vis(e)) continue;
    const full = texts.some(t => e.contains(t.e)) || pictures.some(([p]) => e === p || e.contains(p)) || inShadow(e); if (!full) add('leeg vlak', 'fout', e, `blok van ${Math.round(r.height)} px hoog zonder zichtbare inhoud`);
  }
  if (mobile) for (const e of controls) { const r = e.getBoundingClientRect(); if (r.height < 24 && r.width < 200 && !e.closest('p') && getComputedStyle(e).display !== 'inline') add('tikdoel', 'let op', e, `is ${Math.round(r.height)} px hoog; maak minstens 24 px, liefst 44 px`); }
  if (!mobile) for (const t of texts) if (t.e.tagName === 'P' && t.text.length > 160) { const n = t.text.length / new Set(t.rects.map(r => Math.round(r.top))).size; if (n > 115) add('regellengte', 'let op', t.e, `ongeveer ${Math.round(n)} tekens per regel; 60 tot 80 leest prettiger`); }
  return out.slice(0, 30);
};
// Hover and keyboard focus cannot be judged from a still image: compare computed styles before and during the interaction.
const STYLE_SNAP = (el) => {
  const keys = ['color','backgroundColor','backgroundImage','borderTopColor','borderBottomColor','boxShadow','transform','textDecorationLine','textDecorationColor','outlineStyle','outlineWidth','outlineColor','opacity','filter','scale','translate'];
  const card = el.closest('article,li,figure,[class*=card]'); const list = [el, ...(card && card !== el ? [card] : []), ...[...el.querySelectorAll('img,svg,span,h2,h3')].slice(0, 4)];
  const one = (n, pseudo) => { const c = getComputedStyle(n, pseudo); return keys.map(k => c[k]).join('|') + (pseudo ? '|' + c.width + c.content : ''); };
  return list.map(n => one(n) + one(n, '::before') + one(n, '::after')).join('#');
};
const LABEL = (el) => (el.innerText || el.getAttribute('aria-label') || el.tagName).trim().replace(/\s+/g, ' ').slice(0, 40);
async function measureInteraction(page){
  const res = {hover: {checked: 0, changed: 0, without: []}, focus: {checked: 0, changed: 0, without: []}};
  const found = []; const seen = new Set();
  for (const el of await page.locator('a[href]:visible,button:visible').elementHandles()) {
    const key = await el.evaluate(e => e.tagName + '.' + String(e.className && e.className.baseVal === undefined ? e.className : '') + '<' + String(e.parentElement ? e.parentElement.className : ''));
    if (seen.has(key)) continue; seen.add(key); found.push(el); if (found.length >= 8) break;   // one of each style
  }
  for (const el of found) {
    try {
      await page.mouse.move(0, 0); await el.scrollIntoViewIfNeeded({timeout: 1500}); await page.waitForTimeout(350);
      const before = await el.evaluate(STYLE_SNAP); await page.waitForTimeout(200);
      if (before !== await el.evaluate(STYLE_SNAP)) continue;   // moves by itself: a difference would prove nothing
      await el.hover({timeout: 1500, force: true}); await page.waitForTimeout(450);
      const after = await el.evaluate(STYLE_SNAP); res.hover.checked++;
      if (before !== after) res.hover.changed++; else res.hover.without.push(await el.evaluate(LABEL));
    } catch {}
  }
  await page.mouse.move(0, 0); await scrollPage(page, 0); await page.evaluate(() => { if (document.activeElement) document.activeElement.blur(); });
  for (let i = 0; i < 8; i++) {
    try {
      await page.keyboard.press('Tab'); await page.waitForTimeout(250);
      const h = (await page.evaluateHandle(() => document.activeElement)).asElement(); if (!h) break;
      if (await h.evaluate(e => e === document.body)) break;
      const on = await h.evaluate(STYLE_SNAP); await h.evaluate(e => e.blur()); await page.waitForTimeout(250);
      const off = await h.evaluate(STYLE_SNAP); await page.waitForTimeout(200);
      if (off !== await h.evaluate(STYLE_SNAP)) { await h.evaluate(e => e.focus()); continue; }
      await h.evaluate(e => e.focus()); res.focus.checked++;
      if (on !== off) res.focus.changed++; else res.focus.without.push(await h.evaluate(LABEL));
    } catch { break; }
  }
  return res;
}
function err(msg){ if(report.errors.length<150)report.errors.push(msg); }
function warn(msg){if(report.warnings.length<150)report.warnings.push(msg);}
async function main(){
  const t0=Date.now();
  fs.mkdirSync(path.join(out,'screenshots'),{recursive:true});
  let origin;
  if (urlMode) {
    origin = String(spec.baseUrl).replace(/\/+$/, '');
    const ready = spec.ready || {path:'/', timeout:120}; const t1 = Date.now(); let last = '';
    while (Date.now() - t1 < (ready.timeout || 120) * 1000) {
      try { const r = await fetch(origin + (ready.path || '/'), {redirect:'manual', signal: AbortSignal.timeout(5000)}); if (r.status < 500) { report.server_ready = true; report.ready_ms = Date.now() - t1; break; } last = 'HTTP ' + r.status; }
      catch (e) { last = String(e && e.cause ? e.cause.code || e.cause.message : e).slice(0, 200); }
      await new Promise(r => setTimeout(r, 1000));
    }
    if (!report.server_ready) { report.server_ready = false; err(`server: niet bereikbaar op ${origin}${ready.path || '/'} (${last})`); return; }
    for (const h of httpChecks) {
      const method = String(h.method || 'GET').toUpperCase(); const entry = {method, path: h.path, status: null, ms: null};
      const t2 = Date.now();
      try {
        const init = {method, redirect:'manual', signal: AbortSignal.timeout(15000), headers: Object.assign({}, h.headers || {})};
        if (h.body !== undefined && method !== 'GET' && method !== 'HEAD') { init.body = typeof h.body === 'string' ? h.body : JSON.stringify(h.body); if (typeof h.body !== 'string') init.headers['content-type'] = 'application/json'; }
        const r = await fetch(origin + h.path, init); entry.status = r.status; entry.ms = Date.now() - t2;
        const text = method === 'HEAD' ? '' : await r.text(); entry.body = text.slice(0, 4000); entry.content_type = r.headers.get('content-type');
      } catch (e) { entry.error = String(e && e.cause ? e.cause.code || e.cause.message : e).slice(0, 300); }
      report.http.push(entry);
    }
  } else {
    await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve)});
    origin=`http://127.0.0.1:${server.address().port}`;
  }
  if (!routes.length) { report.ok = report.errors.length === 0; return; }
  // No GPU in the container: allow Chromium's software WebGL path so 3D code is exercised instead of silently unavailable.
  const browser=await chromium.launch({headless:true,args:['--disable-dev-shm-usage','--enable-unsafe-swiftshader','--ignore-gpu-blocklist']});
  try {
    const queue=[...routes]; const visited=new Set(); const queued=new Set(queue);
    const total=()=>Math.min(25,queued.size)*viewports.length;
    // Test requested routes and discover local project/detail links, bounded at 25 pages.
    for (let idx=0;idx<queue.length && idx<25;idx++){
      const route=queue[idx]; if(visited.has(route))continue; visited.add(route);
      for(const size of viewports){
        progress('Pagina laden',{route,size:size.name,width:size.width,height:size.height,total:total(),crawl});
        const mobile=size.width<700;const ctx=await browser.newContext({viewport:{width:size.width,height:size.height},deviceScaleFactor:1,isMobile:mobile,hasTouch:mobile,serviceWorkers:'block'});
        const page=await ctx.newPage(); const label=`${route} [${size.name}]`;const entry={route,viewport:size.name,status:null,consoleErrors:0};
        page.on('pageerror',e=>err(`${label}: JS error: ${String(e).slice(0,350)}`));
        page.on('console',m=>{if(m.type()==='error'){entry.consoleErrors++;if(entry.consoleErrors<=3)warn(`${label}: console.error: ${m.text().slice(0,250)}`);}});
        page.on('response',r=>{if(r.url().startsWith(origin+'/')&&r.status()>=400)err(`${label}: HTTP ${r.status()} ${r.url().slice(origin.length)}`);});
        await ctx.route('**/*',r=>{const url=r.request().url();if(url.startsWith(origin+'/')||url.startsWith('data:')||url.startsWith('blob:'))return r.continue();warn(`${label}: external request blocked (${url.slice(0,150)})`);return r.abort();});
        try{
          const response=await page.goto(origin+route,{waitUntil:'load',timeout:20000});entry.status=response?.status()??null;
          if(entry.status!==200){err(`${label}: page HTTP ${entry.status}`);continue;}
          progress('Pagina controleren');
          await page.waitForTimeout(700); // let client scripts (e.g. WebGL scenes) initialise before measuring
          const first=size.name===viewports[0].name;
          const domViewport=viewports.find(v=>v.name==='desktop') || viewports[0];
          const wanted=size===domViewport?(selectors[route]||[]):[];
          for(const sel of wanted){try{await page.waitForSelector(sel,{state:'attached',timeout:10000});}catch{}}
          if(wanted.length)entry.selectors=await page.evaluate(list=>Object.fromEntries(list.map(s=>{try{return [s,document.querySelectorAll(s).length]}catch{return [s,-1]}})),wanted);
          const vis=first?(visibleSpec[route]||[]):[];
          if(vis.length){entry.visible={};for(const sel of vis)entry.visible[sel]=await measureVisible(page,browser,sel);await scrollPage(page,0);}
          const data=await page.evaluate(()=>{
            const nav=performance.getEntriesByType('navigation')[0];const res=performance.getEntriesByType('resource');
            const size=e=>e.encodedBodySize||e.transferSize||0;
            const largest=res.map(e=>({url:new URL(e.name).pathname.slice(0,120),bytes:size(e)})).sort((a,b)=>b.bytes-a.bytes).slice(0,3);
            let webgl=null,version=null,renderer=null;
            try{const c=document.createElement('canvas');let gl=c.getContext('webgl2');version=gl?'webgl2':null;if(!gl){gl=c.getContext('webgl');version=gl?'webgl':null;}
              if(gl){const ext=gl.getExtension('WEBGL_debug_renderer_info');renderer=String(ext?gl.getParameter(ext.UNMASKED_RENDERER_WEBGL):gl.getParameter(gl.RENDERER)).slice(0,120);gl.getExtension('WEBGL_lose_context')?.loseContext();}
              webgl=!!version;}catch{webgl=false;}
            return {title:document.title.trim(),h1:(function count(root){let n=root.querySelectorAll('h1').length;for(const e of root.querySelectorAll('*'))if(e.shadowRoot)n+=count(e.shadowRoot);return n;})(document), /* a web component's own heading counts: browsers and screen readers see it too */description:document.querySelector('meta[name=description]')?.content?.trim()||'',viewport:!!document.querySelector('meta[name=viewport]'),lang:document.documentElement.lang,overflow:Math.max(document.documentElement.scrollWidth,document.body?.scrollWidth||0)-document.documentElement.clientWidth, /* clientWidth, not innerWidth: mobile emulation zooms out and grows innerWidth to the content, hiding overflow */missingAlt:document.querySelectorAll('img:not([alt])').length,links:[...document.querySelectorAll('a[href]')].map(a=>a.getAttribute('href')).filter(Boolean).slice(0,300),textLength:(document.body?.innerText||'').trim().length,
              canvas:document.querySelectorAll('canvas').length,defaultCanvas:[...document.querySelectorAll('canvas')].filter(c=>c.width===300&&c.height===150).length,icons:[...document.querySelectorAll('link[rel~="icon"],link[rel="apple-touch-icon"],link[rel="manifest"]')].map(l=>l.getAttribute('href')).filter(Boolean).slice(0,10),webgl,version,renderer,webglState:document.documentElement.dataset.webgl||null,portalState:document.querySelector('[data-portal-state]')?.getAttribute('data-portal-state')||null,requests:res.length+1,bytes:res.reduce((s,e)=>s+size(e),0)+(nav?size(nav):0),loadMs:nav?Math.round(nav.loadEventEnd-nav.startTime):null,domMs:nav?Math.round(nav.domContentLoadedEventEnd-nav.startTime):null,largest};
          });
          Object.assign(entry,{title:data.title,h1:data.h1,overflow:data.overflow,missingAlt:data.missingAlt,textLength:data.textLength,canvas:data.canvas,webgl:data.webgl,webglState:data.webglState,portalState:data.portalState,requests:data.requests,bytes:data.bytes,loadMs:data.loadMs,domMs:data.domMs,largest:data.largest});
          if(!report.webgl)report.webgl={available:data.webgl,version:data.version,renderer:data.renderer};
          if(data.defaultCanvas)err(`${label}: ${data.defaultCanvas} canvas met de standaardmaat 300×150 — er is geen renderer aan gekoppeld (3D/tekencode draait niet in de browser?)`);
          if(first){for(const href of data.icons){let u;try{u=new URL(href,origin+route)}catch{continue;}if(u.origin!==origin)continue;
            if(urlMode){try{const r=await fetch(origin+u.pathname,{signal:AbortSignal.timeout(8000)});if(r.status>=400)err(`${route}: icoon/manifest ${u.pathname} geeft HTTP ${r.status}`);}catch{err(`${route}: icoon/manifest ${u.pathname} onbereikbaar`);}}
            else if(!findFile(u.pathname))err(`${route}: icoon/manifest ${u.pathname} bestaat niet (404)`);}}
          if(htmlChecks){if(!data.title)err(`${label}: title ontbreekt`);if(data.h1!==1)err(`${label}: verwacht 1 H1, gevonden ${data.h1}`);if(!data.description)err(`${label}: meta description ontbreekt`);if(!data.viewport)err(`${label}: viewport meta ontbreekt`);if(!data.lang)err(`${label}: html lang ontbreekt`);if(data.overflow>3)err(`${label}: horizontale overflow ${data.overflow}px`);if(data.missingAlt)err(`${label}: ${data.missingAlt} img zonder alt-attribuut`);if(data.textLength<30)err(`${label}: vrijwel lege pagina`);}
          if(data.bytes>8*1024*1024)warn(`${label}: ${(data.bytes/1048576).toFixed(1)} MiB geladen bij paginaload (grootste: ${data.largest.map(x=>x.url+' '+(x.bytes/1048576).toFixed(1)+' MiB').join(', ')})`);
          if(first&&crawl){
            for(const href of data.links){
              if(href.startsWith('#'))continue;
              let u;try{u=new URL(href,origin+route)}catch{continue;}
              if(u.origin!==origin)continue;
              if(urlMode){if(!queued.has(u.pathname)&&queue.length<25&&!path.extname(u.pathname)){try{const r=await fetch(origin+u.pathname,{redirect:'manual',signal:AbortSignal.timeout(8000)});if(r.status>=400){err(`${route}: kapotte interne link ${u.pathname} (HTTP ${r.status})`);continue;}}catch(e){err(`${route}: interne link ${u.pathname} onbereikbaar`);continue;}}}
              else if(!findFile(u.pathname)){err(`${route}: kapotte interne link ${u.pathname}`);continue;}
              if(queue.length<25 && !queued.has(u.pathname) && (/\.html$|\/$/.test(u.pathname)||!path.extname(u.pathname))){queued.add(u.pathname);queue.push(u.pathname);}
            }
          }
          progress('Screenshot maken',{total:total()});
          const screenshot=`${String(idx+1).padStart(2,'0')}-${route.replace(/[^a-zA-Z0-9_-]+/g,'-').slice(0,55)||'home'}-${size.name}.png`;
          await scrollPage(page,0);entry.scrollY=await page.evaluate(()=>Math.round(window.scrollY));
          await page.screenshot({path:path.join(out,'screenshots',screenshot),fullPage:false,timeout:10000,animations:'disabled'});report.screenshots.push(screenshot);entry.screenshot=screenshot;
          progress('Ontwerp controleren',{shot:screenshot});
          // Measured on every tested page: a page after the sixth could otherwise never meet its own design criterion.
          try{entry.design=await page.evaluate(DESIGN_AUDIT,{mobile});}catch(e){warn(`${label}: ontwerpmeting mislukt (${String(e).split('\n')[0].slice(0,160)})`);}
          if(idx<6 && !spec.probe){
            try{const s=await sectionShots(page,size,screenshot.slice(0,-4));entry.pageHeight=s.height;entry.sections=s.shots;}catch(e){warn(`${label}: schermen verderop niet vastgelegd (${String(e).split('\n')[0].slice(0,160)})`);}
            if(first){progress('Interactie controleren');try{entry.interaction=await measureInteraction(page);}catch{}}
          }
        }catch(e){if(String(e).includes('ERR_BLOCKED_BY_ADMINISTRATOR'))report.infrastructure_error='Browserbeleid blokkeert lokale navigatie';err(`${label}: ${String(e).slice(0,450)}`)}finally{report.routes.push(entry);
          progress('Scherm gecontroleerd',{total:total()});
          if(report.routes.length===1 || size===viewports[viewports.length-1]){
            const file=path.join(out,'qa-partial.json');
            fs.writeFileSync(file+'.tmp',JSON.stringify({...report,partial:true,ok:false}));
            fs.renameSync(file+'.tmp',file);
          }
          await ctx.close();}
      }
    }
    report.ok=report.errors.length===0 && report.routes.length>=routes.length*viewports.length;
  } finally {progress('Browser afsluiten',{total:Math.max(live.total||0,report.routes.length)});await browser.close();report.durationMs=Date.now()-t0;}
}
main().catch(e=>{err('QA runner: '+String(e).slice(0,1000));report.ok=false;}).finally(()=>{try{server.close();}catch{}fs.writeFileSync(path.join(out,'qa.json'),JSON.stringify(report,null,2));try{fs.unlinkSync(path.join(out,'qa-partial.json'));}catch{}console.log(JSON.stringify({ok:report.ok,mode:report.mode,server_ready:report.server_ready,checks:report.routes.length,http:report.http.map(h=>({method:h.method,path:h.path,status:h.status,error:h.error})),webgl:report.webgl,errors:report.errors,warnings:report.warnings},null,2));process.exitCode=report.ok?0:1;});
