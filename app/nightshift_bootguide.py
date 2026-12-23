"""Writing and reading bootstraps with the help of any chat model: one self-contained explanation with a real example,
and a forgiving reader for what comes back (code fences, text around the JSON, trailing commas) with errors a person can act on."""
import json, re
from pathlib import Path
import nightshift_profiles as pr, nightshift_sessions as sess

EXAMPLE = Path(__file__).with_name('bootstraps') / 'voorbeeld-urenbriefje.nsboot.json'
TOP = ('nsboot', 'name', 'description', 'project', 'profile', 'goal', 'goal_file', 'compact_output', 'mcp', 'agent', 'sessions', 'ideas')
PROFILE = ('scaffold', 'runtime', 'deps', 'build', 'typecheck', 'tests', 'server', 'qa', 'http', 'services', 'env', 'files', 'acceptance', 'hints', 'prompt', 'label', 'description', 'preset')

# (example, expected type, meaning) — the test checks that every example is read as that type, and that no type is missing.
CRITERIA = (
    ('qa', 'qa', 'Alle controles van het profiel slagen, zonder browserfouten.'),
    ('build', 'build', 'De build slaagt.'),
    ('test', 'tests', 'Alle tests uit profile.tests slagen.'),
    ('check lint', 'check', 'De test met id "lint" uit profile.tests slaagt.'),
    ('coverage >= 80', 'coverage', 'Testdekking. Het testcommando moet dan ook dekking meten, bijvoorbeeld node --test --experimental-test-coverage.'),
    ('route /contact/', 'route', 'De pagina laadt zonder fouten.'),
    ('dom /contact/ :: form input[type=email]', 'dom', 'Dit element bestaat op de pagina. Zegt niets over gedrag.'),
    ('design /', 'design', 'De browser meet contrast, afgekapte tekst, overlap en uitlijning.'),
    ('look / :: Is de hoofdknop direct zichtbaar en goed leesbaar?', 'look', 'Een vision-model beantwoordt één ja/nee-vraag over de schermafbeelding.'),
    ('visible / :: #kaart >= 10%', 'visible', 'Het element vult echt een deel van het scherm.'),
    ('canvas /spel/', 'canvas', 'Er is een canvas, zonder JavaScript-fouten.'),
    ('webgl /spel/', 'dom', 'De pagina zet zelf data-webgl="ready" op <html> na een getekend frame. Noem dat dan ook in het doel.'),
    ('bytes / <= 2 MiB', 'bytes', 'De laadgrootte van de pagina.'),
    ('http GET /api/items 200 :: "items"', 'http', 'Status en optioneel de inhoud (regex). Alleen met profile.server.'),
    ('file README.md', 'file', 'Het bestand bestaat.'),
    ('contains src/** :: localStorage', 'contains', 'De regex komt voor in de bestanden.'),
    ('notcontains **/*.html :: (?i)lorem ipsum', 'notcontains', 'De regex komt niet voor.'),
    ('model: Na herladen staan de ingevoerde uren er nog.', 'model', 'Een model beoordeelt dit aan de hand van bewijs. Gebruik dit voor gedrag, samen met een echte test.'),
)

# A start for an API, without packages: every chat model got this part wrong when the explanation only described it.
SERVER = {'project': {'preset': 'python-web'}, 'profile': {
    'scaffold': {'command': """set -e
mkdir -p tests
cat > metingen.py <<'EINDE'
def gemiddelde(waarden):
    return sum(waarden) / len(waarden)
EINDE
cat > server.py <<'EINDE'
from http.server import BaseHTTPRequestHandler, HTTPServer
class App(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == '/gezond' else 404)
        self.end_headers()
        self.wfile.write(b'ok')
if __name__ == '__main__':
    HTTPServer(('0.0.0.0', 8000), App).serve_forever()
EINDE
cat > tests/test_metingen.py <<'EINDE'
import unittest
from metingen import gemiddelde
class Metingen(unittest.TestCase):
    def test_gemiddelde(self):
        self.assertEqual(gemiddelde([1, 3]), 2)
EINDE"""},
    'server': {'start': 'python server.py', 'port': 8000, 'ready': '/gezond', 'timeout': 60},
    'tests': [{'id': 'test', 'kind': 'test', 'command': 'python -m unittest discover -s tests', 'timeout': 120}]}}

def example(): return json.loads(EXAMPLE.read_text(encoding='utf-8'))

def guide(idea='', project=''):
    """The text to hand to a chat model. `project` is only filled in when the owner wants to continue in an existing folder."""
    idea, project = str(idea or '').strip()[:20000], str(project or '').strip()
    start = (f'Het project bestaat al. Gebruik precies `"project": {{"source": {json.dumps(project, ensure_ascii=False)}, "preset": "…"}}` en laat `profile.scaffold` weg. Je kunt de bestanden niet zien: vraag de gebruiker om de mappenstructuur en package.json (of het vergelijkbare bestand) als je die nodig hebt om het profiel te kiezen.'
             if project else 'Het project begint met een lege map. Laat `project.source` weg en maak in `profile.scaffold.command` de eerste bestanden, zodat build en tests vanaf het begin slagen.')
    server = json.dumps(SERVER, ensure_ascii=False, indent=2)
    crit = '\n'.join(f'| `{a}` | {m} |' for a, _, m in CRITERIA); presets = '\n'.join(f'| `{k}` | {p["label"]} |' for k, p in pr.PRESETS.items())
    return f'''# Opdracht: schrijf een bootstrap voor Night Shift

Je schrijft één JSON-bestand: een bootstrap. Night Shift is een programma op de pc van de gebruiker. Het laat een lokaal AI-model urenlang zelfstandig aan een project werken, volgens het plan in de bootstrap. Jij schrijft dus het plan, niet de productcode.

## Wat de gebruiker wil
{idea or "[De gebruiker heeft nog geen idee ingevuld. Vraag eerst wat er gemaakt moet worden, voor wie, en wat aan het eind moet werken.]"}

## Zo werkt Night Shift
- Het werk is verdeeld in **sessies**, die één voor één worden uitgevoerd. Een sessie sluit pas als **alle** criteria slagen. Night Shift controleert dat zelf met build, tests en een echte browser.
- Het lokale model is kleiner dan jij. Het ziet per beurt het doel, de huidige sessie en een deel van de bestanden. Schrijf daarom concreet: bestandsnamen, id's, teksten, grenswaarden en foutgevallen. Vermijd "maak het mooi" of "voeg tests toe" zonder te zeggen wat er getest wordt.
- Alles draait in een Linux-container zonder beeldscherm. Er is geen toegang tot accounts, wachtwoorden of betaalde diensten.

## Zo ga je te werk
1. Is iets onduidelijk dat het plan echt verandert? Stel dan hoogstens drie korte vragen en wacht op antwoord. Anders lever je direct het bestand.
2. {start} Dit begin bevat geen productcode: alleen een bijna lege pagina of module en één test die slaagt. De sessies bouwen de rest.
3. Kies het eenvoudigste profiel dat past. Wijk er in `profile` alleen van af waar dat nodig is.
4. Schrijf `goal`: voor wie het is, wat iemand stap voor stap kan doen, vaste regels met getallen en voorbeelden, hoe het eruitziet, en wat er bewust niet in zit.
5. Maak 3 tot 8 sessies in een logische volgorde: eerst logica met tests, dan het uiterlijk, dan gedrag, dan afwerking. Elke sessie levert iets werkends op.
6. Geef elke sessie 3 tot 10 criteria, met minstens één meetbaar criterium. Een criterium mag alleen iets eisen dat het sessiedoel ook vraagt: dezelfde id's, paden en bestandsnamen. Zet rekenregels in een eigen bestand zonder scherm of server, zodat tests ze direct kunnen aanroepen.
7. Zet in de laatste sessie `"approval": true`. Night Shift wacht dan op het oordeel van de gebruiker.

## Velden
| Veld | Betekenis |
|---|---|
| `nsboot` | Altijd het getal `1`. Verplicht. |
| `name` | Naam in de lijst, hoogstens 120 tekens. Verplicht. |
| `description` | Korte uitleg voor de gebruiker. |
| `project` | `preset`: een profiel uit de tabel hieronder. `source`: alleen bij een bestaand project, het volledige pad. |
| `goal` | Het hele doel als tekst (Markdown mag). Verplicht, hoogstens 60.000 tekens. |
| `profile` | Alleen wat afwijkt van het profiel: `scaffold{{command,timeout}}`, `runtime{{image,env}}`, `deps{{kind,preinstall}}`, `build{{command,output,require}}`, `typecheck`, `tests[{{id,kind,command,timeout}}]`, `server{{start,port,ready,timeout}}`, `qa{{mode,output,routes,html_checks,crawl,viewports}}`, `http`, `services`, `env`. `qa.mode` is `static`, `server` of `none`. Een server luistert op 0.0.0.0. |
| `agent` | `hours` (0,1–72), `actions` per beurt (5–200, meestal 20–30), `cycles` (0 = geen limiet), `num_ctx` (meestal 65536), `park_cycles` (0–50: zet een sessie die alleen op smaak vastloopt na zoveel beurten opzij). `allow{{commands,network,packages,fetch}}`: true of false. |
| `sessions` | Lijst met `name`, `goal`, `criteria` (lijst met teksten) en optioneel `approval` (true), `files`, `context` en `max_lines` (zie hieronder). |
| `ideas` | Optionele varianten. Elk idee heeft een `name` en een of meer van `goal_append`, `sessions`, `agent`, `profile`. Een eigen `sessions` vervangt de hele lijst. |

Rekentijd als richtlijn: 2 uur voor iets kleins, 4–6 uur voor een app met een paar schermen, 10 uur voor een groot project.

## Bestanden per sessie (sterk aanbevolen)
Het lokale model zoekt anders veel: het leest bestanden in stukken om te vinden waar iets staat.
- `files`: de bestanden die deze sessie maakt of wijzigt, bijvoorbeeld `["src/path.mjs", "tests/path.test.mjs"]`. Een patroon mag ook, zoals `src/core/*.mjs` of `src/**` voor een hele map; hoogstens 200 regels.
- `context`: bestanden uit eerdere sessies die het model nodig heeft om dit werk te doen, bijvoorbeeld `["src/graph.mjs"]`. Night Shift geeft die elke beurt in de huidige versie mee. Noem alleen wat echt nodig is (hoogstens 12), en alleen bestanden die een eerdere sessie in `files` heeft of die het startbestand maakt.
- `max_lines`: de grens per codebestand, meestal 250 tot 300. Night Shift waarschuwt het model zodra een bestand groter wordt, zodat een groot scherm in modules wordt opgesplitst in plaats van één bestand van 600 regels.

## Profielen
| `preset` | Voor |
|---|---|
{presets}

## Criteria
Elk criterium is één regel tekst. Alleen deze vormen worden gemeten; de schrijfwijze moet exact kloppen:

| Vorm | Betekenis |
|---|---|
{crit}

Paden beginnen met `/` en hebben geen domein. Achter `qa`, `build` en `test` komt niets. Vrije tekst begint altijd met `model:`.

## Een API of server
Gebruik `python-web` of `node-app`. Zet de startopdracht in `profile.server`; de server luistert op 0.0.0.0, niet op 127.0.0.1. Controleer adressen met `http`-criteria, en invoer, fouten en opslag met tests. `qa.routes` is alleen voor pagina's. Voorbeeld zonder pakketten:

```json
{server}
```

## Dit gaat vaak mis
- Verwijzen naar losse bestanden. De gebruiker plakt alleen jouw tekst. Gebruik dus geen `goal_file`, `references` of `acceptance.source`.
- Het criterium `test` zonder test in `profile.tests`, of een eerste sessie die geen testbestand oplevert.
- Een testcommando dat niet in de container bestaat. Gebruik bij voorkeur de ingebouwde testrunner, zoals `node --test` of `python -m unittest`.
- Een `scaffold.command` van meer dan 4000 tekens. Dat wordt geweigerd.
- Regels in `scaffold.command` die niet goed zijn omgezet naar JSON. Een nieuwe regel is `\\n`, een aanhalingsteken `\\"` en een backslash `\\\\`.
- Wachtwoorden, sleutels, verzonnen klantgegevens, of een model of Codex-toestemming in het bestand. Dat regelt de gebruiker zelf in Night Shift.

## Een volledig, werkend voorbeeld
Neem de opbouw en het detailniveau over, niet de inhoud.

```json
{EXAMPLE.read_text(encoding="utf-8").strip()}
```

## Zo lever je het op
Geef één compleet JSON-object in één codeblok. Geen commentaar in de JSON, geen weggelaten delen en geen "...". Controleer eerst zelf: is het geldige JSON, heeft elk criterium een juiste vorm, en vraagt elk sessiedoel wat de criteria controleren? Zeg daarna in één zin wat de gebruiker doet: de tekst plakken in Night Shift bij **Bootstrap laden → Plakken**.
'''


# ---------------------------------------------------------------- reading what comes back
def _outside_strings(text, fix):
    """Apply `fix` only to the parts of a JSON text that are not inside a string."""
    return ''.join(p if i % 2 else fix(p) for i, p in enumerate(re.split(r'("(?:[^"\\]|\\.)*")', text, flags=re.S)))

def read_text(text):
    """(object, notes). Accepts an answer from a chat model as it is; raises ValueError with the place of the problem."""
    raw = str(text or '').strip().lstrip('﻿')
    if not raw: raise ValueError('Plak de JSON van een bootstrap.')
    if len(raw) > 2_000_000: raise ValueError('Bootstrap is te groot (max 2 MB).')
    try: data = json.loads(raw); notes = []
    except ValueError:
        begin = raw.find('{')
        if begin < 0: raise ValueError('Hier staat geen JSON in. Een bootstrap begint met { en eindigt met }.')
        blocks = [m.end() for m in re.finditer(r'```(?:json\w*)?[ \t]*\r?\n\s*(?=\{)', raw)]  # a code block is more likely the answer than a brace in the text before it
        if blocks: begin = next((b for b in blocks if re.match(r'\{\s*"nsboot"', raw[b:b + 200])), blocks[0])
        body = raw[begin:]; notes = []; dec = json.JSONDecoder(); data = None
        for cand, note in ((body, None), (_outside_strings(body, lambda p: re.sub(r',(\s*[}\]])', r'\1', p)), 'Komma te veel verwijderd.')):
            try: data, end = dec.raw_decode(cand)
            except ValueError as e: err = e if note is None else err; continue
            if raw[:begin].strip() or cand[end:].strip(): notes.append('Tekst rond de JSON overgeslagen.')
            if note: notes.append(note)
            break
        if data is None:
            depth = []; _outside_strings(body, lambda p: depth.append(p.count('{') + p.count('[') - p.count('}') - p.count(']')) or p)
            lines = body.split('\n'); cut = sum(depth) > 0 and err.lineno >= len(lines) - 1
            if cut: raise ValueError('De JSON is afgekapt: het einde ontbreekt. Vraag de LLM om het hele bestand opnieuw te geven.')
            line = lines[err.lineno - 1]; spot = line[max(0, err.colno - 40):err.colno + 30].strip(); nr = raw[:begin].count('\n') + err.lineno
            raise ValueError(f'Geen geldige JSON bij regel {nr}, rond: {spot}')
    if not isinstance(data, dict): raise ValueError('Een bootstrap is één JSON-object, dus tussen { en }.')
    return data, notes

def _advice(d, home=None):
    """Things that are allowed but usually not meant."""
    out = [f'Onbekend veld "{str(k)[:40]}" wordt genegeerd.' for k in d if k not in TOP and k != '_path']
    prof = d.get('profile') if isinstance(d.get('profile'), dict) else {}; out += [f'Onbekend veld "profile.{str(k)[:40]}" wordt genegeerd.' for k in prof if k not in PROFILE]
    src = (d.get('project') or {}).get('source')
    if src and not Path(src).is_dir(): out.append(f'De projectmap bestaat niet op deze pc: {src}')
    if not d.get('sessions'): out.append('Er staan geen sessies in. Night Shift heeft dan geen plan om af te werken.')
    for label, v in pr.variants(d):
        try: p = pr.resolve_profile((v.get('project') or {}).get('preset') or 'static-site', v.get('profile') or {})
        except ValueError: p = pr.deep_merge(pr.all_presets().get((v.get('project') or {}).get('preset')) or pr.PRESETS['static-site'], v.get('profile') or {})  # already reported as an error
        ss = v.get('sessions') or []; writes = any(s.get('acceptance') for s in ss); ids = {t['id'] for t in p.get('tests') or []}
        for k in ('html_checks', 'crawl'):
            if not isinstance((p.get('qa') or {}).get(k, True), bool): out.append(f'profile.qa.{k} hoort true of false te zijn.')
        if re.search(r'127\.0\.0\.1|localhost', str((p.get('server') or {}).get('start') or '')): out.append('profile.server.start luistert op 127.0.0.1. Gebruik 0.0.0.0, anders kan Night Shift de server niet bereiken.')
        made = set(); scaffold = str((p.get('scaffold') or {}).get('command') or '')
        for s in ss:
            where = f'Sessie "{str(s.get("name"))[:50]}"' + (f' ({label})' if label != 'Basis' else ''); crit = sess.parse_criteria(s.get('criteria') or []); kinds = {c['type'] for c in crit}
            out += _file_advice(where, s, crit, made, scaffold, src); made |= {_norm(f) for f in s.get('files') or [] if isinstance(f, str)}
            free = [c['text'] for c in crit if c['type'] == 'model' and not re.match(r'(?i)(model|review)\b', c['text'])]
            if free: out.append(f'{where}: "{free[0][:60]}" is geen meetbaar criterium. Een model beoordeelt het; zet er "model:" voor als dat zo bedoeld is.')
            if kinds and kinds <= {'model', 'look'}: out.append(f'{where} heeft geen enkel meetbaar criterium.')
            if 'tests' in kinds and not ids: out.append(f'{where} eist "test", maar profile.tests is leeg.')
            if 'coverage' in kinds and not any(re.search(r'cov', t['command']) for t in p.get('tests') or []): out.append(f'{where} eist testdekking, maar geen testcommando meet dat.')
            for c in crit:
                if c['type'] == 'check' and c['id'] == 'acceptance' and not p.get('acceptance'): out.append(f'{where} eist "acceptance", maar profile.acceptance ontbreekt.')
                elif c['type'] == 'check' and c['id'] not in ids | {'acceptance', 'build', 'typecheck', 'browser', 'http'}: out.append(f'{where}: controle "{c["id"]}" bestaat niet in profile.tests.')
            if 'http' in kinds and not p.get('server'): out.append(f'{where} controleert een server, maar profile.server ontbreekt.')
            if kinds & {'route', 'dom', 'look', 'design', 'visible', 'canvas', 'bytes'} and (p.get('qa') or {}).get('mode') == 'none': out.append(f'{where} heeft browsercriteria, maar qa.mode is "none".')
    if home and isinstance(d.get('mcp'), dict) and d['mcp']:
        import nightshift_mcp
        missing = [n for n in d['mcp'] if n not in nightshift_mcp.registry(home)]
        if missing: out.append('Deze MCP-servers staan niet op deze pc en moet je uitzetten of installeren: ' + ', '.join(missing))
    if any(((v.get('agent') or {}).get('models') or {}).get('escalation') == 'codex' for _, v in pr.variants(d)): out.append('Deze bootstrap vraagt om hulp van Codex. Geef daarvoor zelf toestemming in het formulier.')
    return list(dict.fromkeys(out))

def _norm(path): return str(path).replace('\\', '/').lstrip('./')

def _file_advice(where, s, crit, made, scaffold, src):
    """files / context / max_lines: context nobody makes, and file criteria outside the session's own files."""
    import nightshift_codeindex as ci
    out = []; files = [_norm(f) for f in s.get('files') or [] if isinstance(f, str)]
    for rel in s.get('context') or []:
        if not isinstance(rel, str): continue
        r = _norm(rel)
        if ci.matches(r, list(made) + files) or r in scaffold or (src and (Path(src) / r).is_file()): continue
        out.append(f'{where}: context "{r}" wordt door geen eerdere sessie (files), het startbestand of de projectmap gemaakt. Het model krijgt dan "bestaat nog niet".')
    if files:
        for c in crit:
            if c['type'] == 'file' and not ci.matches(c.get('path') or '', files): out.append(f'{where}: criterium "{c["text"][:60]}" noemt een bestand dat niet in files staat.')
    return out

def _loose_files(d):
    """Files a pasted text cannot bring along."""
    out = []; gone = lambda x: isinstance(x, str) and x and not (re.match(r'^([A-Za-z]:[\\/]|/)', x) and Path(x).exists())
    if d.get('goal_file') and not d.get('goal') and gone(d['goal_file']): out.append(f'goal_file "{d["goal_file"]}" zit niet in de geplakte tekst. Zet het doel zelf in "goal".')
    acc = (d.get('profile') or {}).get('acceptance') if isinstance(d.get('profile'), dict) else None
    if isinstance(acc, dict) and gone(acc.get('source')): out.append(f'acceptance.source "{acc["source"]}" zit niet in de geplakte tekst. Importeer het bestand, of laat dit veld weg.')
    for g in [d] + [i for i in d.get('ideas') or [] if isinstance(i, dict)]:
        for s in g.get('sessions') or []:
            for r in (s.get('references') or []) if isinstance(s, dict) else []:
                if isinstance(r, dict) and gone(r.get('source')): out.append(f'Referentieafbeelding "{r["source"]}" zit niet in de geplakte tekst. Importeer het bestand, of laat "references" weg.')
    return list(dict.fromkeys(out))

def summary(b):
    """What the list and the preview show about a valid bootstrap."""
    a = b.get('agent') or {}
    return {'variants': [l for l, _ in pr.variants(b)], 'hours': a.get('hours', pr.AGENT_DEFAULTS['hours']), 'preset': (b.get('project') or {}).get('preset') or 'static-site', 'codex': (a.get('models') or {}).get('escalation') == 'codex',
            'steps': [{'name': str(s.get('name') or ''), 'criteria': len(sess.parse_criteria(s.get('criteria') or [])), 'approval': bool(s.get('approval'))} for s in b.get('sessions') or []]}

def check(text, home=None):
    """Judge pasted text without saving anything."""
    try: d, notes = read_text(text)
    except ValueError as e: return {'ok': False, 'errors': [str(e)], 'warnings': [], 'notes': []}
    try: errs = pr.validate_bootstrap(dict(d, goal=d.get('goal') or ('x' if d.get('goal_file') else ''))) + _loose_files(d)
    except (AttributeError, TypeError, KeyError): errs = ['De opbouw klopt niet: sessions en ideas zijn lijsten met objecten, en project, profile en agent zijn objecten.']
    if errs:
        try: more = _advice(d, home)  # everything at once saves the owner a round with the chat model
        except (AttributeError, TypeError, KeyError, ValueError): more = []
        return {'ok': False, 'errors': list(dict.fromkeys(errs))[:30], 'warnings': more, 'notes': notes, 'name': str(d.get('name') or '')}
    return {'ok': True, 'errors': [], 'warnings': _advice(d, home), 'notes': notes, 'name': d['name'], 'description': str(d.get('description') or '')[:600], **summary(d)}
