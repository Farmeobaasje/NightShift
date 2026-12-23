import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from nightshift_library import CATALOG, install
from nightshift import atomic_json
from nightshift_mcp import NAME, exchange, registry


class ConnectionsPage:
    def __init__(self, panel, page):
        self.panel = panel
        self.home = panel.control.home
        self.page = page
        self.status = tk.StringVar()
        panel.app.section(page, 'Koppelingen', 'Geef Night Shift toegang tot hulpmiddelen voor je projecten.')
        card = ttk.Frame(page, style='Card.TFrame', padding=18)
        card.pack(fill='x', pady=(0, 14))
        ttk.Label(card, text='Vonk · projectbrief', style='Card.TLabel', font=('Segoe UI', 15, 'bold')).pack(anchor='w')
        ttk.Label(card, text='Laat Night Shift de afgesproken profiel-, match- en chatflow opvragen.', style='CardMuted.TLabel').pack(anchor='w', pady=(2, 8))
        self.demo = ttk.Button(card, text='Verbind Vonk', style='Primary.TButton', command=self.connect_demo)
        self.demo.pack(anchor='w')
        ttk.Label(page, text='MCP-bibliotheek', font=('Segoe UI', 14, 'bold')).pack(anchor='w')
        self.library_buttons = {}
        self.installing = set()
        for key, (title, description, version, *_rest) in CATALOG.items():
            row = ttk.Frame(page, style='Card.TFrame', padding=8)
            row.pack(fill='x', pady=2)
            ttk.Label(row, text=title, style='Card.TLabel', width=27).pack(side='left')
            ttk.Label(row, text=description, style='CardMuted.TLabel').pack(side='left')
            button = ttk.Button(row, command=lambda k=key: self.install_package(k))
            button.pack(side='right')
            self.library_buttons[key] = button
        bar = ttk.Frame(page)
        bar.pack(fill='x')
        ttk.Label(bar, text='Mijn koppelingen', font=('Segoe UI', 14, 'bold')).pack(side='left')
        ttk.Button(bar, text='+ Eigen koppeling', command=self.add).pack(side='right')
        self.rows = panel.app.tree(page, ['Naam', 'Toegestane tools'], [220, 520])
        self.rows.bind('<Double-1>', lambda _: self.edit())
        self.rows.bind('<<TreeviewSelect>>', lambda _: self.actions())
        bar = ttk.Frame(page)
        bar.pack(fill='x')
        self.edit_btn = panel.app.btn(bar, 'Bewerken', self.edit)
        self.off_btn = panel.app.btn(bar, 'Ontkoppelen', self.disconnect)
        panel.app.btn(bar, 'Tools kiezen voor project', lambda: project_tools(panel))
        ttk.Label(page, textvariable=self.status, style='Muted.TLabel', wraplength=800).pack(anchor='w', pady=8)
        self.refresh()

    def install_package(self, key):
        self.installing.add(key)
        self.refresh()
        self.status.set('Downloaden en verbinding testen…')
        def done(entry, error):
            self.installing.discard(key)
            self.refresh()
            if error:
                self.status.set(f'Installatie mislukt. {error}')
                return
            if key in registry(self.home):
                self.status.set('De servernaam is inmiddels in gebruik.')
                return
            self.store(key, entry)
            if key == 'kindly':
                self.status.set('Kindly verbonden. Stel voor zoeken SERPER_API_KEY of SEARXNG_BASE_URL in de Windows-gebruikersomgeving in en heropen de launcher.')
                return
            self.status.set('Verbonden. Kies via Tools kiezen voor project welke tools deze opdracht mag gebruiken.')
        self.panel.bg(lambda: install(self.home,key), done)

    def actions(self):
        for button in (self.edit_btn,self.off_btn):
            button.state(['!disabled'] if self.rows.selection() else ['disabled'])

    def refresh(self):
        items = registry(self.home)
        for key, button in self.library_buttons.items():
            label = 'Installeer en verbind'
            if key in self.installing:
                label = 'Bezig…'
            elif key in items:
                label = 'Ingesteld' if items[key].get('package') == key else 'Naam in gebruik'
            button.configure(text=label)
            button.state(['disabled'] if key in items or key in self.installing else ['!disabled'])
        self.rows.delete(*self.rows.get_children())
        for name, entry in sorted(items.items()):
            self.rows.insert('', 'end', iid=name, values=(name, ', '.join(entry['tools']) or 'Geen tools toegestaan'))
        self.demo.configure(text='Vonk ingesteld' if 'vonk' in items else 'Verbind Vonk')
        self.demo.state(['disabled'] if 'vonk' in items else ['!disabled'])
        if not items:
            self.status.set('Begin met Vonk of voeg een eigen koppeling toe.')
        self.actions()

    def store(self, name, entry):
        items = registry(self.home)
        if entry is None:
            items.pop(name, None)
        else:
            items[name] = entry
        self.home.mkdir(parents=True, exist_ok=True)
        atomic_json(self.home/'mcp-servers.json', items)
        self.refresh()
        if entry is not None:
            self.rows.selection_set(name)

    def connect_demo(self):
        executable = Path(sys.executable)
        if executable.name.lower() == 'pythonw.exe':
            executable = executable.with_name('python.exe')
        entry = dict(command=[str(executable), str(Path(__file__).with_name('vonk_mcp_server.py').resolve())], tools=['projectbrief'])
        self.demo.state(['disabled'])
        self.status.set('Verbinding met Vonk testen…')
        def done(reply, error):
            if error or not any(t.get('name')=='projectbrief' for t in (reply or {}).get('tools', [])):
                self.refresh()
                self.status.set('Vonk verbinden mislukt. ' + str(error or 'Projectbrief ontbreekt.'))
                return
            if 'vonk' not in registry(self.home):
                self.store('vonk', entry)
            self.status.set('Vonk is ingesteld. Je kunt projectbrief nu kiezen voor je project.')
        self.panel.bg(lambda:exchange(entry, 'tools/list', {}), done)

    def disconnect(self):
        selected = self.rows.selection()
        if selected:
            self.store(selected[0], None)
            self.status.set(f'{selected[0]} is ontkoppeld.')

    def edit(self):
        selected = self.rows.selection()
        if selected:
            self.editor(selected[0], registry(self.home)[selected[0]])

    def add(self):
        self.editor('', {})

    def editor(self, original, entry):
        win = tk.Toplevel(self.page)
        win.title('Koppeling bewerken' if original else 'Eigen koppeling toevoegen')
        win.transient(self.panel.root)
        win.grab_set()
        form = ttk.Frame(win, padding=18)
        form.pack(fill='both', expand=True)
        command = entry.get('command') or ['']
        name = tk.StringVar(value=original)
        exe = tk.StringVar(value=command[0])
        status = tk.StringVar()
        ttk.Label(form,text='Naam van de koppeling').pack(anchor='w')
        ttk.Entry(form,textvariable=name,state='readonly' if original else 'normal').pack(fill='x')
        ttk.Label(form,text='Programma dat de lokale MCP-server start').pack(anchor='w',pady=(8,0))
        row = ttk.Frame(form)
        row.pack(fill='x')
        ttk.Entry(row,textvariable=exe,width=48).pack(side='left',expand=True,fill='x')
        def browse():
            path = filedialog.askopenfilename(parent=win,title='Kies het serverprogramma')
            if path:
                exe.set(path)
        ttk.Button(row,text='Bladeren…',command=browse).pack(side='left')
        ttk.Label(form,text='Startargumenten (optioneel, één per regel)').pack(anchor='w',pady=(8,0))
        args = tk.Text(form,height=3,width=48,bg='#141e2e',fg='white',insertbackground='white',relief='flat')
        args.pack(fill='x')
        args.insert('1.0','\n'.join(command[1:]))
        choices = tk.Listbox(form,selectmode='multiple',exportselection=False,height=6,bg='#141e2e',fg='white',selectbackground='#564785',relief='flat')
        tested = []
        def values():
            return [exe.get().strip(), *args.get('1.0','end-1c').splitlines()]
        def probe():
            key, argv = name.get().strip(), values()
            if not NAME.fullmatch(key):
                status.set('Gebruik een korte naam zonder spaties, bijvoorbeeld mijn-project.')
                return
            if not original and key in registry(self.home):
                status.set('Deze naam bestaat al. Kies een andere naam.')
                return
            tested.clear()
            save_button.state(['disabled'])
            next_button.state(['disabled'])
            status.set('Tools ophalen…')
            def done(reply,error):
                if not win.winfo_exists():
                    return
                next_button.state(['!disabled'])
                if error or key != name.get().strip() or argv != values():
                    status.set(str(error or 'De invoer is gewijzigd. Haal de tools opnieuw op.'))
                    return
                tested[:] = [key,argv]
                choices.delete(0,'end')
                for tool in reply.get('tools',[]):
                    label = tool.get('name','')
                    if NAME.fullmatch(label):
                        choices.insert('end',label)
                        if label in entry.get('tools',[]):
                            choices.select_set('end')
                choices.pack(fill='x',before=footer)
                status.set('Klik op de tools die Night Shift mag gebruiken.' if choices.size() else 'De server biedt geen ondersteunde tools aan.')
                save_button.state(['!disabled'])
            self.panel.bg(lambda:exchange({'command':argv},'tools/list',{}),done)
        def save():
            if tested != [name.get().strip(),values()]:
                status.set('Haal de tools voor de gewijzigde invoer opnieuw op.')
                return
            tools = [choices.get(i) for i in choices.curselection()]
            updated = dict(entry) if entry.get('command') == tested[1] else {}
            updated.update(command=tested[1],tools=tools)
            self.store(tested[0],updated)
            self.status.set(f'{tested[0]} opgeslagen met {len(tools)} toegestane tools.')
            win.destroy()
        footer = ttk.Frame(form)
        footer.pack(fill='x',pady=8)
        next_button=self.panel.app.btn(footer,'Tools ophalen',probe,True)
        save_button=self.panel.app.btn(footer,'Opslaan',save)
        save_button.state(['disabled'])
        self.panel.app.btn(footer,'Annuleren',win.destroy)
        ttk.Label(form,textvariable=status,wraplength=460).pack(anchor='w')


def project_tools(panel):
    win = tk.Toplevel(panel.root)
    win.title('MCP-tools voor dit project')
    win.transient(panel.root)
    win.grab_set()
    box = ttk.Frame(win, padding=16)
    box.pack(fill='both',expand=True)
    entries = registry(panel.control.home)
    choices = []
    if not any(item['tools'] for item in entries.values()):
        ttk.Label(box,text='Er zijn nog geen tools beschikbaar voor dit project.').pack()
        def open_connections():
            win.destroy()
            panel.app.tabs.select(panel.app.pages['Koppelingen'])
        ttk.Button(box,text='Koppeling toevoegen',command=open_connections).pack(anchor='w',pady=6)
    for server, item in entries.items():
        for tool in item['tools']:
            flag = tk.BooleanVar(value=tool in panel.mcp_selection.get(server, []))
            ttk.Checkbutton(box,text=f'{server} / {tool}',variable=flag).pack(anchor='w')
            choices.append((server,tool,flag))
    def save():
        selected = {}
        for server,tool,flag in choices:
            if flag.get():
                selected.setdefault(server,[]).append(tool)
        panel.mcp_selection = selected
        panel.save_prefs()
        win.destroy()
    ttk.Button(box,text='Opslaan',command=save).pack(anchor='w',pady=8)
