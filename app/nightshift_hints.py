"""Night Shift: controller diagnosis. Known causes for evidence that the verification produces (browser errors, build
errors, failed criteria). A small local model often does not know framework rules (e.g. Astro only bundles a <script>
without attributes) and keeps trying other things for many cycles; the controller tells it the known cause instead.

Each hint: (id, regex over the evidence, English text for the model, Dutch one-liner for the owner). {1}, {2} = regex groups.
Profiles can add their own: "hints": [{"match": "regex", "hint": "text for the model", "nl": "korte uitleg"}]."""
from __future__ import annotations
import re

HINTS = [
    ('bare-import', r'Failed to resolve module specifier ["\']([^"\']+)["\']',
     'The browser received a bare import of "{1}", so that script was NOT bundled. In Astro a <script> is bundled only when it has NO attributes: '
     'is:inline, type="module" or any other attribute make Astro copy it unchanged, and the browser cannot resolve "{1}". Fix: make it a plain <script> '
     '(no attributes) in the .astro file and import "{1}" and your own modules inside it; Astro/Vite then bundles everything. Remove is:inline and type="module" from that tag.',
     'script wordt niet gebundeld (is:inline of type="module"), dus de browser vindt "{1}" niet → gewone <script> zonder attributen'),
    ('import-outside-module', r'Cannot use import statement outside a module',
     'A script with import statements ran as a classic script. In Astro: use a plain <script> without attributes (Astro bundles it as a module). In plain HTML: <script type="module">.',
     'script met import draait als klassiek script → in Astro een gewone <script> zonder attributen'),
    ('frontmatter-browser', r'(?:document|window|navigator|localStorage) is not defined',
     'Browser-only code (document/window) runs at build time. In Astro move it from the frontmatter (between ---) into a plain <script>.',
     'browsercode draait tijdens de build (frontmatter) → naar een <script>'),
    ('not-defined', r'ReferenceError: (\w+) is not defined',
     '"{1}" is used in browser code but is not defined there. Define or import it in the same <script>. Astro frontmatter (between ---) never reaches the browser, and is:inline scripts cannot import.',
     '"{1}" bestaat niet in de browsercode → in hetzelfde script definiëren of importeren'),
    ('unresolved-import', r'(?:Could not resolve|Failed to resolve import|Cannot find module) ["\']([^"\']+)["\'](?: from ["\']([^"\']+)["\'])?',
     'The import "{1}" does not resolve{2_from}. Paths are relative to the importing file: check with glob where the target really is and fix the relative path (count the ../ levels); for a package, add it with add_dependency.',
     'import "{1}" klopt niet → pad relatief aan het bestand controleren'),
    ('missing-export', r'does not provide an export named ["\']?(\w+)',
     'The imported module has no export "{1}". grep for "export" in that module and import a name that exists.',
     'module heeft geen export "{1}"'),
    ('asset-404', r'(/[\w\-./]+\.(?:glb|gltf|bin|png|jpe?g|svg|webp|avif|ico|woff2?|hdr|mp4|webmanifest))[^|\n]{0,60}?(?:404|bestaat niet|not found)',
     '{1} gives 404: it is not in the build output. Static files must be in public/ (public{1} is served as {1}), or import the file in a bundled <script> with ?url. A root-level assets/ folder is not served.',
     '{1} geeft 404 → in public/ zetten of met ?url importeren'),
    ('asset-404b', r'(?:404|bestaat niet)[^|\n]{0,40}?(/[\w\-./]+\.(?:glb|gltf|bin|png|jpe?g|svg|webp|avif|ico|woff2?|hdr|mp4|webmanifest))',
     '{1} gives 404: it is not in the build output. Static files must be in public/ (public{1} is served as {1}), or import the file in a bundled <script> with ?url. A root-level assets/ folder is not served.',
     '{1} geeft 404 → in public/ zetten of met ?url importeren'),
    ('canvas-default', r'300\s*[×x]\s*150|geen renderer gekoppeld',
     'The canvas still has the default size 300×150: no renderer was attached, so the 3D init code never ran. Fix the JS errors first; then make sure the renderer uses this canvas (new THREE.WebGLRenderer({ canvas })) and sets its size.',
     'canvas 300×150: de 3D-code is nooit gestart → eerst de JS-fouten oplossen'),
    ('element-missing', r'element ["\']([^"\']+)["\'] niet gevonden',
     'The rendered page (after JavaScript ran) has no element {1}. The check looks at the live page, not at your source. If the element is created by JavaScript, e.g. new THREE.WebGLRenderer() makes its own <canvas>, give it the id in code (renderer.domElement.id = "...") or pass the existing element: new THREE.WebGLRenderer({ canvas: document.querySelector("{1}") }). The evidence lists the canvases that do exist.',
     'element {1} bestaat niet op de pagina → id controleren en JS-fouten eerst'),
    ('python-module', r"ModuleNotFoundError: No module named '([\w.]+)'",
     'Python cannot import "{1}": add it with add_dependency if it is a package, or fix the import path/package structure (__init__.py) if it is your own module.',
     'Python vindt module "{1}" niet'),
]

def _fill(template, m):
    def g(n):
        try: return m.group(n) or ''
        except IndexError: return ''
    out = template.replace('{2_from}', f' from {g(2)}' if g(2) else '')
    for n in (1, 2, 3): out = out.replace('{' + str(n) + '}', g(n) or 'it')
    return out

def evidence_text(qa, results=None):
    qa = qa or {}; parts = [str(x) for x in qa.get('errors') or []]
    for c in (qa.get('checks') or {}).values(): parts += [str(x) for x in c.get('error_lines') or []]
    parts += [str(r.get('evidence') or '') for r in results or [] if r.get('ok') is False]
    return '\n'.join(parts)

def diagnose(qa, results=None, profile=None, limit=5):
    """[(id, text for the model, Dutch one-liner)] for the known causes found in this evidence (most specific first, deduplicated)."""
    text = evidence_text(qa, results); out = []; seen = set()
    custom = [(f'profiel-{n}', h.get('match'), h.get('hint'), h.get('nl') or h.get('hint')) for n, h in enumerate((profile or {}).get('hints') or [], 1) if isinstance(h, dict)]
    for hid, pat, hint, nl in custom + HINTS:
        try: m = re.search(pat, text, re.I)
        except (re.error, TypeError): continue
        if not m: continue
        body = _fill(hint, m); key = hid.rstrip('b')
        if key in seen or body in {x[1] for x in out}: continue
        seen.add(key); out.append((hid, body, _fill(nl, m)))
        if len(out) >= limit: break
    return out

def model_text(diag):
    if not diag: return ''
    return 'CONTROLLER DIAGNOSIS (known causes of the failing evidence; fix these first, they are more reliable than guessing):\n' + '\n'.join(f'- {t}' for _, t, _ in diag)

def validate(hints):
    errs = []
    if hints is None: return errs
    if not isinstance(hints, list) or len(hints) > 30: return ['hints: lijst van maximaal 30 {match, hint}']
    for n, h in enumerate(hints, 1):
        if not isinstance(h, dict) or not isinstance(h.get('match'), str) or not isinstance(h.get('hint'), str): errs.append(f'hints {n}: match en hint (tekst) zijn verplicht'); continue
        if len(h['match']) > 300 or len(h['hint']) > 800: errs.append(f'hints {n}: te lang'); continue
        try: re.compile(h['match'])
        except re.error as e: errs.append(f'hints {n}: ongeldige regex ({e})')
    return errs

# ---------- root-cause grouping (RC9) ----------
_ROUTE_RE = re.compile(r'^(?P<route>/[^\s:\[]*)\s*(?:\[(?P<vp>[\w\- ]+)\])?:\s*(?P<msg>.+)$', re.S)

def group_errors(errors):
    """Raw QA errors -> distinct causes: one entry per message, with how often it occurred and on which routes/viewports.
    The raw list stays untouched in qa.json (audit); this is only how the evidence is presented."""
    groups = {}
    for e in errors or []:
        e = str(e); m = _ROUTE_RE.match(e)
        route, vp, msg = (m.group('route'), m.group('vp'), m.group('msg').strip()) if m else (None, None, e.strip())
        g = groups.setdefault(msg, {'cause': msg, 'count': 0, 'routes': [], 'viewports': []})
        g['count'] += 1
        if route and route not in g['routes']: g['routes'].append(route)
        if vp and vp not in g['viewports']: g['viewports'].append(vp)
    return sorted(groups.values(), key=lambda g: (-g['count'], g['cause']))

def group_line(g, routes=4):
    where = ''
    if g['routes']: where = ' on ' + ', '.join(g['routes'][:routes]) + (f' +{len(g["routes"]) - routes} more' if len(g['routes']) > routes else '')
    if g['viewports']: where += f' ({", ".join(g["viewports"])})'
    return f'{g["cause"][:260]} — {g["count"]}×{where}'

def groups_summary(errors):
    gs = group_errors(errors)
    return f'{len(errors or [])} errors = {len(gs)} distinct cause{"s" if len(gs) != 1 else ""}', gs
