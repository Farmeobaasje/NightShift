"""Side sessions from the chat: the owner writes a wish, Codex (read-only) turns it into a session for the run, and the chat follows it.

- Codex answers in a fixed shape. It changes nothing itself: the session is validated here and added to sessions.json.
- The wish is newer than the plan. Codex names the older criteria that contradict it (`replaces`); the worker drops those from then on.
- A locked acceptance test is the owner's. Codex may propose an exact replacement, but the session only starts after the owner agrees.
- `tick` posts progress. Facts come from the run's own files; when the session ends, Codex looks at the result and reports."""
from __future__ import annotations
import json, re, shutil, threading, uuid
from datetime import datetime
from pathlib import Path

import nightshift_chat as nc
import nightshift_feedback as fb
import nightshift_sessions as sess

LIVE = ('RUNNING', 'STARTING')
_lock = threading.RLock()


def _json(path, default=None):
    d = nc._json(path, default); return default if d is None else d

def _plain(v, n): return ' '.join(str(v or '').replace('\x00', '').split())[:n]

def _states(run): return (_json(Path(run) / 'sessions-state.json', {}) or {}).get('sessions') or {}

def plan(run):
    """What the run still holds the project to: every session with its criteria."""
    run = Path(run); states = _states(run)
    return [dict(id=d.get('id'), name=d.get('name'), status=(states.get(d.get('id')) or {}).get('status', 'pending'), goal=str(d.get('goal') or '')[:900], criteria=d.get('criteria') or [])
            for d in _json(run / 'sessions.json', []) if isinstance(d, dict)]

def prompt(run, wish, image_name=None, error=''):
    import nightshift as nsw
    run = Path(run); cfg = _json(run / 'config.json', {}) or {}; code = nsw.project_workdir(run, cfg); acc = (_json(run / 'state.json', {}) or {}).get('acceptance') or {}
    talk = [r for r in fb.chat(run, 30) if r.get('role') in ('owner', 'codex')][-9:]
    history = '\n'.join(f'{"EIGENAAR" if r["role"] == "owner" else "CODEX"}: {str(r.get("text", ""))[:600]}' for r in talk[:-1])
    return f"""Je werkt mee in de chat van Night Shift: een lokaal model bouwt aan een softwareproject, in sessies met controleerbare doelen.
De eigenaar wil een wens als EIGEN SESSIE aan de run toevoegen. Jij stelt die sessie op. Je mag ALLEEN LEZEN: wijzig niets en start niets.

WAAR ALLES STAAT
- Runmap (huidige map): {run} (sessions.json, state.json, nightshift.log, qa-runs/ met screenshots)
- Projectcode: {code}
- Vergrendelde acceptatietests: {(run / 'acceptance-locked' / acc['dir']) if acc.get('dir') else 'geen'}

EERDER IN DIT GESPREK
{history or '(nog niets)'}

WENS VAN DE EIGENAAR
{wish}{chr(10) + '(Met een afbeelding erbij: ' + image_name + '. Bij "dit" of "hier" gaat het om wat daarop staat.)' if image_name else ''}

HET HUIDIGE PLAN (id, stand, doelen)
{json.dumps(plan(run), ensure_ascii=False, indent=1)[:24000]}

ZO MAAK JE DE SESSIE
1. Zoek in de code precies op waar de wens over gaat: bestanden, secties, selectors. Verzin niets.
2. "goal": opdracht aan het bouwende model, in het Nederlands, hooguit 1800 tekens. Noem de bestanden en selectors, wat weg, anders of nieuw moet zijn, wat moet blijven, en welke ongebruikte code mee weg mag.
3. "criteria": 3 tot 9 regels die bewijzen dat DEZE wens klaar is. Begin met qa{', acceptance' if acc.get('dir') else ''}. Controleer het resultaat, niet de werkwijze. Bij verwijderen horen notcontains-regels. Voeg bij iets zichtbaars één look-regel toe met een vraag die met ja te beantwoorden is.
4. De wens is nieuwer dan het plan. Noem in "replaces" elk doel uit het plan dat ermee in strijd is: sessie-id en de criteriumregel letterlijk. Noem geen doelen die gewoon kunnen blijven gelden.
5. Lees de vergrendelde acceptatietests. Kan een test na deze wens niet meer slagen, stel dan in "test_changes" de kleinst mogelijke vervanging voor: "find" is tekst die letterlijk en precies één keer in dat bestand staat, "replace" is de nieuwe tekst. Verzwak niets wat los staat van de wens. De eigenaar beslist daarover.
6. Is de wens zo onduidelijk dat je iets zou moeten verzinnen, vul dan alleen "question" in.

SOORTEN CRITERIA (gebruik geen andere vormen)
{sess.HELP}

ANTWOORD met precies één geldig JSON-object in een ```json-blok:
{{"reply": "reactie aan de eigenaar in het Nederlands, 2 tot 5 korte zinnen: wat je gaat laten doen, wat je in de code zag en wat je niet zeker weet",
 "question": null,
 "session": {{"name": "korte naam", "goal": "...", "criteria": ["qa", "..."]}},
 "image_is_example": false,
 "replaces": [{{"session": "id", "criterion": "letterlijke regel"}}],
 "test_changes": [{{"file": "pad binnen de map met vergrendelde tests", "find": "...", "replace": "...", "why": "één zin"}}]}}
"image_is_example" is alleen true als het resultaat op de meegestuurde afbeelding moet gaan lijken.
{chr(10) + 'JE VORIGE VOORSTEL KON NIET: ' + error + chr(10) + 'Herstel dat en geef het hele JSON-object opnieuw.' if error else ''}"""

def read_draft(run, text):
    """(draft, problem). Only the fixed shape gets through; everything is checked against the real plan and the real locked tests."""
    from nightshift_workorder import loads
    data = None
    for b in re.findall(r'(?s)```(?:json)?\s*(\{.*\})\s*```', text or '') + re.findall(r'(?s)\{.*\}', text or ''):
        try: data = loads(b)
        except ValueError: continue
        if isinstance(data, dict): break
        data = None
    if data is None: return None, 'het antwoord bevat geen geldig JSON-object'
    out = {'reply': str(data.get('reply') or '').strip()[:3000]}
    if str(data.get('question') or '').strip(): return dict(out, question=str(data['question']).strip()[:1500]), ''
    rows = lambda k: [x for x in data.get(k) if isinstance(x, dict)] if isinstance(data.get(k), list) else []
    s = data.get('session') if isinstance(data.get('session'), dict) else {}
    crit = [_plain(c, 500) for c in (s.get('criteria') if isinstance(s.get('criteria'), list) else []) if isinstance(c, str) and c.strip()][:12]
    if not any(c.lower() == 'qa' for c in crit): crit.insert(0, 'qa')
    d = {'id': sess.new_id(), 'name': _plain(s.get('name'), 120), 'goal': str(s.get('goal') or '').strip()[:6000], 'criteria': crit, 'side': True}
    errs = sess.validate_session(d) + ([] if d['goal'] else ['sessiedoel ontbreekt']) + ([] if len(crit) > 1 else ['er is geen doel dat de wens zelf controleert'])
    known = {p['id']: p['criteria'] for p in plan(run)}; replaces = []
    for r in rows('replaces'):
        line = str(r.get('criterion') or '').strip()
        if line in known.get(r.get('session'), []): replaces.append({'session': r['session'], 'criterion': line})
        else: errs.append(f'replaces: "{line[:80]}" staat niet letterlijk in sessie {_plain(r.get("session"), 20)}')
    acc = (_json(Path(run) / 'state.json', {}) or {}).get('acceptance') or {}; changes = []
    for t in rows('test_changes'):
        name = str(t.get('file') or '').replace('\\', '/')
        rel = next((h for h in acc.get('hashes') or {} if name and (h == name or h == f'{acc.get("dir")}/{name}' or name.endswith('/' + h))), None)
        if not rel: errs.append(f'test_changes: {name[:80]} is geen vergrendelde test'); continue
        find, new = str(t.get('find') or ''), str(t.get('replace') or '')
        body = (Path(run) / 'acceptance-locked' / rel).read_text(encoding='utf-8').replace('\r\n', '\n')
        if len(find.strip()) < 8 or find == new or max(len(find), len(new)) > 6000 or body.count(find) != 1: errs.append(f'test_changes: "find" moet precies één keer in {rel} staan'); continue
        changes.append({'file': rel, 'find': find, 'replace': new, 'why': _plain(t.get('why'), 300)})
    if errs: return None, '; '.join(errs)[:1500]
    return dict(out, session=dict(d, replaces=replaces[:20], test_changes=changes[:8]), example=data.get('image_is_example') is True), ''


# ---------- drafting ----------
def draft_path(run, key): return Path(run) / 'feedback' / 'side' / f'{key}.json'

def add(control, run, draft):
    """Put the session right after the one that is running and tell the chat."""
    run = Path(run); d = dict(draft['session']); img = draft.get('image')
    if draft.get('example') and img and Path(img).is_file():
        rel = Path('references') / d['id'] / ('1-' + re.sub(r'[^A-Za-z0-9._-]', '-', Path(img).name)[-60:]); (run / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(img, run / rel); d['references'] = [{'path': rel.as_posix(), 'name': 'Voorbeeld van de eigenaar'}]
    control.add_side_session(run.name, d)
    if draft.get('feedback'):
        try: fb.close(run, draft['feedback'], 'owner', f'verplaatst naar sessie {d["name"]}')
        except (ValueError, OSError): pass
    live = (_json(run / 'state.json', {}) or {}).get('status') in LIVE
    text = f'“{d["name"]}” is toegevoegd en komt direct na de huidige sessie.' + (f' {draft["feedback"]} is hiermee uit het feedbackgeheugen.' if draft.get('feedback') else '')
    if d.get('replaces'): text += '\nVanaf die sessie vervallen deze eerdere doelen, omdat ze in strijd zijn met je wens:\n' + '\n'.join(f'- {r["criterion"][:160]}' for r in d['replaces'])
    if not live: text += '\nDe run staat stil. De sessie komt aan de beurt zodra je verdergaat met deze run.'
    fb.chat_add(run, 'nightshift', text, side_done=draft['id']); return d['id']

class SideDraft(nc.CodexQuestion):
    """Codex drafts one session in the background; its reaction goes into the chat."""

    def __init__(self, control, run, wish, image=None, feedback=None):
        super().__init__(run, wish, image); self.control = control; self.feedback = feedback; self.draft = None

    def _ask(self):
        error = ''
        for _attempt in (1, 2):
            answer, failure = self.call(prompt(self.run, self.question, Path(self.image).name if self.image else None, error), 'sessie')
            if failure: return failure, {'failed': True}
            self.draft, error = read_draft(self.run, answer)
            if self.draft or self.cancelled: break
        d = self.draft
        if not d: return f'Ik kreeg er geen bruikbare sessie van: {error}. Omschrijf je wens iets preciezer en probeer het opnieuw.', {'failed': True}
        if d.get('question'): return '\n\n'.join(x for x in (d['reply'], d['question']) if x), {}
        s = d['session']; d.update(id=uuid.uuid4().hex[:10], image=str(self.image) if self.image else None, feedback=self.feedback, waiting=bool(s['test_changes']))
        fb.save(draft_path(self.run, d['id']), d)
        card = {'id': d['id'], 'session': s['id'], 'name': s['name'], 'goal': s['goal'], 'criteria': s['criteria'], 'waiting': d['waiting'], 'tests': s['test_changes']}
        return d['reply'] or f'Ik heb de sessie “{s["name"]}” opgesteld.', {'side': card}

    def after(self):
        if self.cancelled or not self.draft or not self.draft.get('session') or self.draft['waiting']: return
        try: add(self.control, self.run, self.draft)
        except Exception as e: fb.chat_add(self.run, 'nightshift', f'De sessie kon niet worden toegevoegd: {e}', failed=True, side_done=self.draft['id'])

def ask(control, run, text, image=None, feedback=None):
    """Start drafting. `feedback` (F2) turns an existing feedback point, with its image, into a session."""
    run = Path(run); text = (text or '').strip(); control.can_add(run.name); item = None
    if feedback:
        item = fb.find(run, feedback)
        if not item or item['closed']: raise ValueError(f'Feedback {feedback} staat niet meer open.')
        text = item['text']; rel = (item.get('images') or [{}])[0].get('path'); image = str(run / rel) if rel else None
    if len(text) < 3: raise ValueError('Beschrijf wat er moet gebeuren.')
    if len(text) > 4000: raise ValueError('Gebruik hooguit 4000 tekens.')
    kept = Path(image) if image else None
    if kept and not item:
        if not fb._valid_image(kept): raise ValueError('Gebruik een PNG- of JPEG-afbeelding tot 10 MiB.')
        kept = run / 'feedback' / 'chat-images' / (datetime.now().strftime('%Y%m%d-%H%M%S-') + kept.name); kept.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(image, kept)
    fb.chat_add(run, 'owner', f'{fb.label(item)} als sessie toevoegen: {text}' if item else text, kind='side', **({'image': str(kept)} if kept else {}))
    return SideDraft(control, run, text, kept, fb.label(item) if item else None).start()

def decide(control, run, key, yes):
    """The owner's answer to a proposed change of a locked test."""
    if not re.fullmatch(r'[0-9a-f]{10}', str(key or '')): raise ValueError('Onbekend voorstel.')
    with _lock:
        p = draft_path(run, key); d = _json(p)
        if not d or not d.get('waiting'): raise ValueError('Dit voorstel is al afgehandeld.')
        sid = None
        if yes: d['session']['test_changes_ok'] = True; sid = add(control, run, d)
        else: fb.chat_add(run, 'nightshift', f'“{d["session"]["name"]}” is niet toegevoegd.', side_done=key)
        d['waiting'] = False; fb.save(p, d); return sid


# ---------- progress ----------
def report_prompt(run, d, st, done, shot):
    import nightshift as nsw
    run = Path(run); rows = '\n'.join(f'- {"GEHAALD" if r.get("ok") is True else "OPEN"}: {str(r.get("text"))[:200]} ({str(r.get("evidence") or "")[:200]})' for r in st.get('results') or [])
    return f"""Je werkt mee in de chat van Night Shift. Je stelde eerder een sessie op voor de eigenaar; die is nu {"afgerond" if done else "geparkeerd omdat niet alles lukte"}. Meld kort het resultaat. Je mag ALLEEN LEZEN.
Runmap (huidige map): {run}. Projectcode: {nsw.project_workdir(run, _json(run / 'config.json', {}) or {})}
SESSIE: {d.get('name')}
OPDRACHT: {str(d.get('goal'))[:3000]}
GEMETEN DOOR DE CONTROLE:
{rows or '(geen uitslagen)'}
{"Meegestuurd: de nieuwste screenshot van de bovenkant van de pagina." if shot else ""}
Kijk zelf in de code (git log en git diff mogen) of de wens echt is uitgevoerd. Antwoord in het Nederlands in 2 tot 5 korte zinnen, zonder inleiding en zonder opsommingstekens: wat er veranderd is, of het klopt met de wens, en wat nog niet goed of niet gecontroleerd is. Zie je iets mis, zeg dat eerlijk."""

def screenshot(run, d):
    """The newest desktop screenshot of the page this session is about."""
    pages = [c['path'] for c in sess.parse_criteria(d.get('criteria') or []) if c['type'] in ('look', 'visible', 'dom', 'design', 'route')]
    folders = sorted((Path(run) / 'qa-runs').glob('[0-9][0-9][0-9]/output/screenshots'))
    if not pages or not folders: return None
    slug = pages[0].strip('/').replace('/', '-'); tail = f'--{slug}--desktop.png' if slug else '---desktop.png'
    return next((p for p in sorted(folders[-1].glob('*.png')) if p.name[2:] == tail), None)

def finish(run, d, st, done):
    """Runs in its own thread: the facts always, Codex' view when the owner allows Codex."""
    run = Path(run); extra = {}; shot = screenshot(run, d) if done else None
    if shot:
        keep = run / 'feedback' / 'chat-images' / f'sessie-{d["id"]}.png'; keep.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(shot, keep); extra['image'] = str(keep)
    n, total = st.get('passed') or 0, st.get('total') or len(d.get('criteria') or []); name = f'“{d.get("name")}”'
    if done: fact = f'{name} is klaar: {n} van {total} doelen gehaald na {st.get("cycles") or 0} cycli.'
    elif st.get('retried'): fact = f'{name} is ook na de tweede poging niet af: {n} van {total} doelen.'
    else: fact = f'{name} is geparkeerd bij {n} van {total} doelen. Deze sessie komt na de andere nog één keer terug.'
    open_ = [str(r.get('text'))[:160] for r in st.get('results') or [] if r.get('ok') is not True]
    fb.chat_add(run, 'nightshift', fact + ('\nNog open:\n' + '\n'.join('- ' + x for x in open_[:6]) if open_ else ''), **extra)
    if not ((_json(run / 'config.json', {}) or {}).get('codex') or {}).get('enabled'): return
    q = nc.CodexQuestion(run, '', shot)
    try: text, failure = q.call(report_prompt(run, d, st, done, shot), 'resultaat')
    except Exception as e: text, failure = '', f'Codex kon het resultaat niet bekijken: {e}'
    fb.chat_add(run, 'codex', failure or text, seconds=q.seconds(), **({'failed': True} if failure else {}))

def tick(run):
    """Compare the side sessions with what the chat already told. Called every few seconds by the service; survives a restart."""
    run = Path(run); defs = [d for d in _json(run / 'sessions.json', []) if isinstance(d, dict)]
    if not any(d.get('side') for d in defs): return
    with _lock:
        path = run / 'feedback' / 'side' / 'stand.json'; seen = _json(path, {}) or {}; before = json.dumps(seen, sort_keys=True)
        states = _states(run); live = (_json(run / 'state.json', {}) or {}).get('status') in LIVE; ended = []
        for n, d in enumerate(defs, 1):
            if not d.get('side'): continue
            st = states.get(d['id']) or {}; new = {'status': st.get('status', 'pending'), 'cycles': st.get('cycles') or 0, 'live': live}
            old = seen.get(d['id']) or {'status': 'pending', 'cycles': 0, 'live': live}; name = f'“{d.get("name")}”'; seen[d['id']] = new
            if new['status'] in ('done', 'parked'):
                if old['status'] != new['status']: ended.append((d, st, new['status'] == 'done'))
                continue
            if new['status'] == 'active':
                if old['status'] != 'active': fb.chat_add(run, 'nightshift', f'Ik begin {"opnieuw " if old["status"] == "parked" else ""}aan {name} (sessie {n} van {len(defs)}).')
                if new['cycles'] > old['cycles']:
                    open_ = [str(r.get('text'))[:120] for r in st.get('results') or [] if r.get('ok') is not True]
                    fb.chat_add(run, 'nightshift', f'{name}: {st.get("passed") or 0} van {st.get("total") or len(d.get("criteria") or [])} doelen gehaald na {new["cycles"]} {"cyclus" if new["cycles"] == 1 else "cycli"}.' + (f' Nog open: {"; ".join(open_[:3])}' + (f' en {len(open_) - 3} andere.' if len(open_) > 3 else '.') if open_ else ''))
            if old['live'] and not live: fb.chat_add(run, 'nightshift', f'De run is gestopt; {name} is nog niet klaar en gaat verder zodra je de run hervat.')
        for sid in set(seen) - {d.get('id') for d in defs}: seen.pop(sid)
        if json.dumps(seen, sort_keys=True) != before: fb.save(path, seen)
    for args in ended: threading.Thread(target=finish, args=(run, *args), daemon=True).start()
