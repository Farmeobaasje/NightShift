"""Chat with Night Shift: feedback goes into the run's feedback memory, /status reports where the run stands,
and free questions are answered by Codex (read-only: it reads the run folder and the project, never writes).

The chat never calls the local model (the GPU belongs to the running Night Shift). Feedback progress is posted
here by the worker (nightshift_feedback.model_update) as soon as the model reports it.
"""
import json, re, shutil, subprocess, threading, time, uuid
from datetime import datetime
from pathlib import Path

import nightshift_feedback as fb

QUESTION_WORDS = ('wat', 'waarom', 'hoe', 'wanneer', 'waar', 'wie', 'welke', 'welk', 'hoeveel', 'kan', 'kun', 'kunnen', 'is', 'zijn',
                  'heeft', 'hebben', 'doet', 'gaat', 'loopt', 'klopt', 'moet', 'zou', 'snap', 'leg', 'uitleg', 'vertel', 'what', 'why', 'how', 'when',
                  'where', 'which', 'who', 'can', 'does', 'is', 'are', 'explain')
CHANGE_WORDS = ('maak', 'maken', 'groter', 'kleiner', 'toevoeg', 'aanpas', 'weghal', 'verander', 'pas ', 'voeg', 'verwijder', 'zet ', 'gebruik', 'moet groter', 'moet kleiner', 'fix', 'herstel', 'zorg')


def classify(text):
    """'question' for something the owner wants to know, 'feedback' for a wish for the run."""
    t = ' '.join((text or '').lower().split())
    if not t: return 'feedback'
    if t.endswith('?'): return 'question'
    first = re.split(r'[\s,:]+', t, 1)[0]
    if first in QUESTION_WORDS and not any(w in t for w in CHANGE_WORDS): return 'question'
    return 'feedback'


def codex_command(run):
    """Codex CLI path: the run's codex.command (from Settings), else the usual install places."""
    import nightshift as nsw
    cfg = _json(Path(run) / 'config.json', {}) or {}
    return nsw.find_codex((cfg.get('codex') or {}).get('command'))


def codex_prompt(run, question, image_name=None):
    run = Path(run); cfg = _json(run / 'config.json', {}) or {}
    try:
        import nightshift as nsw; code = nsw.project_workdir(run, cfg)
    except Exception: code = run / 'candidate'
    talk = [r for r in fb.chat(run, 40) if r.get('role') in ('owner', 'codex', 'nightshift')][-12:]
    history = '\n'.join(f'{"EIGENAAR" if r["role"] == "owner" else r["role"].upper()}: {str(r.get("text", ""))[:700]}' for r in talk[:-1])
    return f"""Je bent de assistent in de chat van Night Shift, een programma dat 's nachts met een lokaal model aan een softwareproject werkt.
De eigenaar stelt je een vraag over de lopende run. Je mag ALLEEN LEZEN; wijzig niets, start niets, installeer niets.

WAAR ALLES STAAT
- Runmap (huidige map): {run}
  state.json (status), events.jsonl (alle stappen; type action/criteria/workorder/model_*), nightshift.log (logboek),
  sessions.json en sessions-state.json (sessies en doelen), codex/ (werkorders), feedback/ (feedback en deze chat), qa-runs/ (controles en screenshots), prompts/ (wat het model kreeg en dacht).
- Projectcode waaraan gewerkt wordt: {code}
- Oorspronkelijk project: {cfg.get('project', '?')}

HUIDIGE STAND (samengevat door de controller)
{status_text(run)}

OPEN FEEDBACK
{feedback_text(run)}

EERDER IN DIT GESPREK
{history or '(nog niets)'}

VRAAG VAN DE EIGENAAR
{question}{chr(10) + '(De eigenaar heeft een afbeelding meegestuurd: ' + image_name + '.)' if image_name else ''}

HOE JE ANTWOORDT
- In het Nederlands, kort en concreet (meestal 3 tot 10 regels). Geen inleiding.
- Kijk echt in de bestanden voordat je iets beweert; noem waar je het zag (bestand, cyclus/stap).
- Weet je iets niet zeker, zeg dat.
- Is de vraag eigenlijk een wens om iets aan het project te veranderen, sluit dan af met precies één regel:
  FEEDBACK-VOORSTEL: <de wens als duidelijke opdracht voor Night Shift>
"""


class CodexQuestion:
    """One read-only Codex answer in the background; cancel() stops it."""

    def __init__(self, run, question, image=None):
        self.run = Path(run); self.question = question; self.image = image; self.proc = None
        self.started = time.monotonic(); self.done = False; self.cancelled = False

    def start(self):
        threading.Thread(target=self._work, daemon=True).start(); return self

    def seconds(self): return int(time.monotonic() - self.started)

    def cancel(self):
        self.cancelled = True; p = self.proc
        if p and p.poll() is None:
            try: subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], capture_output=True, timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except (OSError, subprocess.TimeoutExpired): p.kill()

    def _work(self):
        try: text, extra = self._ask()
        except Exception as e: text, extra = f'Codex kon de vraag niet beantwoorden: {e}', {'failed': True}
        if self.cancelled: text, extra = 'Vraag gestopt.', {'failed': True}
        fb.chat_add(self.run, 'codex', text, seconds=self.seconds(), **extra)
        try: self.after()
        finally: self.done = True

    def after(self): pass   # a side session is added here, after Codex' reaction

    def _ask(self):
        answer, failure = self.call(codex_prompt(self.run, self.question, Path(self.image).name if self.image else None), 'antwoord')
        if failure: return failure, {'failed': True}
        m = re.search(r'^\s*FEEDBACK-VOORSTEL:\s*(.+)$', answer, re.M)
        if m: answer = (answer[:m.start()] + answer[m.end():]).strip()
        return answer, {'suggest': m.group(1).strip()[:1000]} if m else {}

    def call(self, prompt, stem):
        """One read-only Codex call in the run folder: (answer, failure in plain words)."""
        import nightshift as nsw
        exe = codex_command(self.run)
        if not exe: return '', 'Codex is niet gevonden. Stel het pad in via Instellingen › Codex-verbinding…'
        folder = self.run / 'feedback' / 'chat-codex'; folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S'); stem = f'{stem}-{stamp}-{uuid.uuid4().hex[:4]}'; out = folder / f'{stem}.md'; err = folder / f'{stem}.log'
        args = ['exec', *__import__('nightshift_docs').access_args(__import__('nightshift_docs').run_access(out)), '--skip-git-repo-check', '--ephemeral', '-C', str(self.run), '-o', str(out)]
        if self.image: args += ['--image', str(self.image)]
        args.append('-')
        import nightshift_lang as lang
        prompt = lang.Outgoing(self.run.parent.parent).prompt(prompt, owner=True)   # 19-12: one language towards models; the answer in the language of the screen
        try: (folder / f'{stem}.sent.md').write_text((f'<!-- afbeelding: {self.image} -->\n' if self.image else '') + prompt, encoding='utf-8')
        except OSError: pass
        import nightshift_codex_models as cm
        _acc, env, notes = cm.pick_account(self.run.parent.parent, cm.run_codex_cfg(self.run))
        if not _acc: return '', 'Alle Codex-accounts zitten aan hun grens (' + '; '.join(notes) + ').'
        for model in cm.models(self.run.parent.parent):
            if self.cancelled: return '', 'Gestopt.'
            attempt = ['exec', '--model', model, *args[1:]]
            with open(err, 'wb') as ef:
                self.proc = subprocess.Popen(nsw.codex_argv(exe, attempt), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=ef, cwd=str(self.run), env=env,
                                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                try:
                    self.proc.stdin.write(prompt.encode('utf-8')); self.proc.stdin.close()
                except OSError: pass
                try: rc = self.proc.wait(timeout=600)
                except subprocess.TimeoutExpired: self.cancel(); return '', 'Codex deed er langer dan 10 minuten over; gestopt.'
            try: answer = out.read_text(encoding='utf-8', errors='replace').strip()
            except OSError: answer = ''
            if answer: return answer, ''
            tail = err.read_text(encoding='utf-8', errors='replace')[-2000:] if err.is_file() else ''
            if not rc or not cm.rejected(tail): break
        if re.search(r'log ?in|auth|401|unauthori[sz]ed|not signed|sign in', tail, re.I): why = 'Codex is niet ingelogd — Instellingen › Codex-verbinding… › Aanmelden.'
        elif re.search(r'usage limit|rate limit|429|quota', tail, re.I): why = 'De Codex-limiet van je abonnement is bereikt; probeer het later opnieuw.'
        else: why = f'Codex stopte zonder antwoord (exit {rc}): ' + ' '.join(tail.split())[-300:]
        return '', why


def ask(run, text, image=None):
    """Store the owner's question (with a copy of the image) and start Codex. Returns the CodexQuestion."""
    text = (text or '').strip()
    if not run: raise ValueError('Selecteer eerst een run in Night Shift.')
    if len(text) < 2: raise ValueError('Typ je vraag.')
    kept = None
    if image:
        src = Path(image)
        if not src.is_file(): raise ValueError('De gekozen afbeelding bestaat niet meer.')
        kept = Path(run) / 'feedback' / 'chat-images' / (datetime.now().strftime('%Y%m%d-%H%M%S-') + src.name)
        kept.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(src, kept)
    fb.chat_add(run, 'owner', text, kind='question', **({'image': str(kept)} if kept else {}))
    return CodexQuestion(run, text, kept).start()


HELP = ('Typ gewoon je wens of opmerking: die komt als nieuw punt (F1, F2, …) in het feedbackgeheugen van de run. '
        'Night Shift werkt eraan naast de sessie en meldt hier "bezig" en "afgerond"; afgeronde punten verdwijnen uit het geheugen.\n'
        'Opdrachten:\n'
        '  /status            waar staat de run nu, wat doet het model\n'
        '  /feedback          alle open punten met hun stand\n'
        '  /klaar F2          jij vindt F2 goed: uit het geheugen\n'
        '  /heropen F2 tekst  F2 is toch niet goed: terug in het geheugen met jouw toelichting\n'
        '  /help              deze uitleg\n'
        'Een vraag (eindigt op ? of begint met wat/waarom/hoe/…) gaat naar Codex: die leest de run en de code (alleen lezen) en antwoordt hier. '
        'Kies bij "Stuur als" zelf Feedback of Vraag als de automatische keuze niet klopt.')


def _json(path, default=None):
    try: return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError): return default


def _tail_events(run, types, limit=400):
    try: lines = (Path(run) / 'events.jsonl').read_text(encoding='utf-8', errors='replace').splitlines()[-limit:]
    except OSError: return []
    out = []
    for line in lines:
        try: e = json.loads(line)
        except ValueError: continue
        if e.get('type') in types: out.append(e)
    return out


def _since(iso):
    try: secs = (datetime.now().astimezone() - datetime.fromisoformat(iso)).total_seconds()
    except (TypeError, ValueError): return ''
    if secs < 90: return f'{int(secs)} s geleden'
    if secs < 5400: return f'{int(secs // 60)} min geleden'
    return f'{secs / 3600:.1f} uur geleden'


def status_text(run):
    run = Path(run); s = _json(run / 'state.json', {}) or {}
    if not s: return 'Deze run heeft nog geen status (nog niet gestart?).'
    lines = []
    live = s.get('status') in ('RUNNING', 'STARTING')
    lines.append(('Ik ben bezig' if live else f'De run staat stil ({s.get("status", "?").lower()})') + f' — {s.get("message") or s.get("phase") or ""}'.rstrip(' —'))
    active = int(s.get('active_seconds') or 0)
    if active: lines.append(f'Actieve looptijd {active // 3600} u {active % 3600 // 60:02d} min; cyclus {s.get("cycle", 0)}, stap {s.get("step", 0)}/{s.get("actions_per_cycle", "?")}.')
    try:
        import nightshift_data as nd
        view = nd.session_view(run)
    except Exception:
        view = []
    if view:
        done = sum(1 for v in view if v.get('status') == 'done'); cur = next((v for v in view if v.get('status') in ('active', 'awaiting_approval')), None)
        lines.append(f'Sessies: {done} van {len(view)} afgerond.')
        if cur:
            extra = ' — wacht op jouw goedkeuring' if cur.get('status') == 'awaiting_approval' else ''
            lines.append(f'Nu: “{cur.get("name")}” — {cur.get("passed", 0)} van {cur.get("total") or len(cur.get("criteria") or [])} doelen gehaald{extra}.')
    dec = s.get('adaptive_decision')
    if isinstance(dec, dict) and dec.get('provider'):
        if dec.get('provider') == 'ollama': who = 'hoofdmodel ' + str(s.get('model') or '')
        elif dec.get('adapter'): who = 'LoRA ' + str(dec['adapter'])
        else: who = 'basismodel via de LoRA-server'
        lines.append(f'Model nu: {who}.')
    acts = _tail_events(run, ('action',))
    if acts:
        a = acts[-1]; why = ' '.join(str(a.get('reasoning') or '').split())[:400]
        lines.append(f'Laatste stap ({_since(a.get("t"))}): {a.get("action")} {a.get("path") or ""}'.rstrip() + (f' — “{why}”' if why else ''))
    crit = _tail_events(run, ('criteria',))
    if crit and crit[-1].get('failing'):
        lines.append('Nog open doelen: ' + '; '.join(str(x) for x in crit[-1]['failing'][:4]) + (' …' if len(crit[-1]['failing']) > 4 else ''))
    open_fb = fb.pending(run)
    lines.append(('Feedbackgeheugen: ' + ', '.join(f'{fb.label(d)} ({fb.status_of(d)})' for d in open_fb)) if open_fb else 'Feedbackgeheugen: leeg — alles afgerond.')
    if s.get('phase') == 'paused': lines.append('Let op: de run pauzeert (zie het logboek voor de reden).')
    return '\n'.join(lines)


def feedback_text(run):
    rows = fb.items(run)
    if not rows: return 'Nog geen feedback in deze run.'
    out = []
    for d in rows:
        r = d.get('receipt') or {}
        line = f'{fb.label(d)} · {fb.status_of(d)} · {d["text"][:160]}'
        if r.get('progress') and not d['closed']: line += f'\n      laatste voortgang: {r["progress"][:200]}'
        out.append(line)
    return '\n'.join(out)


def handle(run, text, image=None, priority='normaal'):
    """Process one owner message as feedback or a /command. Returns the reply text (also stored in the chat log)."""
    text = (text or '').strip()
    if not run: raise ValueError('Selecteer eerst een run in Night Shift.')
    if not text and not image: raise ValueError('Typ een bericht.')
    if text.startswith('/'):
        cmd, _, rest = text.partition(' '); cmd = cmd.lower(); rest = rest.strip()
        fb.chat_add(run, 'owner', text)
        try:
            if cmd == '/status': reply = status_text(run)
            elif cmd in ('/feedback', '/geheugen'): reply = feedback_text(run)
            elif cmd in ('/klaar', '/ok', '/sluit'):
                ref, _, note = rest.partition(' '); d = fb.close(run, ref, 'owner', note); reply = f'{fb.label(d)} afgesloten en uit het geheugen gehaald.'
            elif cmd == '/heropen':
                ref, _, note = rest.partition(' ')
                if len(note.strip()) < 3: raise ValueError('Zeg erbij wat er nog mist: /heropen F2 de knop is nog steeds grijs')
                d = fb.reopen(run, ref, note); reply = f'{fb.label(d)} staat weer open met jouw toelichting; Night Shift krijgt hem bij de volgende stap.'
            elif cmd in ('/help', '/?'): reply = HELP
            else: reply = f'Onbekende opdracht {cmd}. ' + HELP
        except ValueError as e:
            reply = str(e)
        fb.chat_add(run, 'nightshift', reply); return reply
    key = fb.submit(run, text, image, priority)
    d = fb.find(run, key)
    stored = (d.get('images') or [{}])[0].get('path')
    fb.chat_add(run, 'owner', text, feedback=fb.label(d), kind='feedback', priority=priority, **({'image': str(Path(run) / stored)} if stored else {}))
    live = ((_json(Path(run) / 'state.json', {}) or {}).get('status') in ('RUNNING', 'STARTING'))
    reply = (f'Genoteerd als {fb.label(d)} in het feedbackgeheugen. ' +
             ({'kritiek': 'KRITIEK: de lopende cyclus stopt na de huidige actie en de volgende cyclus begint hiermee.',
               'info': 'Ter info: ik neem hem mee vanaf de volgende cyclus, zonder het lopende werk te onderbreken.'}.get(priority,
              'Ik lees hem bij de volgende stap en meld hier wanneer ik eraan begin en wanneer hij af is.') if live else
              'De run loopt nu niet; ik pak hem op zodra je de run hervat of verdergaat.'))
    fb.chat_add(run, 'nightshift', reply); return reply


CLIP_PS = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$out = $args[0]
$img = [System.Windows.Forms.Clipboard]::GetImage()
if (-not $img) {
  $files = [System.Windows.Forms.Clipboard]::GetFileDropList()
  foreach ($f in $files) { if ($f -match '\.(png|jpe?g)$') { Write-Output ('FILE ' + $f); exit 0 } }
  Write-Output 'NONE'; exit 0
}
$img.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
if ((Get-Item $out).Length -gt 9500000) {
  $jpg = [System.IO.Path]::ChangeExtension($out, '.jpg')
  $img.Save($jpg, [System.Drawing.Imaging.ImageFormat]::Jpeg); Remove-Item $out; $out = $jpg
}
Write-Output ('IMG ' + $img.Width + 'x' + $img.Height + ' ' + $out)
"""


def clipboard_image(folder):
    """Image on the Windows clipboard (screenshot, copied picture or a copied .png/.jpg file) -> (path, description) or (None, reason)."""
    import subprocess, tempfile
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    out = folder / ('plakken-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.png')
    script = Path(tempfile.gettempdir()) / 'nightshift-clipboard.ps1'; script.write_text(CLIP_PS, encoding='utf-8')
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File', str(script), str(out)], capture_output=True, text=True,
                           timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e: return None, f'Klembord niet leesbaar: {e}'
    line = (r.stdout or '').strip().splitlines()[-1:] or ['']
    kind, _, rest = line[0].partition(' ')
    if kind == 'IMG':
        size, _, path = rest.partition(' '); return path, f'geplakte afbeelding {size}'
    if kind == 'FILE': return rest, 'gekopieerd bestand ' + Path(rest).name
    return None, 'Er staat geen afbeelding op het klembord.' if kind == 'NONE' else ('Klembord niet leesbaar: ' + (r.stderr or '?')[-200:])


def clipboard_sequence():
    """Windows clipboard change counter (cheap; no process start)."""
    try:
        import ctypes; return ctypes.windll.user32.GetClipboardSequenceNumber()
    except (AttributeError, OSError): return None


def plain(text):
    """Codex writes Markdown; the chat log shows plain text: [name](path) -> name, **x** -> x, `x` stays readable."""
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', str(text))
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    return re.sub(r'`([^`\n]+)`', r'\1', text)


class ChatPage:
    """Chat panel (left menu → Chat): feedback for the run, questions answered by Codex, images by paste or screenshot."""

    TIP = 'Tip: plak een screenshot met Ctrl+V (bijv. na Win+Shift+S) of klik Screenshot….'

    def __init__(self, parent, get_run):
        import tkinter as tk
        from tkinter import ttk
        self.tk = tk; self.ttk = ttk; self.get_run = get_run; self.parent = parent; self.run = None; self.sig = None; self.image = None
        self.job = None; self.thumbs = {}; self.sent = set(); self.widgets = []
        head = ttk.Frame(parent); head.pack(fill='x')
        ttk.Label(head, text='Chat met Night Shift', font=('Segoe UI', 16, 'bold')).pack(side='left')
        self.run_label = tk.StringVar(value=''); ttk.Label(head, textvariable=self.run_label, style='Muted.TLabel').pack(side='left', padx=12)
        ttk.Label(parent, text='Een wens of opmerking wordt een feedbackpunt (F1, F2, …) dat Night Shift afwerkt. Een vraag gaat naar Codex: die leest de run en de code '
                               '(alleen lezen) en antwoordt hier. Stelt Codex een wijziging voor, dan stuur je die met één klik als feedback door.',
                  style='Muted.TLabel', wraplength=1000).pack(anchor='w', pady=(2, 8))
        quick = ttk.Frame(parent); quick.pack(fill='x', pady=(0, 6))
        for label, cmd in (('/status', '/status'), ('Open feedback', '/feedback'), ('Hulp', '/help')):
            ttk.Button(quick, text=label, command=lambda c=cmd: self.send(c)).pack(side='left', padx=(0, 4))
        ttk.Separator(quick, orient='vertical').pack(side='left', fill='y', padx=6)
        for label, q in (('Wat doet het model nu?', 'Wat doet het model nu precies, en gaat het de goede kant op?'),
                         ('Waarom duurt het zo lang?', 'Waarom duurt deze cyclus zo lang? Waar gaat de tijd naartoe?'),
                         ('Wat ging er mis?', 'Wat ging er in deze run tot nu toe mis, en wat zou helpen?')):
            ttk.Button(quick, text=label, command=lambda t=q: self.send(t, mode='question')).pack(side='left', padx=(0, 4))
        box = ttk.Frame(parent); box.pack(fill='both', expand=True)
        self.log = tk.Text(box, wrap='word', bg='#101728', fg='#f1f3fc', relief='flat', padx=12, pady=10, font=('Segoe UI', 10), state='disabled', cursor='arrow')
        sb = ttk.Scrollbar(box, orient='vertical', command=self.log.yview); self.log.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y'); self.log.pack(side='left', fill='both', expand=True)
        self.log.tag_configure('owner', foreground='#ffd79a', lmargin1=120, lmargin2=120, spacing1=4)
        self.log.tag_configure('nightshift', foreground='#cfe0ff', lmargin1=6, lmargin2=6, spacing1=4)
        self.log.tag_configure('codex', foreground='#b8f0d0', lmargin1=6, lmargin2=6, spacing1=4, rmargin=60)
        self.log.tag_configure('failed', foreground='#ff9e9e', lmargin1=6, lmargin2=6, spacing1=4)
        self.log.tag_configure('suggest', foreground='#ffe08a', lmargin1=6, lmargin2=6, spacing1=6, font=('Segoe UI', 10, 'italic'))
        self.log.tag_configure('who', foreground='#9aa3c7', font=('Segoe UI', 8, 'bold'), spacing1=12)
        self.log.tag_configure('ownerwho', foreground='#9aa3c7', font=('Segoe UI', 8, 'bold'), spacing1=12, lmargin1=120)
        self.log.tag_configure('ownerimg', lmargin1=120)
        self.log.tag_configure('thinking', foreground='#8fa0c8', font=('Segoe UI', 10, 'italic'), lmargin1=6, spacing1=12)
        bottom = ttk.Frame(parent); bottom.pack(fill='x', pady=(8, 0))
        self.input = tk.Text(bottom, height=3, wrap='word', bg='#19233a', fg='#f1f3fc', insertbackground='#f1f3fc', relief='flat', padx=10, pady=8, font=('Segoe UI', 10))
        self.input.pack(side='left', fill='x', expand=True)
        self.input.bind('<Return>', self._enter); self.input.bind('<KeyRelease>', lambda e: self._hint())
        self.input.bind('<Control-v>', self._paste); self.input.bind('<Control-V>', self._paste)
        side = ttk.Frame(bottom); side.pack(side='left', padx=(8, 0))
        ttk.Button(side, text='Versturen', style='Primary.TButton', command=lambda: self.send()).pack(fill='x')
        self.img_btn = ttk.Button(side, text='Afbeelding…', command=self.pick_image); self.img_btn.pack(fill='x', pady=(4, 0))
        ttk.Button(side, text='Screenshot…', command=self.screenshot).pack(fill='x', pady=(4, 0))
        modes = ttk.Frame(parent); modes.pack(fill='x', pady=(4, 0))
        ttk.Label(modes, text='Stuur als:', style='Muted.TLabel').pack(side='left')
        self.mode = tk.StringVar(value='auto')
        for value, label in (('auto', 'Automatisch'), ('feedback', 'Feedback voor de run'), ('question', 'Vraag aan Codex')):
            ttk.Radiobutton(modes, text=label, value=value, variable=self.mode, command=self._hint).pack(side='left', padx=(8, 0))
        self.hint = tk.StringVar(value=''); ttk.Label(modes, textvariable=self.hint, style='Muted.TLabel').pack(side='left', padx=(12, 0))
        busy = ttk.Frame(parent); busy.pack(fill='x')
        self.busy = tk.StringVar(value=''); ttk.Label(busy, textvariable=self.busy, foreground='#8fd3ff').pack(side='left')
        self.stop_btn = ttk.Button(busy, text='Stop vraag', command=self.stop_question)
        att = ttk.Frame(parent); att.pack(fill='x', anchor='w')
        self.thumb = ttk.Label(att); self.thumb.pack(side='left'); self.photo = None
        self.img_label = tk.StringVar(value=self.TIP); ttk.Label(att, textvariable=self.img_label, style='Muted.TLabel').pack(side='left', padx=(6, 0))
        self.error = tk.StringVar(value=''); ttk.Label(parent, textvariable=self.error, foreground='#ff8a8a').pack(anchor='w')
        self.refresh()

    # ---------- input ----------
    def _enter(self, event):
        if event.state & 0x1: return None  # Shift+Enter = new line
        self.send(); return 'break'

    def _route(self, msg, mode=None):
        mode = mode or self.mode.get()
        if msg.startswith('/'): return 'command'
        return classify(msg) if mode == 'auto' else mode

    def _hint(self):
        msg = self.input.get('1.0', 'end').strip()
        if not msg: self.hint.set(''); return
        r = self._route(msg)
        self.hint.set({'command': '→ opdracht', 'question': '→ gaat als vraag naar Codex', 'feedback': '→ wordt een feedbackpunt voor de run'}[r])

    def pick_image(self):
        from tkinter import filedialog
        if self.image: self.attach(None); return
        path = filedialog.askopenfilename(parent=self.parent, title='Kies een afbeelding bij je bericht', filetypes=[('Afbeeldingen', '*.png *.jpg *.jpeg')])
        if path: self.attach(path, Path(path).name)

    def attach(self, path, what=''):
        """Set or clear the attachment, with a small preview."""
        self.image = path; self.photo = None; self.thumb.configure(image='')
        if not path:
            self.img_label.set(self.TIP); self.img_btn.configure(text='Afbeelding…'); return
        self.photo = self._thumb(path, 120)
        if self.photo: self.thumb.configure(image=self.photo)
        self.img_label.set(f'Bijlage: {what or Path(path).name} — gaat mee met je volgende bericht (klik "Bijlage weg" om te verwijderen)'); self.img_btn.configure(text='Bijlage weg')

    def _thumb(self, path, size):
        if not str(path).lower().endswith('.png') or not Path(path).is_file(): return None
        try:
            ph = self.tk.PhotoImage(file=str(path)); f = max(1, -(-max(ph.width(), ph.height()) // size)); return ph.subsample(f, f)
        except self.tk.TclError: return None

    def _folder(self):
        import tempfile
        return Path(tempfile.gettempdir()) / 'nightshift-chat'

    def _paste(self, event=None):
        try:
            self.parent.clipboard_get(); return None  # text on the clipboard: normal paste
        except self.tk.TclError: pass
        self.img_label.set('Afbeelding van het klembord ophalen…')
        def work():
            path, what = clipboard_image(self._folder())
            self.parent.after(0, lambda: self.attach(path, what) if path else (self.attach(self.image, '') if self.image else self.img_label.set(what)))
        threading.Thread(target=work, daemon=True).start(); return 'break'

    def screenshot(self):
        """Windows snip overlay (same as Win+Shift+S); the snip lands on the clipboard and is attached automatically."""
        start = clipboard_sequence()
        try: subprocess.Popen(['explorer.exe', 'ms-screenclip:'])
        except OSError as e: self.error.set(f'Knipprogramma niet te openen: {e}'); return
        self.img_label.set('Kies een gebied om te knippen (Esc = annuleren)…'); self._wait_snip(start, 0)

    def _wait_snip(self, start, n):
        if not self.parent.winfo_exists(): return
        now = clipboard_sequence()
        if now is not None and start is not None and now != start:
            self.parent.after(300, self._paste); return
        if n >= 240: self.img_label.set('Geen screenshot ontvangen; probeer opnieuw of plak met Ctrl+V.'); return
        self.parent.after(500, lambda: self._wait_snip(start, n + 1))

    # ---------- sending ----------
    def send(self, text=None, mode=None):
        run = self.get_run(); typed = text is None
        msg = self.input.get('1.0', 'end').strip() if typed else text
        image = self.image if typed else None
        route = self._route(msg, mode)
        try:
            if route == 'question':
                if self.job and not self.job.done: raise ValueError('Codex is nog bezig met je vorige vraag; wacht even of klik "Stop vraag".')
                self.job = ask(run, msg, image); self._tick()
            else:
                handle(run, msg, image)
        except (OSError, ValueError) as e:
            self.error.set(str(e)); return
        self.error.set('')
        if typed:
            self.input.delete('1.0', 'end'); self.attach(None); self.hint.set('')
        self.sig = None; self.refresh(again=False)

    def send_suggestion(self, text):
        try: handle(self.get_run(), text)
        except (OSError, ValueError) as e: self.error.set(str(e)); return
        self.sent.add(text); self.error.set(''); self.sig = None; self.refresh(again=False)

    def stop_question(self):
        if self.job and not self.job.done: self.job.cancel(); self.busy.set('Vraag wordt gestopt…')

    def _tick(self):
        if not self.parent.winfo_exists(): return
        job = self.job
        if job and not job.done:
            s = job.seconds()
            self.busy.set(f'Codex leest de run en denkt na… {s // 60}:{s % 60:02d}')
            if not self.stop_btn.winfo_ismapped(): self.stop_btn.pack(side='left', padx=(10, 0))
            self.parent.after(1000, self._tick)
        else:
            self.busy.set(''); self.stop_btn.pack_forget(); self.sig = None; self.refresh(again=False)

    # ---------- log ----------
    def _done_suggestions(self, rows):
        return {str(r.get('text', '')).strip() for r in rows if r.get('role') == 'owner' and r.get('kind') == 'feedback'} | self.sent

    def refresh(self, again=True):
        try:
            if not self.parent.winfo_exists(): return
            run = self.get_run(); rows = fb.chat(run) if run else []
            busy = bool(self.job and not self.job.done)
            sig = (str(run), len(rows), rows[-1].get('t') if rows else None, busy)
            if sig != self.sig:
                self.sig = sig; self.run_label.set(('Run ' + Path(run).name) if run else 'geen run geselecteerd — kies er een in Night Shift')
                self.render(rows, busy)
        finally:
            if again and self.parent.winfo_exists(): self.parent.after(2000, self.refresh)

    def render(self, rows, busy=False):
        log = self.log; ttk = self.ttk
        for w in self.widgets:
            try: w.destroy()
            except self.tk.TclError: pass
        self.widgets = []
        log.configure(state='normal'); log.delete('1.0', 'end')
        if not rows: log.insert('end', 'Nog geen berichten. Stel een vraag, typ je feedback of klik /status.\n\n' + HELP + '\n', 'nightshift')
        used = self._done_suggestions(rows)
        for r in rows:
            role = r.get('role'); mine = role == 'owner'
            if mine:
                kind = r.get('kind'); to = ' · vraag aan Codex' if kind == 'question' else (f' · feedback {r["feedback"]}' if r.get('feedback') else '')
                log.insert('end', f'JIJ · {str(r.get("t", ""))[11:16]}{to}\n', 'ownerwho')
                log.insert('end', str(r.get('text', '')) + '\n', 'owner')
                img = r.get('image')
                if img:
                    ph = self.thumbs.get(img) or self._thumb(img, 220)
                    if ph:
                        self.thumbs[img] = ph; log.insert('end', ' ', 'ownerimg'); log.image_create('end', image=ph, padx=2, pady=4); log.insert('end', '\n', 'ownerimg')
                    else: log.insert('end', f'[afbeelding: {Path(img).name}]\n', 'owner')
            elif role == 'codex':
                secs = r.get('seconds'); took = f' · {secs // 60}:{secs % 60:02d}' if isinstance(secs, int) else ''
                log.insert('end', f'CODEX · {str(r.get("t", ""))[11:16]}{took}\n', 'who')
                log.insert('end', plain(r.get('text', '')) + '\n', 'failed' if r.get('failed') else 'codex')
                tip = r.get('suggest')
                if tip:
                    log.insert('end', f'Voorstel voor Night Shift: {plain(tip)}\n', 'suggest')
                    if tip in used: log.insert('end', '  ✓ doorgestuurd als feedback\n', 'suggest')
                    else:
                        b = ttk.Button(log, text='Als feedback versturen', command=lambda t=tip: self.send_suggestion(t))
                        self.widgets.append(b); log.insert('end', '  ', 'suggest'); log.window_create('end', window=b, padx=2, pady=4); log.insert('end', '\n')
            else:
                log.insert('end', f'NIGHT SHIFT · {str(r.get("t", ""))[11:16]}' + (f' · {r["feedback"]}' if r.get('feedback') else '') + '\n', 'who')
                log.insert('end', str(r.get('text', '')) + '\n', 'nightshift')
        if busy: log.insert('end', 'Codex leest de run en schrijft een antwoord…\n', 'thinking')
        log.configure(state='disabled'); log.see('end')
