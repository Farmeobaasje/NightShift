"""Interactive run monitor. The worker's persisted state and events are the source of truth."""
import tkinter as tk
from tkinter import ttk

import nightshift_data as nd

BG = '#101728'
CARD = '#19233a'
TEXT = '#f1f3fc'
MUTED = '#afbdd3'
ACCENT = '#afa7ff'
STAGES = ('Voorbereiding', 'Uitvoering', 'Controle', 'Beoordeling', 'Afronding')
STATUS = {'RUNNING': 'In uitvoering', 'STARTING': 'Wordt gestart', 'STOPPED': 'Gestopt',
          'ERROR': 'Fout opgetreden', 'BLOCKED': 'Aandacht nodig', 'LIMIT': 'Limiet bereikt',
          'CANDIDATE_READY': 'Klaar voor preview', 'AWAITING_APPROVAL': 'Wacht op jouw akkoord',
          'INTERRUPTED': 'Onderbroken', 'IDLE': 'Nog niet gestart'}


def event_stage(e):
    kind = e.get('type')
    if kind == 'run':
        return 0 if e.get('status') in ('RUNNING', 'STARTING') else 4
    if kind == 'process':
        label = str(e.get('label', '')).lower()
        if 'build + tests' in label or 'browser-qa' in label:
            return 2
        return 1 if e.get('cycle') else 0
    if kind in ('qa', 'diagnosis', 'criteria', 'task'):
        return 2
    if kind in ('review', 'session_done', 'cycle'):
        return 3
    if kind in ('snapshot', 'scaffold', 'shell') or e.get('cycle') == 0:
        return 0
    return 1


def describe(e, row):
    kind = e.get('type')
    values, tag = row or (('',) * 8, '')
    detail = values[5]
    if kind == 'action':
        title = nd.describe_action(e)
        detail = e.get('result') or detail
        if e.get('action') in ('run', 'bash', 'command'):
            title = 'Sandboxcommando uitgevoerd'
        if e.get('malformed') or e.get('action') == 'invalid' or str(e.get('result', '')).startswith('INVALID ACTION'):
            title, tag = 'Opdracht afgewezen vóór uitvoering', 'err'
            if 'kept repeating the same thought' in str(detail):
                detail = 'Night Shift brak het herhalende modelantwoord af voordat er een uitvoerbare opdracht was.\n\n' + detail
    elif kind == 'qa' and e.get('qa_cycle', e.get('cycle')) == 0:
        title = 'Nulmeting vóór de eerste werkronde'
        if any('Output zonder index.html' in msg for msg in e.get('first_errors') or []):
            detail = 'Bij de start ontbrak index.html in de gecontroleerde uitvoermap. De browser kon daardoor nog geen startpagina controleren.\n\n' + detail
    elif kind == 'regression':
        title = 'Eerder behaalde doelen werken niet meer'
        detail = '\n'.join(e.get('failures') or [])
        tag = 'err'
    elif kind == 'mcp_discovery':
        title = 'MCP gecontroleerd: ' + str(e.get('server', ''))
        detail = 'Beschikbaar: ' + ', '.join(e.get('available') or []) + '\nOntbrekend: ' + ', '.join(e.get('missing') or []) + '\n' + str(e.get('error') or '')
        tag = 'ok' if e.get('ok') else 'warn'
    elif kind == 'codex_advice':
        title = 'Codex-advies: sessie geverifieerd' if e.get('status') == 'session_verified' else 'Codex-advies blijft open'
        detail = str(e.get('verification') or e.get('source') or '')
        tag = 'ok' if e.get('status') == 'session_verified' else 'warn'
    elif kind == 'review_invalid':
        title = 'Onvolledig modeloordeel: herpoging'
        detail = 'Verwachte criteria: ' + str(e.get('expected')) + '\nOntvangen geldige oordelen: ' + str(e.get('received')) + '\nDit is geen inhoudelijke afwijzing van het project.'
        tag = 'warn'
    elif kind == 'review':
        title = 'Beoordeling akkoord' if e.get('accepted') else 'Beoordeling vraagt aandacht'
        remaining = e.get('remaining') or []
        detail = ''
        if remaining:
            detail = 'Nog niet aangetoond of gehaald\n' + '\n'.join('• ' + str(item) for item in remaining) + '\n\n'
        detail += 'Toelichting van het model\n' + str(e.get('summary') or '')
        tag = 'ok' if e.get('accepted') else 'warn'
    elif kind == 'run':
        title = STATUS.get(e.get('status'), 'Run bijgewerkt')
        detail = e.get('reason') or detail
    elif kind == 'process':
        title = e.get('label') or 'Proces uitgevoerd'
        if title.startswith('Commando: '):
            title = 'Procesresultaat van sandboxcommando'
        detail += ('\n\n' + str(e['tail'])) if e.get('tail') else ''
        tag = 'err' if e.get('rc') not in (0, None) else tag
    elif kind == 'model':
        title = 'Modelantwoord ontvangen'
        detail = f"{e.get('purpose', '')} · {e.get('model', '')} · {e.get('output_tokens', '—')} uitvoertokens"
    else:
        title = {'qa': 'Project gecontroleerd', 'session_start': 'Mijlpaal gestart',
                 'session_done': 'Mijlpaal afgerond', 'cycle_start': 'Werkronde gestart',
                 'cycle': 'Werkronde afgerond', 'model_repetition': 'Herhaling afgebroken',
                 'write_repair': 'Ontbrekende bestandsinhoud opgevraagd',
                 'model_error': 'Modelverzoek mislukt', 'snapshot': 'Projectkopie vastgelegd',
                 'process': e.get('label'), 'criteria': 'Doelen getoetst',
                 'scaffold': 'Projectstructuur voorbereid', 'perf': 'Modelprestaties gemeten'
                 }.get(kind) or ' · '.join(str(v) for v in values[2:4] if v)
    return title, str(detail or ''), tag


class RunMonitor:
    def __init__(self, parent, panel):
        self.panel = panel
        self.events = []
        self.stage = None
        self.follow = tk.BooleanVar(parent, True)
        self.issues = tk.BooleanVar(parent, False)
        self.header = tk.Frame(parent, bg=CARD, padx=18, pady=12)
        self.header.pack(fill='x')
        self.subtitle = self.label(self.header, 'Runverloop', MUTED, 10)
        self.heading = self.label(self.header, 'Selecteer een run', TEXT, 19, 'bold')
        self.context = self.label(self.header, '', MUTED, 10)
        tiles = tk.Frame(parent, bg=BG)
        tiles.pack(fill='x', pady=(6, 0))
        self.tiles = []
        for i, (name, color) in enumerate((('Mijlpaal', '#282445'), ('Doelen in deze mijlpaal', '#173344'),
                                           ('Laatste projectcontrole', '#1d3040'))):
            tiles.columnconfigure(i, weight=1, uniform='metric')
            tile = tk.Frame(tiles, bg=color, padx=14, pady=8)
            tile.grid(row=0, column=i, sticky='nsew', padx=(0 if not i else 4, 0))
            tk.Label(tile, text=name, bg=color, fg=MUTED, font=('Segoe UI', 9)).pack(anchor='w')
            metric = tk.Label(tile, text='—', bg=color, fg=TEXT, font=('Segoe UI', 12, 'bold'))
            metric.pack(anchor='w')
            self.tiles.append(metric)
        self.qa = None
        bar = tk.Frame(parent, bg=BG, padx=8, pady=8)
        bar.pack(fill='x')
        self.buttons = []
        for i, stage in enumerate(('Alles',) + STAGES):
            index = i - 1 if i else None
            b = tk.Button(bar, text=stage, bg=CARD, fg=TEXT, activebackground=ACCENT,
                          relief='flat', bd=0, padx=10, pady=5,
                          command=lambda n=index: self.filter(n))
            b.pack(side='left', padx=2)
            self.buttons.append(b)
        tools = ttk.Frame(parent, style='Card.TFrame')
        tools.pack(fill='x', pady=4)
        self.count = ttk.Label(tools, style='CardMuted.TLabel')
        self.count.pack(side='left')
        ttk.Checkbutton(tools, text='Alleen aandachtspunten', variable=self.issues,
                        command=self.rebuild).pack(side='left', padx=10)
        ttk.Checkbutton(tools, text='Volg nieuwste', variable=self.follow,
                        command=self.latest).pack(side='left')
        ttk.Button(tools, text='Modelstream', command=lambda: panel.show_details('Modelstream')).pack(side='right')
        split = ttk.Panedwindow(parent, orient='horizontal')
        split.pack(fill='both', expand=True)
        left = ttk.Frame(split, style='Card.TFrame')
        right = tk.Frame(split, bg=CARD, padx=12, pady=10)
        split.add(left, weight=3)
        split.add(right, weight=2)
        self.tree = panel.tree(left, ('Tijd', 'Ronde', 'Gebeurtenis', 'Signaal'), (75, 58, 280, 100))
        self.tree.column('Gebeurtenis', stretch=True)
        self.tree.bind('<<TreeviewSelect>>', self.inspect)
        self.label(right, 'Gebeurtenisdetails', TEXT, 13, 'bold')
        self.body = panel.text(right, font=('Segoe UI', 11))
        self.filter(None)

    @staticmethod
    def label(parent, title, color, size, weight='normal'):
        label = tk.Label(parent, text=title, bg=CARD, fg=color, anchor='w',
                         font=('Segoe UI', size, weight), justify='left')
        label.pack(fill='x')
        return label

    def filter(self, stage):
        self.stage = stage
        for i, button in enumerate(self.buttons):
            selected = i == (stage + 1 if stage is not None else 0)
            button.configure(bg=ACCENT if selected else CARD, fg=BG if selected else TEXT)
        self.rebuild()

    def rebuild(self):
        rows = self.tree.get_children()
        if rows:
            self.tree.delete(*rows)
        self.panel.set_text(self.body, 'Selecteer een gebeurtenis om het resultaat te bekijken.')
        self.visible = 0
        self.last = None
        for index, record in enumerate(self.events):
            self.insert(index, record)
        self.update_count()
        self.latest()

    def insert(self, index, record):
        e, stage, title, detail, tag = record
        if self.stage is not None and self.stage != stage or self.issues.get() and tag not in ('err', 'warn'):
            return
        signal = {'err': 'Fout', 'warn': 'Aandacht', 'ok': 'Geslaagd'}.get(tag, '')
        self.last = str(index)
        self.tree.insert('', 'end', iid=self.last, tags=(tag,), values=(
            str(e.get('t', ''))[11:19], e.get('cycle', '—'), title, signal))
        self.visible += 1

    def add(self, e, row):
        title, detail, tag = describe(e, row)
        metadata = {k: e[k] for k in ('t', 'cycle', 'path', 'reasoning', 'action') if k in e}
        record = (metadata, event_stage(e), title, detail, tag)
        if e.get('type') == 'qa':
            self.qa = e
        self.events.append(record)
        self.insert(len(self.events)-1, record)

    def update_count(self):
        self.count.configure(text=f'{self.visible} gebeurtenissen' if self.visible else 'Geen gebeurtenissen in deze selectie')

    def latest(self):
        if self.follow.get() and self.last is not None:
            self.tree.see(self.last)

    def inspect(self, _event=None):
        selection = self.tree.selection()
        if not selection:
            return
        e, stage, title, detail, tag = self.events[int(selection[0])]
        chunks = [(title + '\n', 'h'), (f"{STAGES[stage]}   ·   {e.get('t', '')}\n\n", 'muted'),
                  (detail + '\n', tag or None)]
        if e.get('path'):
            label = 'Commando' if e.get('action') in ('run', 'bash', 'command') else 'Bestand'
            chunks.append((f'\n{label}\n' + str(e['path']) + '\n', None))
        if e.get('reasoning'):
            chunks.append(('\nToelichting\n' + str(e['reasoning']), None))
        self.panel.set_text(self.body, chunks)
        self.body.yview_moveto(0)

    def clear(self):
        self.events.clear()
        self.qa = None
        for metric in self.tiles:
            metric.configure(text='—')
        self.heading.configure(text='Selecteer een run')
        self.context.configure(text='')
        self.subtitle.configure(text='Runverloop')
        self.filter(None)

    def refresh(self, state, live, active, run):
        status = state.get('status') or ('STARTING' if active else 'IDLE')
        if status in ('RUNNING', 'STARTING') and not active and state:
            status = 'INTERRUPTED'
        elif active and state.get('awaiting_approval'):
            status = 'AWAITING_APPROVAL'
        phase = state.get('phase')
        session = state.get('session') or {}
        self.subtitle.configure(text='Runverloop   /   ' + run)
        title = STATUS.get(status, status)
        if active and phase in nd.PHASE_NL:
            title += '   ·   ' + nd.PHASE_NL[phase]
        self.heading.configure(text=title)
        goals = f"{session.get('passed', 0)} van {session['criteria']}" if session.get('criteria') else '—'
        qa_text = 'Nog geen controle'
        if self.qa is not None:
            qa_text = 'Geslaagd' if self.qa.get('ok') else 'Mislukt'
            cycle = self.qa.get('qa_cycle', self.qa.get('cycle', '—'))
            qa_text += ' · nulmeting' if cycle == 0 else f' · ronde {cycle}'
        for metric, value in zip(self.tiles, (session.get('name') or '—', goals, qa_text)):
            metric.configure(text=value)
        context = [ f"Ronde {state['cycle']}" if state.get('cycle') else None,
                   state.get('message')]
        if active and live.get('active'):
            context.append('Wacht op eerste token' if live.get('waiting_for_first_token')
                           else f"Model schrijft · {live.get('chunks', 0)} tokens")
        self.context.configure(text='   ·   '.join(str(x) for x in context if x), wraplength=max(420, self.header.winfo_width()-48))
