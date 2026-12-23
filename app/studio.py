import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from nightshift_mcp import allowed
import nightshift_profiles as profiles
from nightshift_control import validate_run_config

SURFACE = '#191e34'
CANVAS = '#101425'
MUTED = '#acb5d1'
WHITE = '#f4f5ff'
EXAMPLES = Path(__file__).with_name('bootstraps')


class Studio:
    def __init__(self, app, page):
        self.app = app
        self.page = page
        self.content = tk.Frame(page, bg=CANVAS, padx=24, pady=20)
        self.content.pack(fill='both', expand=True)
        self.heading('Projectstudio', 28)
        self.heading('Plan programma’s en volg hun uitvoering.', 11, MUTED)
        self.cards = tk.Frame(self.content, bg=CANVAS)
        self.cards.pack(fill='x', pady=18)
        self.tiles = []
        for i, (title, color) in enumerate([('In uitvoering', '#6c4ac1'), ('In wachtrij', '#236f94'), ('Klaar voor review · laatste 20', '#435699')]):
            card = tk.Canvas(self.cards, height=116, width=120, bg=CANVAS, highlightthickness=0)
            card.grid(row=0, column=i, padx=(0, 10), sticky='ew')
            self.cards.columnconfigure(i, weight=1, uniform='tile')
            self.tiles.append([card, title, color, '—'])
            card.bind('<Configure>', lambda event, index=i: self.draw(index))
        actions = tk.Frame(self.content, bg=CANVAS)
        actions.pack(fill='x', pady=(0, 14))
        app.btn(actions, 'Programma’s inplannen', self.choose, True)
        app.btn(actions, 'Voorbeeld starten', self.example)
        app.btn(actions, 'Project aanmaken', app.create_project)
        self.heading('Wachtrij', 16)
        self.queue = tk.Label(self.content, bg=SURFACE, fg=WHITE, padx=18, pady=12, justify='left', anchor='w')
        self.queue.pack(fill='x', pady=(6, 18))
        self.heading('Recente uitvoeringen', 16)
        self.history = app.tree(self.content, ['Programma', 'Status', 'Start'], [360, 170, 140])
        self.history.bind('<Double-1>', self.open_run)
        bar=tk.Frame(self.content,bg=CANVAS);bar.pack(fill='x',pady=8)
        app.btn(bar, 'Runoverzicht', self.open_run,True)
        app.btn(bar, 'Exporteer run', self.export_run)
        app.btn(bar, 'Run verwijderen…', self.delete_run)
        self.run_hint=tk.Label(self.content,text='Selecteer een run om resultaat, stopreden, controles en open punten te bekijken.',bg=SURFACE,fg=WHITE,padx=14,pady=10,anchor='w',justify='left',wraplength=1050)
        self.run_hint.pack(fill='x')
        self.history.bind('<<TreeviewSelect>>',self.describe_run)
        self.previous = None
        app.root.after(500, self.update)

    def heading(self, text, size, color=WHITE):
        tk.Label(self.content, text=text, bg=CANVAS, fg=color, font=('Segoe UI', size, 'bold' if size > 12 else 'normal')).pack(anchor='w')

    def draw(self, index):
        card, title, color, value = self.tiles[index]
        width = card.winfo_width()
        card.delete('all')
        card.create_polygon(16, 2, width-16, 2, width-2, 2, width-2, 16, width-2, 100, width-2, 114, width-16, 114, 16, 114, 2, 114, 2, 100, 2, 16, 2, 2, smooth=True, fill=color)
        card.create_arc(width-105, -55, width+65, 115, start=95, extent=160, style='arc', outline='#aca8eb', width=3)
        card.create_text(20, 28, text=title, fill=WHITE, anchor='w', font=('Segoe UI', 11))
        card.create_text(20, 75, text=value, fill=WHITE, anchor='w', font=('Segoe UI', 30, 'bold'))

    def choose(self):
        files = filedialog.askopenfilenames(parent=self.app.root, title='Kies een of meer programma’s', initialdir=EXAMPLES, filetypes=[('Bootstrap', '*.nsboot.json')])
        if files:
            self.schedule(files)

    def example(self):
        self.schedule([EXAMPLES / 'voorbeeld-takenlijst.nsboot.json', EXAMPLES / 'voorbeeld-woordteller.nsboot.json'])

    def schedule(self, files):
        panel = self.app.nightshift
        jobs = []
        try:
            for file in files:
                boot = profiles.load_bootstrap(file)
                config = profiles.run_config(boot)
                if config.get('project') and not Path(config['project']).is_dir():
                    folder=filedialog.askdirectory(parent=self.app.root, title=f"Projectmap kiezen voor {boot['name']}", mustexist=True)
                    if not folder:
                        return
                    config['project']=folder
                if 'compact_output' not in boot:
                    config['compact_output'] = panel.compact_output.get()
                config['model'] = config['model'] or panel.model.get()
                allowed(panel.control.home, config.get("mcp", {}))
                errors = validate_run_config(config)
                if errors:
                    raise ValueError(boot['name'] + '\n' + '\n'.join(errors))
                jobs.append((config, boot['name']))
            names = '\n'.join('• ' + name + (' · MCP ' + ', '.join(s + '/' + t for s, ts in cfg['mcp'].items() for t in ts) if cfg.get('mcp') else '') for cfg, name in jobs)
            if not messagebox.askokcancel('Programma’s inplannen', names + '\n\nNight Shift voert deze basisplannen na elkaar uit in aparte werkkopieën. Docker mag images en pakketten downloaden. Houd de launcher open voor het volgende programma.', parent=self.app.root):
                return
            panel.control.enqueue_many(jobs)
            self.render()
        except (OSError, ValueError) as error:
            messagebox.showerror('Inplannen mislukt', str(error), parent=self.app.root)

    def delete_run(self):
        selected=self.history.selection()
        if not selected:
            messagebox.showinfo('Run verwijderen','Selecteer eerst een run.',parent=self.app.root)
            return
        self.app.nightshift.delete_selected_run(selected[0])
        self.render()

    def open_run(self, event=None):
        selection = self.history.selection()
        if selection:
            panel = self.app.nightshift
            panel.selected_run.set(selection[0])
            panel.select()
            self.app.tabs.select(panel.p)
            panel.show_details('Overzicht')

    def export_run(self):
        selection=self.history.selection()
        if not selection:
            messagebox.showinfo('Exporteer run','Selecteer eerst een run.');return
        panel=self.app.nightshift;panel.selected_run.set(selection[0]);panel.select();panel.export_run()

    def describe_run(self,event=None):
        selected=self.history.selection()
        if not selected:return
        from nightshift_report import read
        s=read(self.app.nightshift.runs/selected[0]/'state.json',{})
        self.run_hint.configure(text=str(s.get('message','Geen status beschikbaar'))+'\n'+f'{round((s.get("active_seconds") or 0)/60)} minuten · {s.get("cycle",0)} werkrondes · {s.get("codex_runs",0)} Codex-adviezen\nOpen Runoverzicht voor bewijs, feedback en resterende punten.')

    def update(self):
        try:
            if self.page.winfo_ismapped():
                self.render()
        finally:
            self.app.root.after(4000, self.update)

    def render(self):
        control = self.app.nightshift.control
        runs = control.list_runs(limit=20)
        queued = control.queue()
        counts = [int(bool(control.active())), len(queued), sum(r['status']=='CANDIDATE_READY' for r in runs)]
        for index, value in enumerate(counts):
            if self.tiles[index][3] != value:
                self.tiles[index][3] = value
                self.draw(index)
        labels = [str(x['label']) for x in queued]
        self.queue.configure(text='  →  '.join(labels[:4]) + (f'  ·  +{len(labels)-4}' if len(labels)>4 else '') if labels else 'Er staan geen programma’s in de wachtrij.')
        states = dict(RUNNING='Bezig', STOPPED='Gestopt', STARTING='Starten', BLOCKED='Geblokkeerd', LIMIT='Limiet bereikt', ERROR='Fout', INTERRUPTED='Onderbroken', AWAITING_APPROVAL='Jouw akkoord nodig', CANDIDATE_READY='Klaar voor review')
        rows = [(r['id'], (r['idea'] or r['bootstrap'] or Path(r['project'] or '').name or r['id'], states.get(r['status'], r['status']), str(r['started'] or '')[:16].replace('T',' '))) for r in runs]
        if rows != self.previous:
            selection = self.history.selection()
            self.history.delete(*self.history.get_children())
            for key, values in rows:
                self.history.insert('', 'end', iid=key, values=values)
            if selection and self.history.exists(selection[0]):
                self.history.selection_set(selection[0])
            elif rows:self.history.selection_set(rows[0][0])
            self.describe_run()
            self.previous = rows
