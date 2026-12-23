"""Night Shift sessions: ordered work packages with acceptance criteria (project-agnostic; example plans live in bootstrap files).
A session closes only when ALL its criteria pass in the same verified cycle. No tkinter here (unit-testable)."""
from __future__ import annotations
import fnmatch, re, uuid
from pathlib import Path, PurePosixPath


# 16-12: eight sessions parked at N-1/N with only the "model:" criterion open; the judge kept writing "no behaviour
# evidence" (open a PNG as a tab, selection limits paint, cancel a transform). Code that exists is not evidence: a test that
# drives the claimed behaviour is.
MODEL_CLAIM_RULE = ('MODEL CRITERIA ("model: ...") are judged ONLY on evidence. For every open model criterion make sure a test exercises '
                    'exactly that claimed behaviour through the real code path (for UI behaviour a browser test that clicks/drags and checks '
                    'the resulting document or pixels; for logic a unit test that calls the exported function the UI uses), and that the '
                    'test runs in the project test command. Name the test after the claim. Without such a test the criterion stays open, '
                    'however complete the code is.')


def has_model_criteria(session):
    return any(re.match(r'\s*(model|review)\s*:', str(c), re.I) for c in (session or {}).get('criteria') or [])

ROUTE_RE = re.compile(r'/[A-Za-z0-9/_-]*')
UNITS = {'b': 1, 'kb': 1024, 'kib': 1024, 'mb': 1024 ** 2, 'mib': 1024 ** 2}
HELP = '''Eén criterium per regel. Automatisch gecontroleerd door de controller:
  qa                                  alle controles van het profiel slagen (build, tests, browser, HTTP)
  build                               build slaagt (geldt altijd impliciet)
  route /projecten/                   pagina geeft HTTP 200 en heeft geen QA-fouten
  file ASSET-INVENTORY.md             bestand bestaat in de kandidaat
  contains src/* :: GLTFLoader        een tekstbestand dat matcht bevat de regex (* matcht ook submappen)
  notcontains src/* :: placeholder-   geen enkel matchend bestand bevat de regex
  canvas /                            pagina heeft ≥1 <canvas> en geen JS-fouten (desktop)
  dom / :: [data-portal-state]        CSS-selector bestaat op de pagina (QA wacht tot 10 s)
  webgl /                             <html data-webgl="ready"> op de pagina
  bytes / <= 3 MiB                    pagina laadt ten hoogste zoveel bij paginaload
  check test                          controle uit het profiel slaagt (build, typecheck, test, acceptance of eigen id)
  test                                alle testcontroles uit het profiel slagen
  acceptance                          de vergrendelde acceptatietests slagen
  http GET /api/items 200             HTTP-status van de draaiende app (profiel met server)
  http GET /api/items 200 :: "id"     … en de body matcht de regex
  coverage >= 80                      testdekking (uit de testuitvoer) is minstens 80%
  visible / :: canvas >= 5%           element is echt zichtbaar: % pixels in de screenshot dat afwijkt van de achtergrond
  design /                            geen meetbare ontwerpfouten (contrast, overlap, afgekapte tekst, uitlijning, tussenruimte, beelden)
  look / :: Is het 3D-logo zichtbaar?  een vision-model bekijkt de screenshot van de pagina en beantwoordt de vraag
Alle andere regels (of 'model: …') beoordeelt het model per criterium: modeloordeel.'''

def new_id(): return uuid.uuid4().hex[:8]

def _path_ok(p): return bool(ROUTE_RE.fullmatch(p)) and '//' not in p
PLUGIN_WORDS = set()  # criterion words registered by plugins (nightshift_sdk)
CHECK_ID = re.compile(r'[a-z][a-z0-9_-]{0,40}')
HTTP_RE = re.compile(r'(?:(GET|POST|PUT|PATCH|DELETE|HEAD)\s+)?(/\S*)\s+([1-5][0-9][0-9])', re.I)
def parse_criterion(line):
    s = (line or '').strip()
    if not s or s.startswith('#'): return None
    word, _, rest = s.partition(' '); w = word.lower().rstrip(':'); rest = rest.strip()
    def bad(msg): return {'type': 'invalid', 'text': s, 'error': msg + " (begin met 'model:' voor vrije tekst)"}
    if w in ('model', 'review'): return {'type': 'model', 'text': s, 'claim': rest or s}
    if w in PLUGIN_WORDS: return {'type': 'plugin', 'text': s, 'word': w, 'rest': rest}
    if w == 'qa' and not rest: return {'type': 'qa', 'text': s}
    if w in ('check', 'cmd'):
        return {'type': 'check', 'text': s, 'id': rest} if CHECK_ID.fullmatch(rest) else bad('check verwacht een controle-id, bijv. check test')
    if w in ('test', 'tests') and not rest: return {'type': 'tests', 'text': s}
    if w == 'acceptance' and not rest: return {'type': 'check', 'text': s, 'id': 'acceptance'}
    if w == 'http':
        head, sep, rx = rest.partition('::'); m = HTTP_RE.fullmatch(head.strip())
        if not m or '//' in m.group(2): return bad('http verwacht: http GET /pad 200  (optioneel :: regex)')
        rx = rx.strip().strip('"') if sep else None
        if sep and not rx: return bad('http: lege regex na ::')
        if rx:
            try: re.compile(rx)
            except re.error as e: return bad(f'ongeldige regex: {e}')
        return {'type': 'http', 'text': s, 'method': (m.group(1) or 'GET').upper(), 'path': m.group(2), 'status': int(m.group(3)), 'regex': rx}
    if w == 'visible':
        m = re.fullmatch(r'(/\S*)(?:\s*::\s*(.+?))?(?:\s*>=\s*([0-9]{1,3}(?:[.,][0-9]+)?)\s*%?)?', rest or '/')
        if not m or not _path_ok(m.group(1)) or (m.group(2) and len(m.group(2)) > 200): return bad('visible verwacht: visible /pad :: css-selector >= 5%')
        return {'type': 'visible', 'text': s, 'path': m.group(1), 'selector': (m.group(2) or 'canvas').strip(), 'min': float((m.group(3) or '5').replace(',', '.'))}
    if w == 'design' and (not rest or rest.startswith('/')):
        return {'type': 'design', 'text': s, 'path': rest or '/'} if _path_ok(rest or '/') else bad('design verwacht: design /pad')
    if w == 'look':
        p_, sep, q = rest.partition('::'); p_, q = p_.strip(), q.strip()
        if not sep or not _path_ok(p_) or not 5 <= len(q) <= 400: return bad('look verwacht: look /pad :: vraag over wat zichtbaar is')
        return {'type': 'look', 'text': s, 'path': p_, 'question': q}
    if w == 'coverage':
        m = re.fullmatch(r'>=\s*([0-9]{1,3}(?:[.,][0-9]+)?)\s*%?', rest)
        return {'type': 'coverage', 'text': s, 'min': float(m.group(1).replace(',', '.'))} if m else bad('coverage verwacht: coverage >= 80')
    if w == 'build' and not rest: return {'type': 'build', 'text': s}
    if w == 'route':
        return {'type': 'route', 'text': s, 'path': rest} if _path_ok(rest) else bad('route verwacht een pad zoals /projecten/')
    if w == 'file':
        return {'type': 'file', 'text': s, 'path': rest} if rest and not rest.startswith('/') and '..' not in rest and '\\' not in rest else bad('file verwacht een relatief pad zoals HANDOFF.md')
    if w in ('contains', 'notcontains'):
        glob, sep, rx = rest.partition('::'); glob, rx = glob.strip(), rx.strip()
        if not sep or not glob or not rx or '..' in glob: return bad(f'{w} verwacht: {w} <glob> :: <regex>')
        try: re.compile(rx)
        except re.error as e: return bad(f'ongeldige regex: {e}')
        return {'type': w, 'text': s, 'glob': glob, 'regex': rx}
    if w == 'canvas':
        p = rest or '/'
        return {'type': 'canvas', 'text': s, 'path': p} if _path_ok(p) else bad('canvas verwacht een pad zoals /')
    if w == 'webgl':
        p = rest or '/'
        return {'type': 'dom', 'text': s, 'path': p, 'selector': 'html[data-webgl="ready"]'} if _path_ok(p) else bad('webgl verwacht een pad zoals /')
    if w == 'dom':
        p, sep, sel = rest.partition('::'); p, sel = p.strip(), sel.strip()
        if not sep or not sel or not _path_ok(p) or len(sel) > 200: return bad('dom verwacht: dom /pad :: css-selector')
        return {'type': 'dom', 'text': s, 'path': p, 'selector': sel}
    if w == 'bytes':
        m = re.fullmatch(r'(/\S*)\s*<=\s*([0-9]+(?:[.,][0-9]+)?)\s*([KkMm]i?[Bb]|[Bb])', rest)
        if not m or not _path_ok(m.group(1)): return bad('bytes verwacht: bytes / <= 3 MiB')
        return {'type': 'bytes', 'text': s, 'path': m.group(1), 'max': int(float(m.group(2).replace(',', '.')) * UNITS[m.group(3).lower()])}
    return {'type': 'model', 'text': s, 'claim': s}
def session_criteria(session):
    """Use screen coverage only for a matching, explicit viewport-area goal."""
    criteria = parse_criteria(session.get('criteria') or [])
    goal = str(session.get('goal') or '')
    for c in criteria:
        if c.get('type') != 'visible': continue
        pattern = re.escape(c['selector']) + r'(?![\w-])[^.!?\n]{0,130}?(\d+(?:[.,]\d+)?)\s*%\s*(?:van (?:het |de )?|of (?:the )?)?(?:viewportoppervlak|schermoppervlak|viewport area)\b'
        if any(float(x.replace(',', '.')) == c['min'] for x in re.findall(pattern, goal, re.I)):
            c['metric'] = 'viewport'
    return criteria


def parse_criteria(lines):
    return [c for c in (parse_criterion(x) for x in lines) if c]
REFERENCE_EXT = ('.png', '.jpg', '.jpeg', '.webp')
REFERENCE_MAX = 10 * 1024 * 1024
def validate_session(d):
    """Return list of problems (empty = valid)."""
    errs = []
    if not isinstance(d, dict): return ['geen object']
    if not str(d.get('name') or '').strip(): errs.append('naam ontbreekt')
    if len(str(d.get('name') or '')) > 200: errs.append('naam te lang')
    if len(str(d.get('goal') or '')) > 20000: errs.append('sessiedoel langer dan 20.000 tekens')
    if d.get('model') and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}', str(d['model'])): errs.append('ongeldige modelnaam')
    for flag in ('approval', 'acceptance'):
        if flag in d and not isinstance(d[flag], bool): errs.append(f'{flag} moet true of false zijn')
    if d.get('kind', 'delivery') not in ('delivery', 'diagnostic'): errs.append('kind moet delivery of diagnostic zijn')
    if d.get('kind') == 'diagnostic' and (d.get('acceptance') or d.get('approval')): errs.append('nulmeting kan geen eindacceptatie zijn')
    if d.get('visual_workflow') not in (None, 'prototype', 'improvement'): errs.append('visual_workflow moet prototype of improvement zijn')
    if d.get('visual_workflow') == 'prototype' and (d.get('approval') or d.get('acceptance')): errs.append('prototype is geen eindacceptatie')
    refs = d.get('references')
    if refs is not None:
        if not isinstance(refs, list) or len(refs) > 4: errs.append('maximaal 4 referentieafbeeldingen')
        else:
            for r in refs:
                where = isinstance(r, dict) and (r.get('path') or r.get('source'))
                if not isinstance(where, str) or not where.lower().endswith(REFERENCE_EXT): errs.append('referentie moet een png-, jpg- of webp-afbeelding zijn'); break
    # files is only a pointer in the prompt (cheap, shown per folder): a large list and patterns like src/core/*.mjs are fine.
    # context is given in full every cycle (expensive): it stays short and names real files.
    for key, most, pattern in (('files', 200, True), ('context', 12, False)):
        v = d.get(key)
        if v is None: continue
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v): errs.append(f'{key} moet een lijst met bestandspaden zijn'); continue
        if len(v) > most:
            errs.append(f'{key} heeft {len(v)} paden; hoogstens {most}.' + (' Gebruik een patroon zoals src/core/*.mjs of src/** voor een hele map.' if pattern else
                        ' Context wordt elke beurt volledig meegegeven: noem alleen de bestanden die het model echt moet kennen, en zet de rest in files.')); continue
        bad = [x for x in v if x.startswith(('/', '\\')) or re.match(r'^[A-Za-z]:', x) or '..' in re.split(r'[\\/]', x) or (not pattern and '*' in x)]
        if bad: errs.append(f'{key}: "{bad[0][:60]}" moet een pad binnen het project zijn, zonder ..' + ('' if pattern else ' of *'))
    if 'max_lines' in d and not (isinstance(d['max_lines'], int) and not isinstance(d['max_lines'], bool) and 50 <= d['max_lines'] <= 5000): errs.append('max_lines moet een geheel getal van 50 tot 5000 zijn')
    crit = parse_criteria(d.get('criteria') or [])
    if not crit: errs.append('minstens één criterium nodig')
    if len(crit) > 60: errs.append('maximaal 60 criteria')
    errs += [f'criterium "{c["text"][:60]}": {c["error"]}' for c in crit if c['type'] == 'invalid']
    return errs
def qa_targets(criteria):
    """Extra routes and selectors that the browser QA must test for these criteria."""
    routes, selectors = [], {}
    for c in criteria:
        if c['type'] in ('route', 'canvas', 'dom', 'bytes', 'visible', 'look', 'design'):
            if c['path'] not in routes: routes.append(c['path'])
        if c['type'] == 'dom': selectors.setdefault(c['path'], []).append(c['selector'])
    return routes, selectors

def http_targets(criteria):
    """HTTP requests the verification must perform for these criteria (server profiles)."""
    out = []
    for c in criteria:
        if c['type'] == 'http':
            t = {'method': c['method'], 'path': c['path']}
            if t not in out: out.append(t)
    return out
def visible_targets(criteria):
    """Selectors whose real on-screen visibility the browser QA must measure, per route."""
    out = {}
    for c in criteria:
        if c['type'] == 'visible' and c['selector'] not in out.setdefault(c['path'], []): out[c['path']].append(c['selector'])
    return out
def needs_vision(criteria):
    return any(c['type'] == 'look' for c in criteria)
def requires_approval(session):
    return bool(session.get('approval') or session.get('acceptance'))

def _entries(qa, path, viewport=None):
    return [r for r in (qa or {}).get('routes') or [] if r.get('route') == path and (viewport is None or r.get('viewport') == viewport)]
def _route_errors(qa, path):
    return [e for e in (qa or {}).get('errors') or [] if str(e).startswith((f'{path} [', f'{path}:'))]
def _files(candidate, glob, inventory_fn):
    pat = glob.strip()
    pats = {pat, re.sub(r'(^|/)\*\*/', r'\1', pat)}  # "**/" also means no folder at all: **/*.html includes index.html in the root
    return [rel for rel in inventory_fn(candidate) if rel == pat or any(fnmatch.fnmatchcase(rel, x) for x in pats)]
def design_findings(entries, level=None):
    """Measured design defects as readable lines; the same defect on several viewports is one line."""
    seen = {}
    for e in entries or []:
        for f in e.get('design') or []:
            if not isinstance(f, dict) or (level and f.get('level') != level): continue
            hit = seen.setdefault((f.get('kind'), f.get('where')), [f, []])
            if e.get('viewport') not in hit[1]: hit[1].append(e.get('viewport'))
    return [f"{f.get('kind')}: {f.get('where')} {f.get('text')} [{', '.join(str(x) for x in v)}]" for f, v in seen.values()]
def evaluate_auto(criteria, qa, candidate, inventory_fn, text_ext, build_ok, plugin_eval=None):
    """Evaluate every criterion that the controller can check itself. Model criteria get ok=None."""
    out = []
    qa = qa or {}
    for i, c in enumerate(criteria, 1):
        r = {'index': i, 'type': c['type'], 'text': c['text'], 'kind': {'model': 'model', 'look': 'vision'}.get(c['type'], 'auto'), 'ok': None, 'evidence': ''}
        t = c['type']
        try:
            if t == 'invalid': r.update(ok=False, evidence=c.get('error', 'ongeldig criterium'))
            elif t == 'model': r.update(ok=None, evidence='wacht op modeloordeel')
            elif t == 'look':
                if not build_ok: r.update(ok=False, evidence='build mislukt; geen screenshot')
                elif not _entries(qa, c['path']): r.update(ok=False, evidence='pagina niet getest door QA')
                else: r.update(ok=None, evidence='wacht op vision-oordeel')
            elif t == 'visible':
                ents = _entries(qa, c['path'])
                v = ((ents[0].get('visible') or {}).get(c['selector']) if ents else None)
                if not ents: r.update(ok=False, evidence='pagina niet getest door QA')
                elif not v: r.update(ok=False, evidence='niet gemeten (oude QA-runner?)')
                elif not v.get('found'):
                    cands = [x for x in v.get('candidates') or [] if isinstance(x, dict)]
                    r.update(ok=False, evidence=f'element "{c["selector"]}" niet gevonden op de gerenderde pagina' + ('; wel aanwezig: ' + ', '.join(f'<canvas' + (f' id="{x["id"]}"' if x.get('id') else ' zonder id') + (f' class="{x["cls"]}"' if x.get('cls') else '') + f'> {x.get("w")}×{x.get("h")}' for x in cands[:3]) if cands else '; er staat ook geen ander canvas op de pagina'))
                elif v.get('error') and not v.get('pct'): r.update(ok=False, evidence=f'element "{c["selector"]}" gevonden, maar de pixelmeting mislukte: {v["error"]}')
                elif c.get('metric') == 'viewport':
                    area = v.get('viewportPct')
                    if not isinstance(area, (int, float)):
                        r.update(ok=False, evidence='Schermoppervlak niet gemeten')
                    else:
                        r.update(ok=area >= c['min'] and (v.get('pct') or 0) > 0,
                                 evidence=f'{area:.1f}% van het scherm (minimaal {c["min"]:g}%), {v.get("pct", 0):g}% contrasterende pixels')
                else: r.update(ok=(v.get('pct') or 0) >= c['min'], evidence=f'{v.get("pct", 0):g}% zichtbare pixels in {v.get("w")}×{v.get("h")} (minimaal {c["min"]:g}%)')
            elif t == 'design':
                ents = _entries(qa, c['path']); measured = [e for e in ents if isinstance(e.get('design'), list)]
                bad_ = design_findings(ents, 'fout'); soft = design_findings(ents, 'let op')
                if not build_ok: r.update(ok=False, evidence='build mislukt; niet te controleren')
                elif not ents: r.update(ok=False, evidence='pagina niet getest door QA')
                elif not measured: r.update(ok=False, evidence='niet gemeten (oude QA-runner?)')
                else: r.update(ok=not bad_, evidence=(f'{len(bad_)} meetbare ontwerpfout(en): ' + ' | '.join(bad_[:8]) if bad_ else f'geen meetbare ontwerpfouten op {len(measured)} formaten') + (f' — let op: ' + ' | '.join(soft[:3]) if soft else ''))
            elif t == 'plugin':
                if not plugin_eval: r.update(ok=False, evidence='plugin niet geladen')
                else: ok, ev = plugin_eval(c, qa); r.update(ok=bool(ok), evidence=str(ev)[:400])
            elif not build_ok and t != 'file' and t not in ('contains', 'notcontains'): r.update(ok=False, evidence='build mislukt; niet te controleren')
            elif t == 'build': r.update(ok=bool(build_ok), evidence='build geslaagd' if build_ok else 'build mislukt')
            elif t == 'qa':
                errs = qa.get('errors') or []
                import nightshift_hints as _h; gs = _h.group_errors(errs)
                r.update(ok=qa.get('ok') is True and not errs, evidence=f'{len(errs)} QA-fouten' + (f' ({len(gs)} oorza{"ken" if len(gs) != 1 else "ak"}): ' + ' | '.join(f'{g["cause"][:150]} ({g["count"]}×)' for g in gs[:4]) if errs else ''))
            elif t == 'route':
                ents = _entries(qa, c['path']); errs = _route_errors(qa, c['path'])
                if not ents: r.update(ok=False, evidence='niet getest door QA')
                else:
                    codes = sorted({str(e.get('status')) for e in ents})
                    r.update(ok=all(e.get('status') == 200 for e in ents) and not errs, evidence=f'HTTP {",".join(codes)}; {len(errs)} fouten' + (': ' + ' | '.join(errs[:3]) if errs else ''))
            elif t == 'file':
                p = Path(candidate) / c['path']
                r.update(ok=p.is_file(), evidence='bestaat' if p.is_file() else 'ontbreekt')
            elif t in ('contains', 'notcontains'):
                rx = re.compile(c['regex']); hits = []; scanned = 0
                for rel in _files(candidate, c['glob'], inventory_fn):
                    if PurePosixPath(rel).suffix.lower() not in text_ext: continue
                    p = Path(candidate) / rel
                    if p.stat().st_size > 2 * 1024 ** 2: continue
                    scanned += 1
                    if rx.search(p.read_text(encoding='utf-8', errors='replace')): hits.append(rel)
                if t == 'contains': r.update(ok=bool(hits), evidence=(f'gevonden in {hits[0]}' + (f' (+{len(hits) - 1})' if len(hits) > 1 else '')) if hits else f'niet gevonden in {scanned} bestanden')
                else: r.update(ok=not hits, evidence=f'nog aanwezig in: {", ".join(hits[:5])}' if hits else f'niet aanwezig ({scanned} bestanden doorzocht)')
            elif t == 'check':
                ch = (qa.get('checks') or {}).get(c['id'])
                if not ch: r.update(ok=False, evidence=f'controle "{c["id"]}" niet uitgevoerd' + ('' if c['id'] in (qa.get('checks') or {}) else f' (beschikbaar: {", ".join(qa.get("checks") or {}) or "geen"})'))
                else: r.update(ok=ch.get('ok') is True, evidence=f'exit {ch.get("rc")} in {ch.get("seconds", "?")} s' + ('' if ch.get('ok') else (f' · {ch["status"]}' if ch.get('status') else '') + ': ' + ' | '.join((ch.get('error_lines') or [])[:3])[:300]))
                if ch and ch.get('excused'): r['evidence'] += '; alleen tests van een geparkeerde sessie falen: ' + ' | '.join(ch['excused'])[:200]
            elif t == 'tests':
                # "test" means the project's own tests (profile.tests). The locked acceptance suite has its own criterion
                # ("acceptance"): it covers the whole plan, so counting it here made every session before the last one unreachable.
                tests = [(k, v) for k, v in (qa.get('checks') or {}).items() if v.get('kind') == 'test']
                bad_ = [k for k, v in tests if not v.get('ok')]; away = [k for k, v in tests if v.get('ok') and v.get('excused')]   # excused is not passed: say so
                r.update(ok=bool(tests) and not bad_, evidence=(f'{len(tests) - len(bad_) - len(away)}/{len(tests)} testcontroles geslaagd' + (f'; {len(away)} falen nog en horen bij een geparkeerde sessie: ' + ', '.join(away) if away else '') + (': faalt ' + ', '.join(bad_) if bad_ else '')) if tests else 'nog geen tests om te draaien: het profiel heeft geen testopdracht en er is nog geen tests/<naam>.test.mjs; schrijf Node-tests, dan draait de controller ze zelf met node --test')
            elif t == 'http':
                hit = next((h for h in qa.get('http') or [] if h.get('method') == c['method'] and h.get('path') == c['path']), None)
                if not hit: r.update(ok=False, evidence='niet getest (draait de server? profiel met server vereist)')
                else:
                    ok = hit.get('status') == c['status']
                    if ok and c.get('regex'): ok = bool(re.search(c['regex'], hit.get('body') or ''))
                    r.update(ok=ok, evidence=f'HTTP {hit.get("status")}' + (f' · {hit.get("error")}' if hit.get('error') else '') + (f' · body {"matcht" if ok else "matcht niet"}' if c.get('regex') and hit.get('status') == c['status'] else ''))
            elif t == 'coverage':
                cov = qa.get('coverage')
                if cov is None: r.update(ok=False, evidence='geen dekkingspercentage in de testuitvoer gevonden (bijv. pytest --cov, go test -cover, c8/nyc)')
                else: r.update(ok=cov >= c['min'], evidence=f'dekking {cov:g}% (minimaal {c["min"]:g}%)')
            elif t == 'canvas':
                ents = _entries(qa, c['path'], 'desktop'); js = [e for e in _route_errors(qa, c['path']) if 'JS error' in e]
                if not ents: r.update(ok=False, evidence='niet getest door QA')
                else: n = ents[0].get('canvas') or 0; r.update(ok=n >= 1 and not js, evidence=f'{n} canvas, {len(js)} JS-fouten')
            elif t == 'dom':
                entries = _entries(qa, c['path'])
                ents = [e for e in entries if e.get('viewport') == 'desktop'] or entries
                if not ents: r.update(ok=False, evidence='niet getest door QA')
                else:
                    n = (ents[0].get('selectors') or {}).get(c['selector'])
                    r.update(ok=isinstance(n, int) and n > 0, evidence='ongeldige CSS-selector' if n == -1 else
                             f'{n} element(en) op {ents[0].get("viewport", "pagina")}' if n is not None else 'selector niet gemeten')
            elif t == 'bytes':
                ents = _entries(qa, c['path'], 'desktop')
                if not ents or ents[0].get('bytes') is None: r.update(ok=False, evidence='niet gemeten door QA')
                else: b = ents[0]['bytes']; r.update(ok=b <= c['max'], evidence=f'{b / 1048576:.2f} MiB geladen (max {c["max"] / 1048576:.2f} MiB)')
        except (OSError, re.error, ValueError) as e:
            r.update(ok=False, evidence=f'controle mislukt: {e}')
        out.append(r)
    return out
def summary(results):
    passed = sum(1 for r in results if r['ok'] is True)
    return passed, len(results)
def failing(results):
    return [r for r in results if r['ok'] is not True]

def plan(items):
    return [{'id': new_id(), 'name': n, 'goal': g, 'criteria': c} for n, g, c in items]


def waived(defs, states, act=None):
    """Criteria that a newer wish of the owner (a side session that is running or done) replaced: {(session id, criterion text)}."""
    return {(r.get('session'), r.get('criterion')) for d in defs if d.get('side') and (d['id'] == act or (states.get(d['id']) or {}).get('status') == 'done') for r in d.get('replaces') or []}

def newer_wishes(defs, states, act):
    """For the model: what the owner changed since the plan was written."""
    rows = [f'- {d["name"]}: {str(d.get("goal") or "")[:500]}' for d in defs if d.get('side') and d['id'] != act and (states.get(d['id']) or {}).get('status') == 'done']
    return '\n\nNEWER OWNER WISHES, already carried out. They outrank the master goal and the text of this session; never bring back what they removed:\n' + '\n'.join(rows[-6:]) if rows else ''

def closed_criteria(item):
    """What a finished session must keep meeting. A criterion that was still open when the owner (or the cycle limit of an enrichment round)
    closed it is no regression later, and an enrichment's before/after comparison only means something during that round."""
    d = item.get('definition') or {}; open_ = {r.get('text') for r in item.get('results') or [] if r.get('ok') is not True}
    return [c for c in session_criteria(d) if c['text'] not in open_ and not (d.get('enrich_of') and c['type'] in ('look', 'model'))]

def quality_gate(session, qa, baseline, more_sessions=False):
    """Diagnostics may record existing failures, never introduce new ones or claim QA success.
    The same holds for a session that does not ask for `qa` itself while other sessions still follow: faults the project already
    had before the run belong to them (12 December: 'change no pages yet' could not close, because the missing pages came in session 2)."""
    if qa.get('ok'): return True
    inherits = more_sessions and not session.get('visual_workflow') and not any(c['type'] == 'qa' for c in parse_criteria(session.get('criteria') or []))
    if (session.get('kind') != 'diagnostic' and not inherits) or not qa.get('build_ok') or not baseline: return False
    errors = set(qa.get('errors') or [])
    previous = set(baseline.get('errors') or [])
    if not errors or not errors <= previous: return False
    for name, old in (baseline.get('checks') or {}).items():
        current = (qa.get('checks') or {}).get(name)
        if not current or current.get('skipped'): return False
        if old.get('ok') and not current.get('ok'): return False
    return True


# ---------- ready-made richness criteria (one click in the session dialog) ----------
RICHNESS = {
    'Rijke pagina (opbouw en beeld)': [
        'dom {r} :: main section:nth-of-type(4)',
        'dom {r} :: img[alt]:not([alt=""])',
        'visible {r} :: main img >= 5%',
        'design {r}',
        'look {r} :: Heeft de bovenkant van de pagina diepte (minstens drie lagen: achtergrond, beeld of vorm, tekst) en één duidelijke call-to-action?',
        'look {r} :: Is er een duidelijke visuele hiërarchie met afwisselende secties (niet overal dezelfde blokken) en voldoende witruimte?',
    ],
    'Eerlijke inhoud (geen opvulling)': [
        'notcontains src/** :: (?i)lorem ipsum|dolor sit amet|placeholder text',
        'look {r} :: Zijn alle secties gevuld met echte inhoud, zonder lege vlakken, kapotte afbeeldingen of nep-tekst?',
        'model: Alle teksten komen uit PROJECT-BRIEF of de projectdata; ontbrekende feiten staan als [TODO eigenaar] en er zijn geen verzonnen namen, cijfers of citaten.',
    ],
    'Interactie en afwerking': [
        'dom {r} :: a[href]:not([href="#"]):not([href=""])',
        'model: Hover- en focusstaten zijn zichtbaar, animaties respecteren prefers-reduced-motion en er zijn geen consolefouten.',
        'look {r} :: Voelen knoppen, kaarten en links afgewerkt aan (afgeronde vormen, consistente kleuren, zichtbare hover/focus-stijl)?',
    ],
    'Snel en licht': [
        'bytes {r} <= 3 MiB',
        'model: Afbeeldingen hebben passende afmetingen en lazy-loading; zware scripts laden alleen waar ze nodig zijn.',
    ],
}

def richness_lines(group, existing=()):
    """Criteria lines for one group, on the first route used in the session (default /); skips lines already present."""
    route = '/'
    for line in existing:
        c = parse_criterion(line)
        if c and c.get('path') and c['type'] in ('route', 'look', 'canvas', 'dom', 'visible'): route = c['path']; break
    have = {str(x).strip() for x in existing}
    return [l.replace('{r}', route) for l in RICHNESS[group] if l.replace('{r}', route) not in have]
