/* The language of the screen (19-12 owner: "een schakelaar voor het Menu en alles wat ik zie naar Engels").
   The source stays Dutch. In English mode this file translates what is put on the screen, with one catalogue (taal-en.json, made
   from nightshift_lang_en.json and nightshift_lang_screen_en.json). That also covers messages of the service and the log.
   Only text that is drawn changes: values, choices, requests and files never do. Not translated: input, code, files (<pre>, <code>) and
   everything marked translate="no", such as the owner's own words. */
export type Lang = 'nl' | 'en';
const KEY = 'nightshift.scherm';
let current: Lang = 'nl';
try { current = localStorage.getItem(KEY) === 'en' ? 'en' : 'nl'; } catch { /* no storage: Dutch */ }
export const screenLang = (): Lang => current;

type Form = { re: RegExp; to: string[]; key: string; numbers: boolean };
type Part = { src: string; re?: RegExp; to: string[]; key: string };
export type Book = { whole: Map<string, string>; forms: Form[]; parts: Part[] };
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const words = (s: string) => s.match(/[A-Za-zÀ-ÿ]{2,}/g) ?? [];
const NUMBERISH = /^[\d.,:%\s\-–—+×/()kMGTi]*B?$/;

export function book(table: Record<string, string>): Book {
  const whole = new Map<string, string>(); const forms: Form[] = []; const parts_: Part[] = [];
  for (const [k0, v0] of Object.entries(table)) {
    const k = k0.trim(), v = v0.trim(); part(parts_, k, v);
    if (!k.includes('{}')) { whole.set(k, v); continue; }
    const parts = k.split('{}'); const n = words(parts.join(' ')).length;
    if (!n || parts.length !== v.split('{}').length) continue;
    const key = parts.reduce((a, b) => (b.trim().length > a.length ? b.trim() : a), '');
    forms.push({ re: new RegExp('^' + parts.map(esc).join('([\\s\\S]*?)') + '$'), to: v.split('{}'), key, numbers: n < 2 && !/[:"“]/.test(k) });
  }
  forms.sort((a, b) => b.to.join('').length - a.to.join('').length);
  parts_.sort((a, b) => b.src.length - a.src.length);
  return { whole, forms, parts: parts_ };
}
/** A sentence that may also stand inside a longer log line: at least three words, with a solid piece to look for. */
function part(list: Part[], k: string, v: string) {
  if (k.includes('\n') || words(k.replace(/\{\}/g, ' ')).length < 3) return;
  const a = k.split('{}'), b = v.split('{}'); if (a.length !== b.length) return;
  const key = a.reduce((x, y) => (y.trim().length > x.length ? y.trim() : x), ''); if (key.length < 9 || words(key).length < 2) return;
  const word = (c: string) => /[\wÀ-ÿ]/.test(c);
  list.push({ key, to: b, src: (word(k[0]) ? '(?<![\\wÀ-ÿ])' : '') + a.map(esc).join('([^\\n]{0,400}?)') + (a[a.length - 1].trim() ? (word(k[k.length - 1]) ? '(?![\\wÀ-ÿ])' : '') : '(?=$|\\n)') });
}

// small patterns around which NightShift builds longer lines
const SMALL: [RegExp, string][] = [
  [/^Cyclus (\d+)$/, 'Cycle $1'], [/^cyclus (\d+)$/, 'cycle $1'], [/^stap (\d+)$/, 'step $1'], [/^Sessie (\S{1,12})$/, 'Session $1'], [/^sessie (\S{1,12})$/, 'session $1'], [/^([\d.,]+) regels?$/, '$1 lines'], [/^([\d.,]+) tekens$/, '$1 characters'],
  [/^([\d.,]+) bestand(?:en)?$/, '$1 file(s)'], [/^([\d.,]+) cycli$/, '$1 cycles'], [/^([\d.,]+) sessies$/, '$1 sessions'], [/^([\d.,]+) uur$/, '$1 hours'], [/^([\d.,]+) fout(?:en)?$/, '$1 error(s)'], [/^([\d.,]+) van ([\d.,]+)$/, '$1 of $2'], [/^nog ([\d.,]+)$/, '$1 left'], [/^Bekijk (S\d.*)$/, 'View $1'],
];

export function makeTranslator(b: Book) {
  const cache = new Map<string, string>();
  const one = (s: string, depth: number): string | null => {
    const hit = b.whole.get(s); if (hit !== undefined) return hit;
    for (const [re, to] of SMALL) if (re.test(s)) return s.replace(re, to);
    for (const f of b.forms) {
      if (!s.includes(f.key)) continue;
      const m = f.re.exec(s); if (!m) continue;
      const holes = m.slice(1);
      if (f.numbers && !holes.every((h) => NUMBERISH.test(h))) continue;
      return f.to.map((p, i) => p + (i < holes.length ? (depth < 3 ? piece(holes[i], depth + 1) : holes[i]) : '')).join('');
    }
    return null;
  };
  const SPLITS = [/(\n+)/, /( · )/, /((?<=[.!?…]) +(?=[A-ZÀ-Ý]))/, /( — )/, /((?<=[\w)\]]): )/, /(; )/];
  const piece = (raw: string, depth: number): string => {
    const s = raw.trim(); if (!s || !/[A-Za-z]{2}/.test(s)) return raw;
    const done = one(s, depth); if (done !== null) return raw.replace(s, () => done);
    if (depth > 5) return raw;
    for (const re of SPLITS) {
      const rows = raw.split(re);
      if (rows.length > 3) for (let i = 0; i < rows.length; i += 2) for (let j = rows.length - 1; j > i; j -= 2) {   // a message of two or more sentences stands in the catalogue as one
        const hit = b.whole.get(rows.slice(i, j + 1).join('').trim());
        if (hit !== undefined) { rows.splice(i, j - i + 1, '\u0001' + hit); break; }
      }
      if (rows.length > 1 || rows[0].startsWith('\u0001')) { const out = rows.map((r, i) => (i % 2 ? r : r.startsWith('\u0001') ? r.slice(1) : piece(r, depth + 1))).join(''); if (out !== raw) return out; }
    }
    return raw;
  };
  /** For log lines: also every NightShift sentence in the middle of a line. */
  const inside = (text: string): string => {
    let out = text;
    for (const p of b.parts) if (out.includes(p.key)) { p.re ??= new RegExp(p.src, 'g'); out = out.replace(p.re, (...m) => p.to.map((x, i) => x + (i < p.to.length - 1 ? piece(String(m[i + 1]), 4) : '')).join('')); }
    return out.replace(/ → FOUT: /, ' → ERROR: ').replace(/ → niet uitgevoerd: /, ' → not carried out: ').replace(/\bregels? (\d+)/g, 'line $1').replace(/\((\d+)x\)/g, '($1×)');
  };
  return (text: string, log = false): string => {
    const id = log ? '\u0000' + text : text;
    const had = cache.get(id); if (had !== undefined) return had;
    const out = log ? (b.whole.get(text.trim()) ?? piece(inside(text), 0)) : piece(text, 0);
    if (cache.size > 6000) cache.clear();
    if (text.length < 4000) cache.set(id, out);
    return out;
  };
}

let tr: ((s: string, log?: boolean) => string) | null = null;
/** The text in the language of the screen. */
export const t = (s: string, log = false): string => (tr ? tr(s, log) : s);

const SKIP = 'textarea,script,style,pre,code,[contenteditable="true"],[translate="no"]';
const ATTR = ['title', 'placeholder', 'aria-label', 'alt', 'aria-description', 'data-label'];
const written = new WeakMap<Node, string>();
const skipped = (el: Element | null) => { const s = el?.closest(SKIP); return !!s && !(el!.closest('[data-tx]') && s.contains(el!.closest('[data-tx]'))); };
function textNode(n: Text) {
  const v = n.nodeValue ?? ''; if (!v.trim() || written.get(n) === v || skipped(n.parentElement)) return;
  const out = t(v, !!n.parentElement?.closest('[data-tx]')); written.set(n, out); if (out !== v) n.nodeValue = out;
}
const attrs = new WeakMap<Element, Record<string, string>>();
function attributes(el: Element) {
  if (el.getAttribute('translate') === 'no') return;
  for (const a of ATTR) {
    const v = el.getAttribute(a); if (!v) continue;
    const mine = attrs.get(el) ?? {}; if (mine[a] === v) continue;
    const out = t(v); mine[a] = out; attrs.set(el, mine); if (out !== v) el.setAttribute(a, out);
  }
}
function walk(root: Node) {
  if (root.nodeType === 3) { textNode(root as Text); return; }
  if (root.nodeType !== 1) return;
  attributes(root as Element);
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let n = w.nextNode(); n; n = w.nextNode()) { if (n.nodeType === 3) textNode(n as Text); else attributes(n as Element); }
}

/** Called once before the first drawing. */
export async function startLang(): Promise<void> {
  if (current !== 'en') return;
  try { tr = makeTranslator(book((await import('./taal-en.json')).default as Record<string, string>)); }
  catch { current = 'nl'; window.alert('Engelse schermtekst kon niet worden geladen. Het scherm blijft Nederlands.'); return; }
  document.documentElement.lang = 'en';
  const en = (l: unknown) => (l === 'nl-NL' || l === 'nl' ? 'en-GB' : l) as string;
  const num = Number.prototype.toLocaleString; Number.prototype.toLocaleString = function (l, o) { return num.call(this, en(l), o); };
  for (const k of ['toLocaleString', 'toLocaleDateString', 'toLocaleTimeString'] as const) {
    const old = Date.prototype[k] as (l?: unknown, o?: unknown) => string;
    Date.prototype[k] = function (this: Date, l?: unknown, o?: unknown) { return old.call(this, en(l), o); } as never;
  }
  const ask = window.confirm.bind(window), say = window.alert.bind(window);
  window.confirm = (m) => ask(m === undefined ? m : t(String(m))); window.alert = (m) => say(m === undefined ? m : t(String(m)));
  new MutationObserver((list) => {
    for (const m of list) {
      if (m.type === 'characterData') textNode(m.target as Text);
      else if (m.type === 'attributes') attributes(m.target as Element);
      else m.addedNodes.forEach(walk);
    }
  }).observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTR });
  walk(document.documentElement);
}

/** The service keeps the choice too: a new browser profile follows it, at most once per window (never a reload loop). */
export function followService(l?: Lang): void {
  if (!l || l === current) return;
  try { if (sessionStorage.getItem(KEY) === l) return; sessionStorage.setItem(KEY, l); localStorage.setItem(KEY, l); if (localStorage.getItem(KEY) !== l) return; } catch { return; }
  window.location.reload();
}

/** Remember the choice; a new drawing from scratch is the cleanest way to switch. */
export function chooseLang(l: Lang, reload = true): void {
  try { localStorage.setItem(KEY, l); } catch { /* the service still knows it */ }
  if (reload && l !== current) window.location.reload();
}
