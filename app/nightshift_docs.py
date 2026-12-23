"""Project documentation in <project>/.nightshift, written by Codex (read-only advisor) and read by the local model.

Layout (all Markdown, small on purpose: the local model reads a digest instead of exploring the whole project):
  .nightshift/PROJECT-DOCS.md            how the project is built (stack, structure, components, data, how to run)
  .nightshift/PROJECT-BRIEF.md           the facts: who, audience, tone, real content, do-nots (owner edits; Codex drafts)
  .nightshift/SESSIONS.md                index: one short entry per finished session
  .nightshift/sessions/NN-slug/DESIGN-BRIEF.md   Codex creative-director brief at the start of a visual session
  .nightshift/sessions/NN-slug/PROGRESS.md       Codex progress notes, refreshed during the session
  .nightshift/sessions/NN-slug/SUMMARY.md        Codex summary at the end of the session
  .nightshift/library/                   proven building blocks (copied from the Night Shift library) + LIBRARY.md index

Codex never edits the project here: it answers in text and the controller writes only the whitelisted files below.
When Codex is unavailable, the controller writes a plain factual fallback so the documentation never goes missing.
"""
import json, os, re, shutil, subprocess, time
from datetime import datetime
from pathlib import Path

DOCS = '.nightshift'
LIB_EXT = ('.md', '.html', '.css', '.js', '.mjs')
LIB_MAX_FILE = 64 * 1024
BRIEF_MARK = '<!-- nightshift:template -->'
DIGEST_LIMITS = {'PROJECT-BRIEF.md': 3500, 'PROJECT-DOCS.md': 5000, 'SESSIONS.md': 2500, 'DESIGN-BRIEF.md': 5000, 'PROGRESS.md': 2500, 'LIBRARY.md': 1800}

BRIEF_TEMPLATE = BRIEF_MARK + """
# Projectbrief — de feiten

Night Shift en Codex gebruiken alleen wat hier en in de projectbestanden staat. Ontbreekt iets, dan schrijven ze
`[TODO eigenaar]` in plaats van iets te verzinnen. Vul aan en verwijder de regel hierboven als je klaar bent.

## Wie en wat
- Naam / merk: [TODO eigenaar]
- In één zin wat je doet: [TODO eigenaar]

## Doelgroep en doel van de site
- [TODO eigenaar]

## Toon en stijl
- Toon (bijv. speels, zakelijk, technisch): [TODO eigenaar]
- Kleuren / lettertypes / voorbeelden die je mooi vindt: [TODO eigenaar]

## Echte inhoud (projecten, teksten, cijfers, links)
- [TODO eigenaar]

## Niet doen
- Geen verzonnen klanten, reviews, cijfers of prijzen.
"""


def root(project):
    return Path(project) / DOCS


def slug(text):
    s = re.sub(r'[^a-z0-9]+', '-', str(text or '').lower()).strip('-')
    return (s or 'sessie')[:40]


def session_dir(project, number, name):
    return root(project) / 'sessions' / f'{int(number):02d}-{slug(name)}'


def read(path, limit=None):
    try: t = Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError: return ''
    return t if limit is None else (t if len(t) <= limit else t[:limit] + '\n[… afgekort; lees het bestand voor de rest]')


def write(path, text):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp'); tmp.write_text(text.rstrip() + '\n', encoding='utf-8'); os.replace(tmp, path)


def has_docs(project):
    return (root(project) / 'PROJECT-DOCS.md').is_file()


def ensure_brief(project):
    p = root(project) / 'PROJECT-BRIEF.md'
    if not p.is_file(): write(p, BRIEF_TEMPLATE)
    return p


def brief_is_template(project):
    return BRIEF_MARK in read(root(project) / 'PROJECT-BRIEF.md')


# ---------- building-block library ----------
def library_home():
    import nightshift_paths
    return nightshift_paths.home() / 'blocks'


def sync_library(project, source=None):
    """Copy the Night Shift library into the project (.nightshift/library) and write LIBRARY.md. Returns the number of blocks."""
    src = Path(source or library_home()); dst = root(project) / 'library'
    if not src.is_dir(): return 0
    rows = []; n = 0
    for f in sorted(src.rglob('*')):
        if not f.is_file() or f.suffix.lower() not in LIB_EXT or f.stat().st_size > LIB_MAX_FILE or f.name.upper() == 'LIBRARY.MD': continue
        rel = f.relative_to(src).as_posix(); target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(f, target); n += 1
        first = next((l.strip().lstrip('/#*-<!> ').strip() for l in read(f).splitlines() if l.strip()), '')
        first = re.sub(r'\s*(-->|\*/)\s*$', '', first)
        rows.append(f'- `.nightshift/library/{rel}` — {first[:140]}')
        if n >= 60: break
    write(root(project) / 'LIBRARY.md', '# Bouwstenen\n\nBewezen voorbeelden. Lees er één met read als hij past bij je taak, en pas hem aan op dit project '
          '(namen, kleuren, inhoud uit PROJECT-BRIEF). Kopieer nooit blind; houd prefers-reduced-motion en toegankelijkheid intact.\n\n' + '\n'.join(rows))
    return n


# ---------- what the local model reads ----------
def digest(project, number=None, name=None):
    """Compact documentation block for the session prompt (a few thousand tokens instead of exploring the project)."""
    r = root(project); parts = []
    def add(title, path, key):
        t = read(path, DIGEST_LIMITS[key]).strip()
        if t: parts.append(f'--- {title} ({path.relative_to(Path(project)).as_posix()}) ---\n{t}')
    add('PROJECT DOCUMENTATION', r / 'PROJECT-DOCS.md', 'PROJECT-DOCS.md')
    if brief_is_template(project):
        parts.append('--- PROJECT BRIEF --- still the empty template: use only facts from the project files and from this documentation; write [TODO eigenaar] for missing facts, never invent names, clients, numbers or quotes.')
    else: add('PROJECT BRIEF (facts from the owner; leading)', r / 'PROJECT-BRIEF.md', 'PROJECT-BRIEF.md')
    s = read(r / 'SESSIONS.md')
    if s.strip():
        entries = s.split('\n## ')
        tail = '\n## '.join(entries[-6:]) if len(entries) > 6 else s
        parts.append('--- EARLIER SESSIONS (.nightshift/SESSIONS.md, latest) ---\n' + tail[-DIGEST_LIMITS['SESSIONS.md']:])
    if number and name:
        d = session_dir(project, number, name)
        add('DESIGN BRIEF FOR THIS SESSION (by Codex; follow it unless the criteria say otherwise)', d / 'DESIGN-BRIEF.md', 'DESIGN-BRIEF.md')
        add('PROGRESS NOTES FOR THIS SESSION (by Codex)', d / 'PROGRESS.md', 'PROGRESS.md')
    add('BUILDING BLOCKS', r / 'LIBRARY.md', 'LIBRARY.md')
    if not parts: return ''
    return ('PROJECT KNOWLEDGE (.nightshift — read this first instead of re-exploring; it is kept up to date by Codex and is read-only for you):\n'
            + '\n\n'.join(parts))


# ---------- Codex prompts ----------
RULES = ('Rules: you are a read-only documentation writer and creative director for "Night Shift", a local coding agent. Do not edit files. '
         'Write only what you can see in the project files, screenshots and evidence given; mark unknown facts as [TODO eigenaar]. '
         'Never invent client names, quotes, numbers or prices. Be concrete (file paths, component names, CSS variables), short and skimmable. '
         'Write in Dutch. Return ONLY the requested files, each starting with a line exactly like:  === FILE: NAME.md ===')


def init_prompt(goal):
    return '\n'.join([RULES, '',
        'TASK: this project has no Night Shift documentation yet. Explore the project (read-only) and write two files:',
        '1. PROJECT-DOCS.md (max ~600 words): stack and how to build/test/run; folder structure with the role of each important file;',
        '   pages/routes; components and where styles live (design tokens, CSS variables); data sources (JSON, content files); conventions; known problems.',
        '2. PROJECT-BRIEF.md (max ~300 words): the facts about the owner and the product that are ACTUALLY in the files (texts, data, README),',
        '   under the headings Wie en wat / Doelgroep en doel / Toon en stijl / Echte inhoud / Niet doen. Use [TODO eigenaar] for everything not found.',
        '', 'OWNER GOAL (context):', (goal or '')[:6000]])


def design_prompt(session, criteria_lines, goal, docs_text):
    return '\n'.join([RULES, '',
        f'TASK: you are the creative director for the next session "{session.get("name")}". Write DESIGN-BRIEF.md (max ~700 words) that the local model will build exactly.',
        'Make it RICHER than the current screenshots, but only with what this stack can build and with real content from the brief/data.',
        'Sections: Doel van de sessie (1-2 zinnen) / Indeling per sectie (wat staat waar, in welke volgorde, op desktop en mobiel) /',
        'Componenten en interacties (hover, focus, scroll, animaties; altijd met prefers-reduced-motion) / Visueel systeem (kleuren, typografie, ruimte, CSS-variabelen) /',
        'Inhoud en bronnen (welk bestand levert welke tekst/beeld; ontbrekend = [TODO eigenaar]) / Bouwstenen (welke .nightshift/library-bestanden passen) /',
        'Rijkheid-checklist (5-8 controleerbare punten, bijv. "hero heeft 3 lagen diepte", "elke projectkaart heeft beeld, titel, tags") / Buiten scope.',
        'Attached images: owner references (inspiration, do not copy text or logos) and the latest real QA screenshots.',
        '', 'SESSION GOAL:', str(session.get('goal') or '')[:5000], '', 'ACCEPTANCE CRITERIA:', '\n'.join(criteria_lines)[:4000],
        '', 'CURRENT PROJECT KNOWLEDGE:', docs_text[:9000], '', 'OWNER GOAL (context):', (goal or '')[:4000]])


def progress_prompt(session, evidence, docs_text):
    return '\n'.join([RULES, '',
        f'TASK: update PROGRESS.md (max ~350 words) for the running session "{session.get("name")}" from the evidence below.',
        'Sections: Gedaan (alleen wat de bewijzen tonen) / Nog open (falende criteria, met de echte foutregel) / Beslissingen / Volgende stap (1-3 concrete acties met bestandspaden) / Risico\'s.',
        'The local model reads this at its next cycle; keep it factual and actionable.',
        '', 'EVIDENCE:', evidence[:12000], '', 'CURRENT PROJECT KNOWLEDGE:', docs_text[:6000]])


def final_prompt(session, evidence, docs_text):
    return '\n'.join([RULES, '',
        f'TASK: the session "{session.get("name")}" just ended. Write two files:',
        '1. SUMMARY.md (max ~400 words): first line one sentence result; then Opgeleverd / Bewijs (criteria, QA, screenshots) / Niet gehaald of bewust gelaten / Beslissingen / Aanwijzingen voor volgende sessies.',
        '2. PROJECT-DOCS.md: the full, updated project documentation (max ~700 words) reflecting the files as they are NOW (keep the same structure; update changed parts).',
        '', 'EVIDENCE:', evidence[:14000], '', 'CURRENT PROJECT KNOWLEDGE:', docs_text[:7000]])


def parse_files(text, allowed):
    """Split a Codex answer into {name: content} for whitelisted names only."""
    out = {}; cur = None; buf = []
    for line in (text or '').splitlines():
        m = re.match(r'^\s*=+\s*FILE:\s*([A-Za-z0-9_.-]+)\s*=+\s*$', line)
        if m:
            if cur: out[cur] = '\n'.join(buf).strip()
            cur = m.group(1) if m.group(1) in allowed else None; buf = []
        elif cur: buf.append(line)
    if cur: out[cur] = '\n'.join(buf).strip()
    if not out and len(allowed) == 1 and (text or '').strip(): out[next(iter(allowed))] = text.strip()
    return {k: v for k, v in out.items() if len(v) >= 40}


def kill_tree(proc):
    """End a Codex call that we started, including the programs behind its npm shim."""
    if os.name == 'nt': subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.poll() is None: proc.kill()

SUMMARY_SETTLE = 60  # seconds the final answer file must stay unchanged before a still-running Codex is ended


class SummaryWatch:
    """Codex writes its final answer (-o file) when its turn ends. 16-12: twice the answer was there (04:07, 08:16)
    but a command it had started (vite preview, a PowerShell write) never returned, and Night Shift waited until the 20-minute
    limit, then counted the finished repair as failed. A new, non-empty answer file that stays unchanged for `settle` seconds
    means the work is done."""
    def __init__(self, path, previous, settle=None):
        self.path = Path(path); self.previous = previous; self.settle = SUMMARY_SETTLE if settle is None else settle; self.stamp = None; self.since = None
    def settled(self, now=None):
        import nightshift_codex_models as cm
        now = time.monotonic() if now is None else now
        stamp = cm.output_stamp(self.path)
        if stamp is None or stamp == self.previous or not stamp[1]: self.stamp = None; return False
        if stamp != self.stamp: self.stamp, self.since = stamp, now; return False
        return now - self.since >= self.settle


def run_access(out_file):
    """The owner's access choice ("Wat mag de hulp") of the run this answer belongs to, or '' outside a run."""
    for p in list(Path(out_file).parents)[:3]:
        if (p / 'config.json').is_file() and (p / 'state.json').is_file():
            try: return str((json.loads((p / 'config.json').read_text(encoding='utf-8')).get('codex') or {}).get('repair') or '')
            except (OSError, ValueError, AttributeError): return ''
    return ''


def access_args(access):
    """18-12 owner: "codex moet alle vrijheden genieten". With Volledige toegang every Codex call of the run works without sandbox or
    approvals, also work orders, documentation and chat; they were read-only, and a login without Windows sandbox could not even read."""
    return ['--dangerously-bypass-approvals-and-sandbox'] if access == 'volledig' else ['--sandbox', 'read-only']


def run_codex(argv_builder, exe, prompt, cwd, images=(), timeout=900, out_file=None, check=None, *, home=None, raw=False, owner=False, _models=None, _account=None, _tried=()):
    """codex exec, answer as text (read-only unless the run gives full access). Returns (text, failure). `check` is called while waiting and may raise to end the call."""
    out_file = Path(out_file); out_file.parent.mkdir(parents=True, exist_ok=True)
    if not raw and _models is None and not _tried:   # 19-12: NightShift speaks one language to every model (nightshift_lang)
        import nightshift_lang as lang
        base = home or (out_file.parent.parent.parent.parent if out_file.parent.parent.parent.name.lower() == 'runs' else None); own = out_file.parent.parent / 'vertaling.json'
        try: own = json.loads(own.read_text(encoding='utf-8')) if own.is_file() else {}
        except (OSError, ValueError): own = {}
        prompt = lang.Outgoing(base, own).prompt(prompt, owner=owner)
    access = run_access(out_file)
    args = ['exec', *access_args(access), '--skip-git-repo-check', '--ephemeral', '-C', str(cwd), '-o', str(out_file)]
    import nightshift_codex_models as cm
    if home is None and out_file.parent.name == 'codex' and out_file.parent.parent.parent.name.lower() == 'runs':
        home = out_file.parent.parent.parent.parent
    codex_cfg = cm.run_codex_cfg(out_file.parent.parent) if out_file.parent.name == 'codex' else {}
    if _account is None:
        _account, env, notes = cm.pick_account(home, codex_cfg)
        if not _account: return '', 'Codex usage limit — je eigen grens: alle Codex-accounts zitten aan hun grens (' + '; '.join(notes) + ').'
    else:
        import nightshift_helpers as hp
        env = hp.env_for(_account, codex_cfg)
    models = _models or cm.models(home)
    previous = cm.output_stamp(out_file)
    import nightshift_helpers as _hp
    args[1:1] = ['--model', models[0], *([] if access == 'volledig' else _hp.windows_sandbox_args(env))]
    for img in list(images)[:6]: args += ['--image', str(img)]
    args.append('-')
    try:  # keep exactly what goes to Codex next to its answer: <out>.sent.md (prompt, images, flags)
        out_file.with_name(out_file.stem + '.sent.md').write_text(
            f'<!-- Night Shift → Codex · {datetime.now().astimezone().isoformat(timespec="seconds")} · codex {" ".join(a for a in args if a != str(cwd))} -->\n'
            + ''.join(f'<!-- afbeelding: {img} -->\n' for img in list(images)[:6]) + prompt, encoding='utf-8')
    except OSError: pass
    try:
        proc = subprocess.Popen(argv_builder(exe, args), cwd=str(cwd), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        end = time.monotonic() + timeout; send = prompt.encode('utf-8'); watch = SummaryWatch(out_file, previous)
        try:
            while True:
                try: _, stderr = proc.communicate(send, timeout=.5); break
                except subprocess.TimeoutExpired:
                    send = None
                    if check: check()
                    if watch.settled():  # answer written and stable: a hanging child process must not hold the run
                        kill_tree(proc); proc.communicate(); return read(out_file).strip(), ''
                    if time.monotonic() > end: kill_tree(proc); proc.communicate(); return '', f'Codex duurde langer dan {timeout // 60} min'
        except BaseException: kill_tree(proc); raise
    except OSError as e: return '', f'Codex kon niet starten: {e}'
    text = read(out_file).strip() if cm.output_stamp(out_file) != previous else ''
    if proc.returncode and not text:
        detail = (stderr or b'').decode('utf-8', 'replace')
        if cm.exhausted(detail):
            cm.mark_spent(_account)        # this login is out: the next one takes the same call
            nxt, _env, _notes = cm.pick_account(home, codex_cfg)
            if nxt and nxt not in (*_tried, _account):
                if check: check()
                return run_codex(argv_builder, exe, prompt, cwd, images, timeout, out_file, check, home=home, raw=True, _account=nxt, _tried=(*_tried, _account))
            return '', 'Codex usage limit — geen tegoed of tijdelijke limiet bereikt.'
        err = detail[-600:]
        if len(models) > 1 and cm.rejected(err):
            if check: check()
            return run_codex(argv_builder, exe, prompt, cwd, images, timeout, out_file, check, home=home, raw=True, _models=models[1:], _account=_account, _tried=_tried)
        return '', f'Codex exit {proc.returncode}: ' + ' '.join(err.split())[-300:]
    return text, ''


# ---------- index and fallbacks ----------
def rebuild_index(project):
    """SESSIONS.md from the session folders (first lines of each SUMMARY.md)."""
    base = root(project) / 'sessions'; rows = ['# Sessies', '', 'Eén korte samenvatting per afgeronde sessie; details in sessions/<map>/SUMMARY.md.']
    for d in sorted(p for p in base.glob('*') if p.is_dir()) if base.is_dir() else []:
        s = read(d / 'SUMMARY.md').strip()
        if not s: continue
        meta = read(d / 'meta.json'); title = d.name
        try: m = json.loads(meta); title = f'{m.get("number", "?")}. {m.get("name", d.name)} — {m.get("finished", "")[:16].replace("T", " ")}'
        except ValueError: pass
        lines = [l for l in s.splitlines() if l.strip() and not l.startswith('#')]
        rows += ['', f'## {title}', *lines[:6], f'(map: sessions/{d.name})']
    write(root(project) / 'SESSIONS.md', '\n'.join(rows))


def fallback_summary(session, passed, total, files, notes, by_owner):
    lines = [f'Resultaat: {passed} van {total} criteria gehaald' + (' — door de eigenaar als tevreden afgerond.' if by_owner else '.'),
             '', '## Opgeleverd (gewijzigde bestanden)'] + [f'- {f}' for f in files[:25]] + ['', '## Notities van het model'] + [f'- {n[:300]}' for n in notes[-6:]]
    lines += ['', '_Automatisch door de controller geschreven omdat Codex niet beschikbaar was; Codex vult dit aan bij een volgende gelegenheid._']
    return '\n'.join(lines)


def write_meta(d, number, session, **extra):
    write(Path(d) / 'meta.json', json.dumps({'number': number, 'name': session.get('name'), 'id': session.get('id'), **extra}, ensure_ascii=False, indent=1))
