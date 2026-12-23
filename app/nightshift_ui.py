"""Night Shift tab V1.0: bootstraps and profiles (any project type), sessions with acceptance criteria and approval, model roles,
live model reasoning, verification checks, performance, platform (queue, API, resume) and validation."""
import re, ctypes, datetime, functools, http.server, json, os, queue, subprocess, sys, threading, time, urllib.request, uuid, webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from nightshift import project_workdir, min_useful_ctx, prompt_goal_chars, MODEL, GOAL_LIMIT, VERSION, CTX, CTX_CHOICES, MAX_HOURS, MAX_CYCLES, ACTIONS, MAX_MODEL_PACKAGES, MAX_ACTIONS, COMPACT_DEFAULT, routes_list, atomic_json, json_read, human_size, parse_packages
import nightshift_data as nd
from nightshift_monitor import RunMonitor
import nightshift_sessions as sess
import nightshift_profiles as pr
import nightshift_control as ncontrol
import nightshift_perf as perf
OLLAMA='http://127.0.0.1:11434'
CODEX_LABEL='Codex (op deze pc)'
REPAIR_LABELS={'advies':'Alleen advies: Codex leest en schrijft een herstelplan; het lokale model voert het uit (veiligst)',
               'projectmap':'Zelf repareren in de projectmap: Codex past bestanden aan en draait zijn eigen controles, alleen in deze map',
               'volledig':'Volledige toegang: Codex repareert zelf zonder sandbox en zonder vragen, met toegang tot heel deze pc en internet'}
REPAIR_SHORT={'advies':'alleen advies (het lokale model voert uit)','projectmap':'zelf repareren in de projectmap','volledig':'volledige toegang (zonder sandbox, hele pc)'}
REPAIR_HELP=('In elke stand controleert Night Shift het resultaat daarna zelf: eindtests in Docker, browsercontrole en terugdraaien als het slechter wordt. '
             '"Volledige toegang" is alleen bedoeld voor een pc waar je dat vertrouwt: Codex voert dan zelf commando\'s uit buiten Docker.')

GOAL='''Laad een bootstrap (.nsboot.json) of een doelbestand via Laden…. Het doel is de context voor alle sessies; elke sessie in het sessieplan heeft een eigen doel en eigen acceptatiecriteria.'''
TERMINAL={'CANDIDATE_READY','BLOCKED','ERROR','STOPPED','LIMIT'}
BG='#0b111c'; PANEL='#141e2e'; FG='#e6edf7'; MUTED='#8da2bd'; ACC='#8ea5ff'; GREEN='#67d9ad'; WARN='#f4bf75'; RED='#f28b91'; TEXTBG='#080e18'
COLORS={'AWAITING_APPROVAL':WARN,'INTERRUPTED':RED,'RUNNING':ACC,'STARTING':WARN,'CANDIDATE_READY':GREEN,'BLOCKED':WARN,'ERROR':RED,'STOPPED':'#8da2bd','LIMIT':WARN}
KIND={'review':'review','qa':'QA','cycle':'cyclus','cycle_start':'cyclus','process':'proces','model_error':'modelfout','snapshot':'snapshot','run':'run'}
def ollama(path,payload=None,timeout=6):
    req=urllib.request.Request(OLLAMA+path,data=json.dumps(payload).encode() if payload is not None else None,headers={'Content-Type':'application/json'})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=timeout) as r:return json.loads(r.read(8*1024*1024))
def tag_text(t):
    d=t.get('details') or {};return ' · '.join(x for x in (d.get('parameter_size'),d.get('quantization_level'),human_size(t['size']) if t.get('size') else None,d.get('family')) if x)
def show_info(show):
    info=show.get('model_info') or {};ctx=next((v for k,v in info.items() if k.endswith('.context_length') and isinstance(v,int)),None)
    return ctx,list(show.get('capabilities') or [])
def clear_tree(t):
    kids=t.get_children()
    if kids:t.delete(*kids)
def one_line(text,limit=300):return ' '.join(str(text or '').split())[:limit]
def process_alive(pid):
    if not isinstance(pid,int) or pid<=0:return None
    if os.name=='nt':
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)];kernel.GetExitCodeProcess.restype=wintypes.BOOL
        kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle.restype=wintypes.BOOL
        h=kernel.OpenProcess(0x1000,False,pid)
        if not h:return False if ctypes.get_last_error()==87 else None
        try:
            code=wintypes.DWORD();return None if not kernel.GetExitCodeProcess(h,ctypes.byref(code)) else code.value==259
        finally:kernel.CloseHandle(h)
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return None

def review_verdict(r):
    """(text, tag): True = akkoord, False = afgewezen, error = beoordeling mislukt, otherwise niet beoordeeld.
    A missing model verdict is never shown as a rejection."""
    if r.get('accepted') is True:return ('AKKOORD\n','ok')
    if r.get('error') or r.get('failed'):return ('BEOORDELING MISLUKT — '+str(r.get('error') or 'technische fout')[:160]+'\n','err')
    if r.get('accepted') is False:return ('AFGEWEZEN\n','warn')
    return ('NIET BEOORDEELD\n','muted')
def fit_photo(img,max_w,max_h,max_pixels=40_000_000):
    """Scale a Tk PhotoImage to fit max_w x max_h as closely as Tk allows: zoom(z).subsample(s) with small integers,
    so 3440 px into 1300 px becomes 3/8 instead of the old whole-number step 1/3. Never upscales."""
    w,h=img.width(),img.height()
    if w<=0 or h<=0:return img
    scale=min(1.0,max_w/w,max_h/h)
    if scale>=1:return img
    best=None  # (scale, pre, zoom, post): subsample(pre) -> zoom -> subsample(post), temp image within max_pixels
    for pre in (1,2,3,4):
        for z in (1,2,3,4,5):
            if (w//pre)*z*(h//pre)*z>max_pixels:continue
            post=max(1,-(-z//1));post=max(1,int(z/(scale*pre)))
            while z/(pre*post)>scale:post+=1
            got=z/(pre*post)
            if best is None or got>best[0]+1e-9:best=(got,pre,z,post)
    if best is None:return img.subsample(max(1,-(-w//max(1,int(max_w)))))
    _,pre,z,post=best
    out=img.subsample(pre) if pre>1 else img
    out=out.zoom(z) if z>1 else out
    return out.subsample(post) if post>1 else out
def codex_report(e):
    """Text for the Codex tab: work orders (per cycle) and repair advice, newest first."""
    k=e.get('type')
    if k=='workorder':
        head=f"WERKORDER — cyclus {e.get('cycle')}"+(f" · {e.get('session')}" if e.get('session') else '')
        if e.get('what')=='start':return f"{head}\nCodex maakt de werkorder (inzet {e.get('run')} van {e.get('max')})…"
        if not e.get('ok'):return f"{head}\nGeen bruikbare werkorder ({e.get('seconds')} s): {e.get('error') or 'onbekend'}\nHet lokale model verkent deze cyclus zelf."
        out=[f"{head}\nKlaar in {e.get('seconds')} s · {e.get('steps')} stap(pen) · {e.get('chars')} tekens code meegegeven",'',str(e.get('summary') or '')]
        if e.get('adapters'):out+=['',('LoRA voor deze cyclus: '+e['adapter'] if e.get('adapter') else 'LoRA voor deze cyclus: geen (basismodel / automatische keuze)')+(f" — {e['adapter_why']}" if e.get('adapter_why') else ''),'Beschikbaar: '+', '.join(e['adapters'])]
        if e.get('step_list'):out+=['','Stappen']+[f'{n}. {x}' for n,x in enumerate(e['step_list'],1)]
        if e.get('ranges'):out+=['','Meegegeven regels (echt van schijf)']+[f"{p}: "+', '.join(f'{a}–{b}' for a,b in r) for p,r in e['ranges'].items()]
        elif e.get('files'):out+=['','Bestanden']+list(e['files'])
        if e.get('prompt'):out+=['',f"Volledige werkorder: {e['prompt']}"]
        return '\n'.join(out)
    if k=='codex':
        if e.get('what')=='start':return f"HERSTELADVIES — {e.get('session','de huidige mijlpaal')}\nInzet {e.get('run')} van {e.get('max')} · analyse bezig…"
        report=('HERSTELADVIES — ontvangen, het lokale model voert de fixes uit.' if e.get('ok') else 'HERSTELADVIES — Codex kon de opdracht niet afronden.')
        report+='\n\n'+str(e.get('summary') or e.get('failure') or 'Geen samenvatting ontvangen.')
        report+='\n\nGewijzigde bestanden\n'+'\n'.join(e.get('files') or ['Geen bestanden gewijzigd'])
        if e.get('failure'):report+='\n\nProbleem\n'+str(e['failure'])
        return report
    return ''

def codex_connection_test(command=None,task=True):
    """Three real checks: installation (--version), sign-in (login status) and a tiny read-only task in an empty folder.
    Returns {'exe': path, 'install'|'login'|'task': (ok or None, message)}."""
    import nightshift as nsw, nightshift_docs as docs, tempfile
    out={'install':(False,'niet gevonden'),'login':(None,'niet getest'),'task':(None,'niet getest')}
    exe=nsw.find_codex(command) if not command or Path(command).is_file() else None
    if not exe:
        out['install']=(False,'Codex niet gevonden'+(f' op {command}' if command else ' (PATH)')+'. Installeer het of kies het programma.');return out
    out['exe']=exe;flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    try:
        r=subprocess.run(nsw.codex_argv(exe,['--version']),capture_output=True,text=True,timeout=60,creationflags=flags,stdin=subprocess.DEVNULL)
        ver=((r.stdout or r.stderr).strip().splitlines() or ['?'])[0][:80]
        if r.returncode:out['install']=(False,f'start niet ({ver})');return out
        out['install']=(True,f'{ver} — {exe}')
    except (OSError,ValueError,subprocess.TimeoutExpired) as e:out['install']=(False,str(e)[:160]);return out
    try:
        r=subprocess.run(nsw.codex_argv(exe,['login','status']),capture_output=True,text=True,timeout=60,creationflags=flags,stdin=subprocess.DEVNULL)
        msg=' '.join(((r.stdout or '')+' '+(r.stderr or '')).split())[:160]
        logged=r.returncode==0 and bool(re.search(r'logged in',msg,re.I)) and not re.search(r'not logged',msg,re.I)
        if not logged:out['login']=(False,(msg or 'niet aangemeld')+' — klik op Aanmelden…');return out
        out['login']=(True,msg)
    except (OSError,ValueError,subprocess.TimeoutExpired) as e:out['login']=(False,str(e)[:160]);return out
    if not task:return out
    with tempfile.TemporaryDirectory(prefix='ns-codex-test-') as tmp:
        t0=time.monotonic()
        text,fail=docs.run_codex(nsw.codex_argv,exe,'Connection test from Night Shift. Do not use any tools. Reply with exactly: OK',tmp,(),180,Path(tmp)/'answer.txt')
        secs=round(time.monotonic()-t0)
        if fail:out['task']=(False,fail[:200])
        elif 'OK' in text.upper():out['task']=(True,f'antwoord ontvangen in {secs} s')
        else:out['task']=(False,f'onverwacht antwoord in {secs} s: {text[:80]!r}')
    return out

class NightShiftPanel:
    def __init__(self,app,p):
        self.app=app;self.root=app.root;self.p=p;self.control=ncontrol.Control();self.runs=self.control.runs;self.current=None;self.child=None;self.preview=None;self.last_log=None;self.api=None;self.last_pump=0.0;self.bootstrap=None;self.bootstrap_path=None
        self.prefs=self.load_prefs();self.compact_output=tk.BooleanVar(value=self.prefs.get("compact_output") is True);self.mcp_selection=self.prefs.get("mcp",{});self.plan=self.prefs['sessions'] if isinstance(self.prefs.get('sessions'),list) else [];self.ui_queue=queue.Queue();self.model_tags={};self.model_meta={};self.model_infos={};self.gpu_total=None;self.kv_cache_type='f16';self.last_dialog=None
        self.selected_run=tk.StringVar();self.project=tk.StringVar(value=self.prefs.get('project') or '');self.hours=tk.StringVar(value=str(self.prefs.get('hours',12)));self.cycles=tk.StringVar(value=str(self.prefs.get('cycles',0)));self.actions=tk.StringVar(value=str(self.prefs.get('actions',ACTIONS)));self.model=tk.StringVar(value=self.prefs.get('model') or MODEL);self.ctx=tk.StringVar(value=str(self.prefs.get('num_ctx',CTX)));self.model_info=tk.StringVar(value='Modellijst ophalen…');self.packages=tk.StringVar(value=self.prefs.get('packages',''));self.model_pkgs=tk.BooleanVar(value=self.prefs.get('allow_model_packages',True));self.compact=tk.StringVar(value=str(self.prefs.get('auto_compact',COMPACT_DEFAULT)));self.allow_cmds=tk.BooleanVar(value=self.prefs.get('allow_commands',True));self.cmd_net=tk.BooleanVar(value=self.prefs.get('command_network',True));self.allow_fetch=tk.BooleanVar(value=self.prefs.get('allow_fetch',True));self.routes=tk.StringVar(value=self.prefs.get('routes','/'))
        self.preset=tk.StringVar(value=self.prefs.get('preset') if self.prefs.get('preset') in pr.all_presets() else 'static-site');self.profile_overrides=self.prefs.get('profile_overrides') if isinstance(self.prefs.get('profile_overrides'),dict) else {};self.boot_label=tk.StringVar(value='geen bootstrap geladen');self.restore_bootstrap_ref();self.profile_info=tk.StringVar(value='')
        roles=self.prefs.get('models') or {};self.reviewer=tk.StringVar(value='');self.escalation=tk.StringVar(value=CODEX_LABEL if roles.get('escalation')=='codex' else roles.get('escalation',''));cx=self.prefs.get('codex') or {};self.codex_ok=tk.BooleanVar(value=bool(cx.get('enabled')));self.codex_max=tk.StringVar(value=str(cx.get('max_runs',3)));self.codex_proactive=tk.BooleanVar(value=bool(cx.get('proactive',True)));self.codex_workorder=tk.BooleanVar(value=cx.get('workorder',True) is not False);self.codex_workorder_max=tk.StringVar(value=str(cx.get('workorder_max',30)));self.codex_command=tk.StringVar(value=str(cx.get('command') or ''));self.codex_repair=tk.StringVar(value=REPAIR_LABELS.get(cx.get('repair'),REPAIR_LABELS['advies']));self.codex_path=None;self.codex_info=tk.StringVar(value='');self.esc_after=tk.StringVar(value=str(roles.get('escalation_after',3)));self.vision_model=tk.StringVar(value='')
        self.auto_ctx=tk.BooleanVar(value=bool((self.prefs.get('perf') or {}).get('auto_ctx')));self.plugins=tk.BooleanVar(value=bool(self.prefs.get('plugins')));self.api_enabled=tk.BooleanVar(value=bool(self.prefs.get('api_enabled')));self.api_port=tk.StringVar(value=str(self.prefs.get('api_port',8765)));self.auto_resume=tk.BooleanVar(value=self.prefs.get('auto_resume',True));self.api_status=tk.StringVar(value='API uit')
        self.downloads=tk.BooleanVar(value=False);self.vision=tk.BooleanVar(value=False);self.think=tk.BooleanVar(value=False);self.autoscroll=tk.BooleanVar(value=True)
        self.ui_error=tk.StringVar(value='');self.goal_count=tk.StringVar(value='')
        self.reset_views(clear=False)
        s=ttk.Style()
        s.configure('Dense.Treeview',background=PANEL,fieldbackground=PANEL,foreground=FG,rowheight=22,borderwidth=0,font=('Segoe UI',9));s.configure('Dense.Treeview.Heading',background='#22324a',foreground=FG,padding=4,font=('Segoe UI',9,'bold'));s.map('Dense.Treeview',background=[('selected','#4055a1')])
        s.configure('Inner.TNotebook',background=PANEL,borderwidth=0);s.configure('Inner.TNotebook.Tab',background='#1b2740',foreground=MUTED,padding=(10,5));s.map('Inner.TNotebook.Tab',background=[('selected','#28395b')],foreground=[('selected',FG)])
        s.configure('TPanedwindow',background=BG)
        self.build_layout(app,p)
        self.refresh_runs()
        try:
            lock=json_read(self.runs/'active.lock');lp=Path(lock['run'])
            if lp.parent.resolve()==self.runs.resolve() and lp.is_dir():self.current=lp;self.selected_run.set(lp.name)
        except (OSError,ValueError,KeyError):pass
        self.preset_changed(save=False);self.load_models();self.load_gpu();self.root.after(500,self.tick)
        if self.api_enabled.get():self.root.after(300,self.toggle_api)
        if self.auto_resume.get():self.root.after(4000,self.try_auto_resume)
    # ---------- layout: project overview first; setup and technical telemetry stay available on demand
    def build_layout(self,app,p):
        top=ttk.Frame(p);top.pack(fill='x')
        ttk.Label(top,text='PROJECTOVERZICHT',font=('Segoe UI',18,'bold')).pack(side='left');ttk.Label(top,text=f'   NIGHT SHIFT · V{VERSION}',style='Muted.TLabel').pack(side='left',anchor='s',pady=(0,4))
        self.badge=ttk.Label(top,text='GEREED',foreground=ACC,font=('Segoe UI',12,'bold'));self.badge.pack(side='right',padx=(10,0))
        b=ttk.Button(top,text='Runverloop bekijken',command=lambda:self.show_details('Live'));b.pack(side='right',padx=3);self.details_btn=b
        ttk.Button(top,text='Mission Control (V2)',command=self.open_v2).pack(side='right',padx=3)
        b=ttk.Button(top,text='Instellingen verbergen',command=self.toggle_config);b.pack(side='right',padx=3);self.toggle_btn=b
        strip=ttk.Frame(p);strip.pack(fill='x',pady=(6,8));self.metric_vars={k:tk.StringVar(value='—') for k in ('phase','cycle','time','tokens','speed','context','session','last_good','model')}
        self.overview_vars={k:tk.StringVar(value='—') for k in ('project','focus','progress','budget')}
        for i,(k,title) in enumerate([('project','PROJECT'),('focus','WAAR WORDT AAN GEWERKT'),('progress','MIJLPALEN'),('budget','ACTIEVE LOOPTIJD')]):
            strip.columnconfigure(i,weight=(2 if k=='project' else 3))
            f=ttk.Frame(strip,style='Card.TFrame',padding=(12,8));f.grid(row=0,column=i,sticky='nsew',padx=3)
            ttk.Label(f,text=title,style='CardMuted.TLabel',font=('Segoe UI',8,'bold')).pack(anchor='w')
            ttk.Label(f,textvariable=self.overview_vars[k],style='Card.TLabel',foreground=ACC,font=('Segoe UI',11,'bold'),wraplength=460).pack(anchor='w',pady=(3,0))
        self.paned=ttk.PanedWindow(p,orient='horizontal');self.paned.pack(fill='both',expand=True)
        left=ttk.Frame(self.paned,style='Card.TFrame',padding=10);mid=ttk.Frame(self.paned,style='Card.TFrame',padding=10);right=ttk.Frame(self.paned,style='Card.TFrame',padding=10)
        self.left=left;self.config_visible=True;self.paned.add(left,weight=3);self.paned.add(mid,weight=4);self.paned.add(right,weight=5)
        self.stepper=ttk.Frame(left,style='Card.TFrame');self.stepper.pack(side='top',fill='x',pady=(0,6))
        footer=ttk.Frame(left,style='Card.TFrame');footer.pack(side='bottom',fill='x');body=self.scrollable(left)
        self.build_setup(app,body,footer);self.build_progress(app,mid);self.build_preview(right)
        ttk.Label(p,textvariable=self.ui_error,foreground=RED).pack(anchor='w')
        self.build_details()
    STEP_INFO={'Project':'Waar staat je project en wat voor soort project is het? Een bootstrap vult alle stappen in één keer.',
               'Doel en sessies':'Wat moet er gebouwd worden? Splits het in sessies met controleerbare doelen; je kunt per sessie een referentieafbeelding meegeven.',
               'Wie doet het werk':'Het hoofdmodel schrijft de code. LoRA\'s, MCP-tools en Codex zijn optionele hulp. De standaardinstellingen zijn meestal goed.',
               'Looptijd en starten':'Kies hoe lang Night Shift mag werken, lees de samenvatting en druk op START.'}
    def section(self,parent,number,title):
        """One onboarding step: its own page (only the chosen step is visible), with a readiness mark."""
        page=ttk.Frame(parent,style='Card.TFrame');v=tk.StringVar(value='')
        ttk.Label(page,text=f'Stap {number} · {title}',style='Card.TLabel',font=('Segoe UI',13,'bold')).pack(anchor='w',pady=(2,0))
        info=ttk.Label(page,text=self.STEP_INFO.get(title,''),style='CardMuted.TLabel',wraplength=420);info.pack(anchor='w',pady=(0,6));self.wrap_labels.append(info)
        ttk.Label(page,textvariable=v,style='Card.TLabel',foreground=WARN,wraplength=420).pack(anchor='w')
        self.sec_marks.append(v);self.steps.append({'page':page,'title':title,'mark':v});return page
    STEP_ORDER=(0,2,1,3)  # shown as: Project, Doel en sessies, Wie doet het werk, Looptijd en starten (sec_marks keep cfg_status order)
    def build_stepper(self):
        for w in self.stepper.winfo_children():w.destroy()
        self.step_buttons=[]
        for col,idx in enumerate(self.STEP_ORDER):
            self.stepper.columnconfigure(col,weight=1)
            b=ttk.Button(self.stepper,command=lambda n=col:self.show_step(n));b.grid(row=0,column=col,sticky='ew',padx=2);self.step_buttons.append(b)
        nav=ttk.Frame(self.stepper,style='Card.TFrame');nav.grid(row=1,column=0,columnspan=len(self.STEP_ORDER),sticky='ew',pady=(4,0))
        self.prev_btn=ttk.Button(nav,text='◂ Vorige',command=lambda:self.show_step(self.step_no-1));self.prev_btn.pack(side='left')
        self.next_btn=ttk.Button(nav,text='Volgende ▸',style='Primary.TButton',command=lambda:self.show_step(self.step_no+1));self.next_btn.pack(side='right')
        self.step_no=0;self.show_step(0)
    def show_step(self,n):
        n=max(0,min(len(self.STEP_ORDER)-1,n));self.step_no=n
        for st in self.steps:st['page'].pack_forget()
        self.steps[self.STEP_ORDER[n]]['page'].pack(fill='both',expand=True)
        self.refresh_stepper()
        try:self.setup_canvas.yview_moveto(0)
        except Exception:pass
        self.prev_btn.state(['disabled'] if n==0 else ['!disabled'])
        self.next_btn.configure(text='Volgende ▸' if n<len(self.STEP_ORDER)-1 else 'Klaar — druk op START');self.next_btn.state(['disabled'] if n==len(self.STEP_ORDER)-1 else ['!disabled'])
    def refresh_stepper(self):
        if not getattr(self,'step_buttons',None):return
        for col,(b,idx) in enumerate(zip(self.step_buttons,self.STEP_ORDER)):
            st=self.steps[idx];mark='✓' if not st['mark'].get() else '•'
            b.configure(text=f'{mark} {col+1}. {st["title"]}',style='Primary.TButton' if col==self.step_no else 'TButton')
    def scrollable(self,parent):
        """A vertically scrolling area (canvas + frame + scrollbar, mouse wheel while the pointer is over it)."""
        canvas=tk.Canvas(parent,bg=PANEL,highlightthickness=0,borderwidth=0);sb=ttk.Scrollbar(parent,orient='vertical',command=canvas.yview);canvas.configure(yscrollcommand=sb.set)
        sb.pack(side='right',fill='y');canvas.pack(side='left',fill='both',expand=True)
        body=ttk.Frame(canvas,style='Card.TFrame');win=canvas.create_window((0,0),window=body,anchor='nw')
        body.bind('<Configure>',lambda _e:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(win,width=e.width))
        def wheel(e):
            if isinstance(e.widget,(ttk.Treeview,tk.Text)):return  # lists and text boxes scroll themselves
            step=-1 if (getattr(e,'delta',0) or 0)>0 or getattr(e,'num',0)==4 else 1
            canvas.yview_scroll(step,'units')
        def on(_e):
            for seq in ('<MouseWheel>','<Button-4>','<Button-5>'):canvas.bind_all(seq,wheel)
        def off(_e):
            for seq in ('<MouseWheel>','<Button-4>','<Button-5>'):canvas.unbind_all(seq)
        canvas.bind('<Enter>',on);canvas.bind('<Leave>',off);self.setup_canvas=canvas
        return body
    def build_setup(self,app,left,footer=None):
        footer=footer or left
        self.wrap_labels=[];left.bind('<Configure>',lambda e:[l.configure(wraplength=max(200,e.width-40)) for l in self.wrap_labels],add='+')
        self.sec_marks=[];self.steps=[];body=left
        left=self.section(body,'1','Project')
        br=ttk.Frame(left,style='Card.TFrame');br.pack(fill='x');app.btn(br,'Bootstrap importeren…',self.import_bootstrap);ttk.Label(br,textvariable=self.boot_label,style='CardMuted.TLabel',wraplength=260).pack(side='left',padx=6)
        r=ttk.Frame(left,style='Card.TFrame');r.pack(fill='x',pady=(4,0));self.project_entry=ttk.Entry(r,textvariable=self.project);self.project_entry.pack(side='left',fill='x',expand=True);app.btn(r,'Bladeren',self.browse)
        pf=ttk.Frame(left,style='Card.TFrame');pf.pack(fill='x',pady=(4,0));ttk.Label(pf,text='Soort project',style='Card.TLabel').pack(side='left',padx=(0,4))
        self.preset_combo=ttk.Combobox(pf,textvariable=self.preset,state='readonly',width=14,values=pr.preset_names());self.preset_combo.pack(side='left');self.preset_combo.bind('<<ComboboxSelected>>',lambda _e:self.preset_changed());app.btn(pf,'Detecteer',self.detect_profile)
        ttk.Label(left,textvariable=self.profile_info,style='CardMuted.TLabel',wraplength=420).pack(anchor='w')
        self.direct_work=tk.BooleanVar(value=bool(self.prefs.get('direct_work',False)))
        ttk.Checkbutton(left,text='Direct in deze projectmap werken',variable=self.direct_work,command=self.save_prefs).pack(anchor='w',pady=(6,0))
        ttk.Label(left,text='Aan: wijzigingen direct in je map, met back-up bij de start. Uit: werken in een kopie.',style='CardMuted.TLabel',wraplength=420).pack(anchor='w')
        kb=ttk.LabelFrame(left,text='Projectkennis (.nightshift)',padding=6);kb.pack(fill='x',pady=(8,0))
        self.wrap_labels.append(ttk.Label(kb,text='Codex houdt hier de documentatie bij (projectoverzicht, ontwerpbrief, voortgang en samenvatting per sessie). Night Shift leest die bij elke sessie in plaats van het hele project opnieuw te verkennen. In de projectbrief zet jij de feiten: alleen wat daar staat mag het model als inhoud gebruiken.',style='CardMuted.TLabel',wraplength=420));self.wrap_labels[-1].pack(anchor='w')
        kr=ttk.Frame(kb,style='Card.TFrame');kr.pack(anchor='w',pady=(4,0))
        ttk.Button(kr,text='Projectbrief (feiten) bewerken…',command=self.open_project_brief).pack(side='left')
        ttk.Button(kr,text='Documentatiemap openen',command=self.open_docs_folder).pack(side='left',padx=4)
        left=self.section(body,'3','Wie doet het werk')
        main_box=ttk.LabelFrame(left,text='A · Hoofdmodel — schrijft de code',padding=6);main_box.pack(fill='x',pady=(6,0))
        mr=ttk.Frame(main_box,style='Card.TFrame');mr.pack(fill='x')
        self.model_combo=ttk.Combobox(mr,textvariable=self.model,state='readonly',width=30);self.model_combo.pack(side='left',fill='x',expand=True);self.model_combo['values']=[self.model.get()];self.model_combo.bind('<<ComboboxSelected>>',lambda _e:self.model_selected());app.btn(mr,'Vernieuwen',self.load_models)
        self.model_label=ttk.Label(main_box,textvariable=self.model_info,style='CardMuted.TLabel',wraplength=340);self.model_label.pack(anchor='w',pady=(2,0))
        cr=ttk.Frame(main_box,style='Card.TFrame');cr.pack(fill='x',pady=(6,0));ttk.Label(cr,text='Context',style='Card.TLabel').pack(side='left',padx=(0,4))
        self.ctx_combo=ttk.Combobox(cr,textvariable=self.ctx,state='readonly',width=10,values=[str(x) for x in CTX_CHOICES]);self.ctx_combo.pack(side='left');self.ctx_combo.bind('<<ComboboxSelected>>',lambda _e:self.update_model_info())
        ttk.Checkbutton(cr,text='automatisch verlagen als het niet in het VRAM past',variable=self.auto_ctx,command=self.update_ctx_info).pack(side='left',padx=6)
        self.ctx_info=tk.StringVar(value='');self.ctx_label=ttk.Label(main_box,textvariable=self.ctx_info,style='CardMuted.TLabel',wraplength=340);self.ctx_label.pack(anchor='w')
        ttk.Checkbutton(main_box,text='Caveman · korte modeltoelichting',variable=self.compact_output,command=self.save_prefs).pack(anchor='w')
        adaptive_row=ttk.LabelFrame(left,text='B · LoRA\'s (automatisch per taak)',padding=6);adaptive_row.pack(fill='x',pady=(6,0))
        self.wrap_labels.append(ttk.Label(adaptive_row,text='Night Shift kiest per verzoek zelf welke ingeschakelde LoRA bij de taak past. Laden en uitladen gaat automatisch; afbeeldingen blijven bij het hoofdmodel.',style='CardMuted.TLabel',wraplength=340));self.wrap_labels[-1].pack(anchor='w')
        self.adaptive_status=tk.StringVar(value='Adaptive instellingen laden…')
        self.wrap_labels.append(ttk.Label(adaptive_row,textvariable=self.adaptive_status,style='Card.TLabel',wraplength=340));self.wrap_labels[-1].pack(anchor='w',pady=(4,2))
        lb=ttk.Frame(adaptive_row,style='Card.TFrame');lb.pack(anchor='w')
        ttk.Button(lb,text='LoRA\'s kiezen en aan/uit zetten…',command=self.open_installed_loras).pack(side='left')
        ttk.Button(lb,text='Runtime-instellingen…',command=lambda:__import__('nightshift_adaptive_ui').open_settings(self.root)).pack(side='left',padx=4)
        mcp_box=ttk.LabelFrame(left,text='C · MCP-tools (optioneel)',padding=6);mcp_box.pack(fill='x',pady=(6,0))
        self.wrap_labels.append(ttk.Label(mcp_box,text='Bijvoorbeeld een browser of beeldbank. Werken samen met welk model er ook antwoordt (hoofdmodel of LoRA). Elke aanroep wordt als bewijs bewaard.',style='CardMuted.TLabel',wraplength=340));self.wrap_labels[-1].pack(anchor='w')
        self.mcp_status=tk.StringVar(value='')
        self.wrap_labels.append(ttk.Label(mcp_box,textvariable=self.mcp_status,style='Card.TLabel',wraplength=340));self.wrap_labels[-1].pack(anchor='w',pady=(4,2))
        ttk.Button(mcp_box,text='MCP-tools voor dit project kiezen…',command=lambda:__import__("nightshift_mcp_ui").project_tools(self)).pack(anchor="w")
        help_box=ttk.LabelFrame(left,text='D · Hulp bij vastlopen (optioneel)',padding=6);help_box.pack(fill='x',pady=(6,0))
        rr=ttk.Frame(help_box,style='Card.TFrame');rr.pack(fill='x');ttk.Label(rr,text='Reserve',style='Card.TLabel').pack(side='left',padx=(0,4))
        self.reserve_combo=ttk.Combobox(rr,textvariable=self.escalation,width=22,values=['',CODEX_LABEL]);self.reserve_combo.pack(side='left');self.reserve_combo.bind('<<ComboboxSelected>>',lambda _e:self.reserve_selected());self.role_combos=[self.reserve_combo]
        ttk.Label(rr,text='na',style='Card.TLabel').pack(side='left',padx=(6,2));ttk.Spinbox(rr,from_=1,to=20,textvariable=self.esc_after,width=3).pack(side='left');ttk.Label(rr,text='cycli vast',style='Card.TLabel').pack(side='left',padx=2)
        codex_actions=ttk.Frame(help_box,style='Card.TFrame');codex_actions.pack(fill='x',pady=(5,2))
        ttk.Button(codex_actions,text='Codex-verbinding…',command=self.configure_codex).pack(side='left')
        ttk.Button(codex_actions,text='Codex-resultaten',command=lambda:self.show_details('Codex')).pack(side='left',padx=4)
        self.reserve_help=ttk.Label(help_box,text='',style='CardMuted.TLabel',wraplength=340);self.reserve_help.pack(anchor='w')
        self.codex_row=ttk.Frame(help_box,style='Card.TFrame');self.codex_visible=False
        ttk.Checkbutton(self.codex_row,text='Codex mag bijspringen: draait op deze pc buiten Docker, met je ChatGPT-login',variable=self.codex_ok,command=self.save_prefs).pack(anchor='w')
        acc=ttk.Frame(self.codex_row,style='Card.TFrame');acc.pack(anchor='w',padx=(20,0));ttk.Label(acc,text='Wat Codex mag als een sessie vastzit:',style='Card.TLabel').pack(anchor='w')
        for key in ('advies','projectmap','volledig'):
            ttk.Radiobutton(acc,text=REPAIR_SHORT[key],value=REPAIR_LABELS[key],variable=self.codex_repair,command=lambda:(self.reserve_changed(save=False),self.save_prefs())).pack(anchor='w')
        cm=ttk.Frame(self.codex_row,style='Card.TFrame');cm.pack(anchor='w');ttk.Label(cm,text='maximaal',style='Card.TLabel').pack(side='left');ttk.Spinbox(cm,from_=1,to=10,textvariable=self.codex_max,width=3).pack(side='left',padx=3);ttk.Label(cm,text='keer per run',style='Card.TLabel').pack(side='left')
        ttk.Label(self.codex_row,textvariable=self.codex_info,style='CardMuted.TLabel',wraplength=340).pack(anchor='w')
        self.reserve_changed(save=False)
        left=self.section(body,'2','Doel en sessies')
        gl=ttk.Frame(left,style='Card.TFrame');gl.pack(fill='x');self.goal_summary=tk.StringVar(value='');ttk.Label(gl,textvariable=self.goal_summary,style='Card.TLabel',wraplength=250).pack(side='left',fill='x',expand=True)
        app.btn(gl,'Bekijken / bewerken…',self.edit_goal);app.btn(gl,'Laden…',self.load_goal)
        holder=ttk.Frame(left,style='Card.TFrame')  # never packed: the goal text lives here and is edited in a dialog
        self.goal=tk.Text(holder,height=4,bg=BG,fg=FG,insertbackground=FG,wrap='word',font=('Segoe UI',10),relief='flat',undo=True);self.goal.pack()
        self.goal.insert('1.0',self.prefs.get('goal') if isinstance(self.prefs.get('goal'),str) and self.prefs.get('goal').strip() else GOAL)
        sl=ttk.Frame(left,style='Card.TFrame');sl.pack(fill='x',pady=(6,0));self.plan_count=tk.StringVar();ttk.Label(sl,textvariable=self.plan_count,style='CardMuted.TLabel').pack(side='left')
        self.plan_tree=self.tree(left,('#','Sessie','Criteria'),(30,300,60),expand=False);self.plan_tree.configure(height=6);self.plan_tree.bind('<Double-1>',lambda _e:self.plan_edit())
        pb=ttk.Frame(left,style='Card.TFrame');pb.pack(fill='x',pady=(3,0))
        for text,fn in (('+ Sessie',self.plan_add),('Bewerken',self.plan_edit),('Verwijderen',self.plan_delete),('↑',lambda:self.plan_move(-1)),('↓',lambda:self.plan_move(1))):app.btn(pb,text,fn)
        self.refresh_plan();self.count_goal()
        left=self.section(body,'4','Looptijd en starten')
        plan_box=ttk.LabelFrame(left,text='Zo werkt deze run als je op Start drukt',padding=6);plan_box.pack(fill='x',pady=(2,6))
        self.start_plan=tk.StringVar(value='')
        plan_label=ttk.Label(plan_box,textvariable=self.start_plan,style='Card.TLabel',wraplength=340,justify='left');plan_label.pack(anchor='w')
        self.wrap_labels.append(plan_label)
        ttk.Checkbutton(left,text='Docker-images en project-dependencies mogen gedownload worden',variable=self.downloads).pack(anchor='w')
        self.more_btn=ttk.Button(left,text='▸ Meer opties',command=self.toggle_more);self.more_btn.pack(anchor='w',pady=(4,0))
        self.more=ttk.Frame(left,style='Card.TFrame',padding=(8,2));self.more_visible=False;self.build_more(app,self.more)
        duration=ttk.Frame(left,style='Card.TFrame');duration.pack(fill='x',pady=(10,0),before=plan_box)
        ttk.Label(duration,text='Hoe lang mag de volgende run werken?',style='Card.TLabel',font=('Segoe UI',11,'bold')).pack(anchor='w')
        choices=ttk.Frame(duration,style='Card.TFrame');choices.pack(fill='x',pady=(6,4))
        self.duration_buttons={}
        for column in range(3):choices.columnconfigure(column,weight=1)
        for index,hours in enumerate((2,4,6,8,12,24)):
            button=ttk.Button(choices,text=f'{hours} uur',width=7,command=lambda value=hours:self.choose_duration(value))
            button.grid(row=index//3,column=index%3,sticky='ew',padx=(0,4),pady=2);self.duration_buttons[hours]=button
        self.duration_summary=tk.StringVar()
        summary_label=ttk.Label(duration,textvariable=self.duration_summary,style='CardMuted.TLabel',wraplength=380);summary_label.pack(anchor='w')
        stop_label=ttk.Label(duration,text='Stopt eerder bij afgeronde doelen, een fout of jouw stopverzoek.',style='CardMuted.TLabel',wraplength=380);stop_label.pack(anchor='w')
        duration.bind('<Configure>',lambda e:[label.configure(wraplength=max(180,e.width-12)) for label in (summary_label,stop_label)])
        self.hours.trace_add('write',lambda *_:self.refresh_duration())
        self.cycles.trace_add('write',lambda *_:self.refresh_duration())
        self.refresh_duration()
        self.start_plan_short=tk.StringVar(value='')
        short_label=ttk.Label(footer,textvariable=self.start_plan_short,style='Card.TLabel',wraplength=380,justify='left');short_label.pack(anchor='w',pady=(8,0))
        footer.bind('<Configure>',lambda e:short_label.configure(wraplength=max(180,e.width-12)),add='+')
        self.refresh_start_plan()
        self.ready_info=tk.StringVar(value='');self.ready_label=ttk.Label(footer,textvariable=self.ready_info,style='Card.TLabel',wraplength=420);self.ready_label.pack(anchor='w',pady=(8,0))
        bar=ttk.Frame(footer,style='Card.TFrame');bar.pack(fill='x',pady=(4,0));self.start_btn=app.btn(bar,'START NIGHT SHIFT',self.start,True);self.stop_btn=app.btn(bar,'Stop',self.stop);self.stop_btn.state(['disabled'])
        self.start_bar=bar
        self.build_stepper()
    def open_project_brief(self):
        import nightshift_docs as docs
        p=Path(self.project.get().strip()) if self.project.get().strip() else None
        if not p or not p.is_dir():messagebox.showinfo('Projectbrief','Kies eerst een bestaande projectmap.');return
        try:f=docs.ensure_brief(p);os.startfile(str(f))
        except OSError as e:messagebox.showerror('Projectbrief',str(e))
    def open_docs_folder(self):
        import nightshift_docs as docs
        p=Path(self.project.get().strip()) if self.project.get().strip() else None
        if not p or not p.is_dir():messagebox.showinfo('Documentatie','Kies eerst een bestaande projectmap.');return
        d=docs.root(p);d.mkdir(exist_ok=True);os.startfile(str(d))
    def lora_summary(self,data=None):
        """(korte status, uitleg wat er bij Start met de LoRA's gebeurt)"""
        try:
            from nightshift_adaptive import enabled_adapters,describe
            if data is None:
                from nightshift_intelligence_service import store as adaptive_store
                data=adaptive_store()
            cfg=data.get('settings','adaptive',{}) or {}
            active=enabled_adapters(data,cfg)
        except Exception as e:
            return ('LoRA-status onbekend: '+type(e).__name__,'LoRA: status kon niet worden gelezen; het hoofdmodel doet al het werk.')
        if cfg.get('mode')!='automatic':
            return ('LoRA-gebruik staat uit',"LoRA: uit. Het hoofdmodel doet al het werk.")
        if not active:
            return ('Geen LoRA ingeschakeld · zet er één aan in Intelligence → Geïnstalleerd',"LoRA: geen ingeschakeld. Het hoofdmodel doet al het werk.")
        names='\n'.join(f'• {a["label"]} — {describe(a)}' for a in active)
        return (f'Automatisch · {len(active)} LoRA(s) ingeschakeld:\n{names}',
                f'LoRA: automatisch. Per modelverzoek kiest Night Shift zelf de passende LoRA ({", ".join(a["label"] for a in active)}) of het hoofdmodel. Bij een LoRA laadt de LoRA-server op de GPU en wordt het Ollama-model uitgeladen. Is het hoofdmodel weer nodig, bijvoorbeeld voor beelden, dan wordt de LoRA-server uitgeladen. Faalt de LoRA-server, dan gaat de run verder met het hoofdmodel.')
    def open_installed_loras(self):
        try:
            self.app.tabs.select(self.app.pages['Intelligence'])
            center=getattr(self.app,'intelligence_center',None)
            if center:center.refresh_installed();center.book.select(center.pages['Geïnstalleerd'])
        except Exception as e:
            messagebox.showinfo('LoRA',f'Open Intelligence → Geïnstalleerd ({type(e).__name__})')
    def mcp_summary(self):
        sel=getattr(self,'mcp_selection',{}) or {}
        tools=[f'{s}/{t}' for s,ts in sel.items() for t in ts]
        if not tools:return ('Geen MCP-tools gekozen voor dit project.','MCP-tools: geen. Het model werkt alleen met bestanden, tests en de ingebouwde browsercontrole.')
        short=', '.join(tools[:6])+(f' en {len(tools)-6} meer' if len(tools)>6 else '')
        return (f'{len(tools)} tool(s) gekozen: {short}',f'MCP-tools: {short}. Bij Start controleert Night Shift of ze bereikbaar zijn. Het model, hoofdmodel of LoRA, roept ze aan met mcp_list/mcp_call. Elke uitkomst wordt als bewijs in de run bewaard.')
    def refresh_start_plan(self):
        try:
            if hasattr(self,'mcp_status'):self.mcp_status.set(self.mcp_summary()[0])
            codex=self.escalation.get().strip()==CODEX_LABEL
            if codex and self.codex_ok.get():help_line=f'Hulp: zit een sessie {self.esc_after.get()} cycli vast, dan geeft Codex alleen-lezen advies (max. {self.codex_max.get()}×). Het hoofdmodel voert het uit.'
            elif codex:help_line='Hulp: Codex is gekozen maar niet ingeschakeld. Vink "Codex mag bijspringen" aan, anders is er geen hulp.'
            elif self.escalation.get().strip():help_line=f'Hulp: reservemodel {self.escalation.get().strip()} neemt het over na {self.esc_after.get()} cycli vast.'
            else:help_line='Hulp: geen reserve. Het hoofdmodel blijft het zelf proberen.'
            where='direct in je projectmap (met back-up)' if self.direct_work.get() else 'in een kopie van je project'
            lines=[f'1. Hoofdmodel {self.model.get() or "?"} (context {self.ctx.get()}) schrijft de code, {where}.',
                   '2. '+self.lora_summary()[1],'3. '+self.mcp_summary()[1],'4. '+help_line,
                   f'5. Controle: elke wijziging wordt getest in Docker ({self.preset.get() or "profiel"}) plus browsercontrole. Alleen geslaagde stappen tellen.']
            self.start_plan.set('\n'.join(lines))
            lora=self.lora_summary()[0].split('\n')[0].split(' · ')[0]
            mcpn=sum(len(t) for t in (getattr(self,'mcp_selection',{}) or {}).values())
            self.start_plan_short.set(f'Bij Start: {self.model.get() or "?"} schrijft · LoRA {lora.lower()} · {mcpn} MCP-tool(s) · '+('Codex-hulp' if codex and self.codex_ok.get() else 'geen hulp')+' — details bij stap 4')
        except Exception as e:
            self.start_plan.set(f'Overzicht kon niet worden opgebouwd: {type(e).__name__}')
    def choose_duration(self,hours):
        self.hours.set(str(hours))
        self.cycles.set('0')
        self.save_prefs()
    def refresh_duration(self):
        try:
            hours=float(self.hours.get().replace(',','.'))
            cycles=int(self.cycles.get() or 0)
        except ValueError:
            self.duration_summary.set('Kies een geldige looptijd.')
            return
        for value,button in self.duration_buttons.items():
            button.configure(text=('✓ ' if value==hours else '')+f'{value} uur')
        rounds=f' · ook maximaal {cycles} werkrondes' if cycles else ' · werkrondes zonder aparte limiet'
        self.duration_summary.set(f'Volgende run · maximaal {hours:g} uur actieve werktijd'+rounds)
    def build_more(self,app,f):
        def row():r=ttk.Frame(f,style='Card.TFrame');r.pack(fill='x',pady=2);return r
        ttk.Label(f,text='Pagina’s die de browser controleert (komma-gescheiden)',style='CardMuted.TLabel').pack(anchor='w');ttk.Entry(f,textvariable=self.routes).pack(fill='x')
        ttk.Label(f,text='Extra packages vooraf (alleen in de kopie)',style='CardMuted.TLabel').pack(anchor='w',pady=(4,0));ttk.Entry(f,textvariable=self.packages).pack(fill='x')
        r=row();ttk.Label(r,text='Extra rondelimiet (0 = uit)',style='Card.TLabel').pack(side='left',padx=(6,0));ttk.Spinbox(r,from_=0,to=MAX_CYCLES,textvariable=self.cycles,width=4).pack(side='left',padx=4);ttk.Label(r,text='Acties/cyclus',style='Card.TLabel').pack(side='left',padx=(6,0));ttk.Spinbox(r,from_=5,to=MAX_ACTIONS,textvariable=self.actions,width=4).pack(side='left',padx=4)
        r=row();ttk.Label(r,text='Gesprek samenvatten bij % context (0 = uit)',style='Card.TLabel').pack(side='left');ttk.Spinbox(r,from_=0,to=95,increment=5,textvariable=self.compact,width=4).pack(side='left',padx=4);ttk.Checkbutton(r,text='denkstappen (think)',variable=self.think).pack(side='left',padx=6)
        ttk.Checkbutton(f,text='Model mag commando’s draaien in zijn sandbox',variable=self.allow_cmds).pack(anchor='w');ttk.Checkbutton(f,text='… met internet (packages, documentatie)',variable=self.cmd_net).pack(anchor='w',padx=(18,0))
        ttk.Checkbutton(f,text=f'Model mag zelf packages toevoegen (max. {MAX_MODEL_PACKAGES})',variable=self.model_pkgs).pack(anchor='w');ttk.Checkbutton(f,text='Model mag documentatie op het web lezen',variable=self.allow_fetch).pack(anchor='w');ttk.Checkbutton(f,text='Plugins laden',variable=self.plugins).pack(anchor='w')
        r=row()
        for text,fn in (('Profiel bewerken…',self.edit_profile),('Bootstrap exporteren…',self.export_bootstrap),('Ideeën → wachtrij…',self.queue_ideas),('Plan leegmaken',self.plan_clear)):app.btn(r,text,fn)
    def toggle_more(self):
        if self.more_visible:self.more.pack_forget();self.more_btn.configure(text='▸ Meer opties')
        else:self.more.pack(fill='x',after=self.more_btn);self.more_btn.configure(text='▾ Minder opties')
        self.more_visible=not self.more_visible
    def build_progress(self,app,mid):
        ttk.Label(mid,text='VOORTGANG',style='CardMuted.TLabel',font=('Segoe UI',9,'bold')).pack(anchor='w')
        row=ttk.Frame(mid,style='Card.TFrame');row.pack(fill='x',pady=(4,0));ttk.Label(row,text='Run',style='Card.TLabel').pack(side='left',padx=(0,6));self.combo=ttk.Combobox(row,textvariable=self.selected_run,state='readonly');self.combo.pack(side='left',fill='x',expand=True);self.combo.bind('<<ComboboxSelected>>',lambda _:self.select());app.btn(row,'↻',self.refresh_runs)
        self.status=tk.StringVar(value='Nog geen run geselecteerd');ttk.Label(mid,textvariable=self.status,style='Card.TLabel',wraplength=520).pack(anchor='w',pady=(6,2));self.progress=ttk.Progressbar(mid,maximum=100);self.progress.pack(fill='x',pady=(0,4))
        r=ttk.Frame(mid,style='Card.TFrame');r.pack(fill='x',pady=(2,0))
        for index,(text,fn) in enumerate((('Runoverzicht',lambda:self.show_details('Overzicht')),('Exporteer run',self.export_run),('Chat / feedback',lambda:self.app.tabs.select(self.app.pages['Chat']) if 'Chat' in getattr(self.app,'pages',{}) else self.show_details('Feedback')),('Voorbeeld bekijken',self.open_preview),('Samenvatting',lambda:self.open('MORNING-REPORT.md')),('Overdracht',lambda:self.open('HANDOFF.md')),('Verdergaan',self.resume_run),('Wijzigingen toepassen',self.adopt_run))):
            if index==4:
                r=ttk.Frame(mid,style='Card.TFrame');r.pack(fill='x',pady=(4,0))
            app.btn(r,text,fn)
        mb=ttk.Menubutton(r,text='Runopties ▾');mb.pack(side='left',padx=3);menu=tk.Menu(mb,tearoff=0);mb['menu']=menu;self.run_menu=menu
        for text,fn in (('Kandidaat-map openen',lambda:self.open('candidate')),('Runmap openen',lambda:self.open('')),('Log openen',lambda:self.open('nightshift.log')),(None,None),('Vervolg op deze kandidaat',self.continue_run),('Overname terugzetten',self.restore_run),(None,None),
                        ('Sessie toevoegen aan deze run…',self.run_session_add),('Wachtende sessie bewerken…',self.run_session_edit),('Wachtende sessie verwijderen',self.run_session_delete),(None,None),('Run verwijderen…',self.delete_selected_run),('Lock controleren',self.recover_lock)):
            menu.add_separator() if text is None else menu.add_command(label=text,command=fn)
        proof=ttk.Frame(mid,style='Card.TFrame',padding=(12,8));proof.pack(fill='x',pady=(8,3))
        ttk.Label(proof,text='RESULTAAT TOT NU TOE',style='CardMuted.TLabel',font=('Segoe UI',8,'bold')).pack(anchor='w')
        self.evidence_text=tk.StringVar(value='Selecteer een run om wijzigingen en controles te zien.')
        ttk.Label(proof,textvariable=self.evidence_text,style='Card.TLabel',wraplength=850,justify='left').pack(anchor='w',pady=(4,0))
        self.build_sessions(app,mid)
    def build_preview(self,parent):
        head=ttk.Frame(parent,style='Card.TFrame');head.pack(fill='x')
        ttk.Label(head,text='VOORBEELD VAN JE PROJECT',style='CardMuted.TLabel',font=('Segoe UI',9,'bold')).pack(side='left')
        self.preview_caption=tk.StringVar(value='Na de eerste controle verschijnt hier een beeld van je project.')
        self.preview_label=ttk.Label(parent,text='Je project verschijnt hier na de eerste controle.',style='CardMuted.TLabel',anchor='center',justify='center')
        self.preview_label.pack(fill='both',expand=True,pady=(8,4))
        ttk.Label(parent,textvariable=self.preview_caption,style='CardMuted.TLabel',wraplength=700).pack(anchor='w')
        actions=ttk.Frame(parent,style='Card.TFrame');actions.pack(fill='x',pady=(6,0))
        self.app.btn(actions,'Open live website',self.open_preview,True);self.app.btn(actions,'Alle beelden',lambda:self.show_details('Screenshots'))
    def build_details(self):
        top=tk.Toplevel(self.root);top.withdraw();top.title('Night Shift — details');top.configure(bg=PANEL);top.geometry('1400x820');top.protocol('WM_DELETE_WINDOW',top.withdraw);self.details=top
        frm=ttk.Frame(top,style='Card.TFrame',padding=8);frm.pack(fill='both',expand=True)
        self.tabs=ttk.Notebook(frm,style='Inner.TNotebook');self.tabs.pack(fill='both',expand=True)
        from nightshift_report import RunOverview
        overview=self.tab('Overzicht')
        self.app.btn(overview,'Exporteer run',self.export_run,True)
        self.run_overview=RunOverview(overview,lambda:self.current)
        self.monitor=RunMonitor(self.tab('Live'),self)
        from nightshift_feedback import FeedbackTab
        self.run_feedback=FeedbackTab(self.tab('Feedback'),lambda:self.current)
        stream=self.tab('Modelstream')
        strip=ttk.Frame(stream,style='Card.TFrame');strip.pack(fill='x')
        for k,title in (('tokens','TOKENS'),('speed','SNELHEID'),('context','CONTEXT LAATSTE VERZOEK'),('last_good','LAATSTE GOEDE COMMIT')):
            f=ttk.Frame(strip,style='Card.TFrame',padding=(9,4));f.pack(side='left',padx=2,fill='x',expand=True);ttk.Label(f,text=title,style='CardMuted.TLabel',font=('Segoe UI',8)).pack(anchor='w');ttk.Label(f,textvariable=self.metric_vars[k],style='Card.TLabel',foreground=ACC).pack(anchor='w')
        self.build_live(stream);self.codex_result=self.text(self.tab('Codex'),font=('Segoe UI',11));self.build_timeline();self.build_memory();self.build_checks();self.build_qa();self.build_cycles();self.build_review();self.build_shots();self.build_perf();self.build_platform();self.build_log()
    def export_run(self):
        if not self.current:
            messagebox.showinfo('Exporteer run','Selecteer eerst een run.');return
        run=Path(self.current)
        dest=filedialog.asksaveasfilename(parent=self.root,title='Exporteer run — logs, feedback, screenshots en gecontroleerde build',initialfile=run.name+'.zip',defaultextension='.zip',filetypes=[('Runarchief','*.zip')])
        if not dest:return
        from nightshift_report import export_run
        self.status.set('Runexport wordt gemaakt…')
        def done(result,error):
            self.status.set('Export mislukt' if error else 'Run geëxporteerd')
            if error:messagebox.showerror('Export mislukt',str(error))
            else:messagebox.showinfo('Run geëxporteerd',str(result)+'\n\nBevat logs en prompts; controleer de inhoud vóór delen.')
        self.bg(lambda:export_run(run,dest),done)
    def show_details(self,tab=None):
        self.details.deiconify();self.details.lift()
        if tab is not None:
            for page in self.tabs.tabs():
                if self.tabs.tab(page,'text')==tab:
                    self.tabs.select(page);break
    def edit_goal(self):
        top=tk.Toplevel(self.root);top.title('Doel (master goal)');top.configure(bg=PANEL);top.geometry('900x700');top.transient(self.root)
        frm=ttk.Frame(top,style='Card.TFrame',padding=12);frm.pack(fill='both',expand=True)
        ttk.Label(frm,text='Het doel is de context voor alle sessies. Elke sessie heeft daarnaast een eigen doel en criteria.',style='CardMuted.TLabel').pack(anchor='w')
        t=tk.Text(frm,bg=BG,fg=FG,insertbackground=FG,wrap='word',font=('Segoe UI',10),relief='flat',undo=True);t.pack(fill='both',expand=True,pady=(6,6));t.insert('1.0',self.goal.get('1.0','end').rstrip('\n'))
        def save():
            self.goal.delete('1.0','end');self.goal.insert('1.0',t.get('1.0','end').rstrip('\n'));self.count_goal();self.save_prefs();top.destroy()
        bar=ttk.Frame(frm,style='Card.TFrame');bar.pack(fill='x');self.app.btn(bar,'Opslaan',save,True);self.app.btn(bar,'Annuleren',top.destroy)
        self.last_goal_dialog={'top':top,'text':t,'save':save};return top
    # ---------- widgets
    def tab(self,title):
        f=ttk.Frame(self.tabs,style='Card.TFrame',padding=6);self.tabs.add(f,text=title);return f
    def text(self,parent,height=None,font=('Consolas',9)):
        f=ttk.Frame(parent,style='Card.TFrame');f.pack(fill='both',expand=height is None,pady=(4,0))
        t=tk.Text(f,bg=TEXTBG,fg='#c8d6ec',insertbackground=FG,font=font,wrap='word',relief='flat',state='disabled',**({'height':height} if height else {}));sb=ttk.Scrollbar(f,command=t.yview);t.configure(yscrollcommand=sb.set);sb.pack(side='right',fill='y');t.pack(side='left',fill='both',expand=True)
        t.tag_configure('h',foreground=ACC,font=(font[0],font[1],'bold'));t.tag_configure('err',foreground=RED);t.tag_configure('ok',foreground=GREEN);t.tag_configure('warn',foreground=WARN);t.tag_configure('muted',foreground=MUTED)
        return t
    def tree(self,parent,cols,widths,expand=True):
        f=ttk.Frame(parent,style='Card.TFrame');f.pack(fill='both',expand=expand)
        t=ttk.Treeview(f,columns=cols,show='headings',style='Dense.Treeview',selectmode='browse',height=8);y=ttk.Scrollbar(f,orient='vertical',command=t.yview);x=ttk.Scrollbar(f,orient='horizontal',command=t.xview);t.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        y.pack(side='right',fill='y');x.pack(side='bottom',fill='x');t.pack(fill='both',expand=True)
        for c,w in zip(cols,widths):t.heading(c,text=c,anchor='w');t.column(c,width=w,minwidth=40,stretch=False,anchor='w')
        for tag,color in (('err',RED),('ok',GREEN),('warn',WARN),('muted',MUTED)):t.tag_configure(tag,foreground=color)
        return t
    def set_text(self,widget,chunks,scroll=False):
        """chunks: str or list of (text, tag)."""
        if isinstance(chunks,str):chunks=[(chunks,None)]
        first,_=widget.yview();widget.configure(state='normal');widget.delete('1.0','end')
        for text,tag in chunks:widget.insert('end',text,tag) if tag else widget.insert('end',text)
        widget.configure(state='disabled')
        if scroll:widget.see('end')
        else:widget.yview_moveto(first)
    def build_live(self,parent):
        bar=ttk.Frame(parent,style='Card.TFrame');bar.pack(fill='x')
        ttk.Label(bar,text='Laatste modelverzoek',style='CardMuted.TLabel',font=('Segoe UI',10,'bold')).pack(side='left')
        self.live_who=tk.StringVar(value='');self.live_who_label=ttk.Label(bar,textvariable=self.live_who,style='CardMuted.TLabel',font=('Segoe UI',10,'bold'),foreground='#8fd3ff');self.live_who_label.pack(side='left',padx=(14,0))
        ttk.Checkbutton(bar,text='Automatisch scrollen',variable=self.autoscroll).pack(side='right')
        self.live_box=self.text(parent,font=('Consolas',10))
    def build_timeline(self):
        f=self.tab('Tijdlijn')
        self.timeline=self.tree(f,('Tijd','Cyclus','Soort','Wat','Pad','Redenering / resultaat','Tokens in→uit','Duur'),(70,52,70,150,230,760,110,60));self.timeline.column('Redenering / resultaat',stretch=True);self.timeline.bind('<<TreeviewSelect>>',lambda _e:self.show_event())
        self.event_box=self.text(f,height=10)
    def build_qa(self):
        f=self.tab('QA');self.qa_head=tk.StringVar(value='Nog geen QA-resultaat');ttk.Label(f,textvariable=self.qa_head,style='Card.TLabel',wraplength=900).pack(anchor='w')
        self.qa_tree=self.tree(f,('Route','Viewport','HTTP','Title','H1','Overflow','Zonder alt','Tekst','Geladen','Laadtijd','3D','Console'),(150,70,50,200,40,70,75,60,80,75,150,60))
        self.qa_box=self.text(f,height=11)
    def build_cycles(self):
        f=self.tab('Cycli');self.cycle_tree=self.tree(f,('Cyclus','Sessie','Commit','QA','Fouten','Criteria / review','Wijzigingen','Tokens','Duur','Notitie'),(60,50,90,50,55,110,170,90,70,480));self.cycle_tree.bind('<<TreeviewSelect>>',lambda _e:self.show_cycle())
        self.cycle_box=self.text(f,height=10)
    def build_review(self):
        f=self.tab('Review');self.review_box=self.text(f,font=('Segoe UI',10))
    def build_shots(self):
        f=self.tab('Screenshots');lf=ttk.Frame(f,style='Card.TFrame');lf.pack(side='left',fill='y')
        self.shot_list=tk.Listbox(lf,width=38,bg=TEXTBG,fg=FG,selectbackground='#4055a1',relief='flat',font=('Consolas',9));self.shot_list.pack(fill='y',expand=True);self.shot_list.bind('<<ListboxSelect>>',lambda _e:self.show_shot());self.app.btn(lf,'Openen',self.open_shot)
        self.shot_label=ttk.Label(f,text='Selecteer een screenshot',style='CardMuted.TLabel',anchor='center');self.shot_label.pack(side='left',fill='both',expand=True,padx=8)
        self.shot_label.bind('<Configure>',lambda e:self._reshow_shot(),add='+')
    def build_log(self):
        f=self.tab('Log');self.log=self.text(f)
    def toggle_config(self):
        if self.config_visible:self.paned.forget(self.left);self.toggle_btn.configure(text='Instellingen tonen')
        else:self.paned.insert(0,self.left,weight=2);self.toggle_btn.configure(text='Instellingen verbergen')
        self.config_visible=not self.config_visible
    def refresh_overview(self,cfg=None,state=None):
        cfg=cfg or {};state=state or {}
        limit=cfg.get('hours') if self.current else self.hours.get()
        used=state.get('active_seconds')
        budget=f'{limit} uur' if limit else '—'
        if used is not None:
            budget=f'{nd.fmt_seconds(used)} gebruikt · max. {budget}'
        self.overview_vars['budget'].set(budget)
        if not self.current:
            self.overview_vars['project'].set('Nog geen project geselecteerd')
            self.overview_vars['focus'].set('Stel een project en doel in om te beginnen')
            self.overview_vars['progress'].set('Je voortgang verschijnt hier')
            self.evidence_text.set('Selecteer een run om wijzigingen en controles te zien.')
            self.preview_caption.set('Na de eerste controle verschijnt hier een beeld van je project.')
            self.preview_label.configure(image='',text='Je project verschijnt hier na de eerste controle.')
            self.dashboard_photo=None
            return
        boot=cfg.get('bootstrap') if isinstance(cfg.get('bootstrap'),dict) else {}
        project=boot.get('name') or cfg.get('idea') or (Path(cfg.get('project')).name if cfg.get('project') else self.current.name)
        self.overview_vars['project'].set(str(project))
        try:view=nd.session_view(self.current)
        except Exception:view=[]
        active=next((v for v in view if v.get('status') in ('active','awaiting_approval')),None)
        if state.get('status')=='CANDIDATE_READY':focus='Je kandidaat is klaar om te bekijken'
        elif state.get('status') in ('STOPPED','BLOCKED','ERROR','LIMIT'):focus='Run gestopt · je kunt verdergaan of het resultaat bekijken'
        elif active:
            focus=active['name']
            if active.get('status')=='awaiting_approval':focus+=' · jouw akkoord nodig'
        else:focus='Alle geplande mijlpalen zijn afgerond'
        self.overview_vars['focus'].set(focus)
        done=sum(1 for v in view if v.get('status')=='done')
        if view:
            label=f'{done} van {len(view)} mijlpalen afgerond'
            if active and active.get('total'):
                label+=f' · huidige mijlpaal {active.get("passed") or 0} van {active["total"]} doelen'
            self.overview_vars['progress'].set(label)
        else:self.overview_vars['progress'].set('Voortgang wordt geladen')
    # ---------- preferences, models, sessions plan
    def prefs_path(self):return self.runs.parent/'nightshift-ui.json'
    def load_prefs(self):
        try:
            d=json_read(self.prefs_path());return d if isinstance(d,dict) else {}
        except (OSError,ValueError):return {}
    def save_prefs(self):
        try:
            self.prefs_path().parent.mkdir(parents=True,exist_ok=True)
            goal=self.goal.get('1.0','end').strip() if hasattr(self,'goal') else str(self.prefs.get('goal') or '')  # widget not built yet: keep the saved goal
            boot={'name':self.bootstrap['name'],'path':self.bootstrap_path} if isinstance(getattr(self,'bootstrap',None),dict) and self.bootstrap.get('name') else (self.prefs.get('bootstrap') if isinstance(self.prefs.get('bootstrap'),dict) else None)
            atomic_json(self.prefs_path(),{'direct_work':self.direct_work.get(),'compact_output':self.compact_output.get(),'mcp':self.mcp_selection,'goal':'' if goal==GOAL.strip() else goal,'bootstrap':boot,'sessions':self.plan,'model':self.model.get(),'num_ctx':int(self.ctx.get() or CTX),'actions':self.actions.get(),'packages':self.packages.get(),'allow_model_packages':self.model_pkgs.get(),'auto_compact':self.compact.get(),'allow_commands':self.allow_cmds.get(),'command_network':self.cmd_net.get(),'allow_fetch':self.allow_fetch.get(),'hours':self.hours.get(),'cycles':self.cycles.get(),'project':self.project.get(),'routes':self.routes.get(),'preset':self.preset.get(),'profile_overrides':self.profile_overrides,'models':self.roles(),'codex':self.codex_cfg(),'perf':{'auto_ctx':self.auto_ctx.get()},'plugins':self.plugins.get(),'api_enabled':self.api_enabled.get(),'api_port':self.api_port.get(),'auto_resume':self.auto_resume.get()})
        except (OSError,ValueError):pass
    def bg(self,fn,done):
        def work():
            try:res=(fn(),None)
            except Exception as e:res=(None,e)
            self.ui_queue.put((done,)+res)
        threading.Thread(target=work,daemon=True).start()
    def drain(self):
        while True:
            try:done,res,err=self.ui_queue.get_nowait()
            except queue.Empty:return
            try:done(res,err)
            except Exception as e:self.ui_error.set(f'UI-fout: {type(e).__name__}: {e}'[:300])
    def load_gpu(self):
        def done(res,err):
            if res:self.gpu_total,self.kv_cache_type=res
            self.update_ctx_info()
        self.bg(lambda:(perf.gpu_info().get('total'),perf.ollama_settings().get('OLLAMA_KV_CACHE_TYPE') or 'f16'),done)
    def update_ctx_info(self):
        """Under the context choice: does model + KV cache fit the GPU, and is the context big enough for this goal?"""
        if not hasattr(self,'ctx_info'):return
        name=self.model.get();t=self.model_tags.get(name) or {};info=self.model_infos.get(name)
        try:want=int(self.ctx.get() or CTX)
        except ValueError:want=CTX
        floor=min_useful_ctx(prompt_goal_chars(len(self.goal.get('1.0','end').strip())) if hasattr(self,'goal') else 0);parts=[];warn=False
        est=perf.estimate(t.get('size'),info,want,self.kv_cache_type or 'f16',self.gpu_total) if info and t.get('size') else None
        if est and est.get('total'):
            if est['fits'] is True:parts.append(f'Past in je GPU: ±{human_size(est["total"])} van {human_size(self.gpu_total)}.')
            elif est['fits'] is False:
                parts.append(f'Past niet: ±{human_size(est["total"])} nodig, ±{human_size(est["total"]-self.gpu_total)} gaat naar het systeem-RAM (trager, kost werkgeheugen).');warn=True
                if self.auto_ctx.get():parts.append(f'De controller verlaagt de context dan zelf, maar niet onder {nd.fmt_int(floor)}.')
            else:parts.append(f'Nodig: ±{human_size(est["total"])} (GPU-grootte onbekend).')
        elif name in self.model_infos:parts.append('Geen VRAM-schatting voor dit modeltype. Na de start staat bij MODEL NU hoeveel er in het systeem-RAM staat.')
        elif name in self.model_tags:parts.append('VRAM-schatting volgt zodra de modelinfo binnen is.')
        if want<floor:parts.append(f'LET OP: {nd.fmt_int(want)} is te klein voor dit doel; minimaal {nd.fmt_int(floor)}. Anders vergeet het model wat het leest.');warn=True
        self.ctx_info.set(' '.join(parts))
        try:self.ctx_label.configure(foreground=WARN if warn else MUTED)
        except Exception:pass
    def load_models(self):
        self.model_info.set('Modellijst ophalen bij Ollama…');self.bg(lambda:ollama('/api/tags').get('models',[]),self.models_loaded)
    def models_loaded(self,tags,err):
        if err:self.model_info.set(f'Ollama niet bereikbaar ({type(err).__name__}). Start Ollama via Dashboard → CHECK & START en klik Vernieuwen.');return
        self.model_tags={t.get('name'):t for t in tags or [] if t.get('name')};names=sorted(self.model_tags)
        if self.model.get() and self.model.get() not in names:names.insert(0,self.model.get())
        self.model_combo['values']=names
        for c in getattr(self,'role_combos',[]):c['values']=['',CODEX_LABEL]+names
        if not self.model.get() and names:self.model.set(names[0])
        self.model_selected()
    def model_selected(self):
        name=self.model.get();self.update_model_info()
        if name in self.model_tags and name not in self.model_meta:self.bg(lambda:ollama('/api/show',{'model':name}),lambda res,err:(self.model_meta.__setitem__(name,show_info(res) if res else (None,[])),self.model_infos.__setitem__(name,(res or {}).get('model_info') or {}),self.update_model_info()))
        self.save_prefs()
    def update_model_info(self):
        name=self.model.get();t=self.model_tags.get(name);ctx_max,caps=self.model_meta.get(name,(None,None));want=int(self.ctx.get() or CTX)
        if not t:self.model_info.set(f'{name}: niet in de lijst van lokale Ollama-modellen' if self.model_tags else 'Modellijst nog niet geladen');self.model_label.configure(foreground=WARN);return
        parts=[tag_text(t)]
        self.ctx_combo['values']=[str(x) for x in CTX_CHOICES if not ctx_max or x<=ctx_max]+([str(ctx_max)] if ctx_max and ctx_max not in CTX_CHOICES else [])
        if ctx_max:parts.append(f'max. context {nd.fmt_int(ctx_max)}')
        if caps:parts.append('kan: '+', '.join(caps))
        warn=''
        if ctx_max and want>ctx_max:warn=f' — LET OP: ingestelde context {nd.fmt_int(want)} is groter dan wat dit model ondersteunt'
        if caps is not None and caps and 'thinking' not in caps and self.think.get():warn+=' — model ondersteunt geen think'
        if want>131072:parts.append('meer context = grotere KV-cache in VRAM; check na de start GPU % in de Context-kaart')
        self.model_info.set(' · '.join(p for p in parts if p)+warn);self.model_label.configure(foreground=WARN if warn else MUTED);self.update_ctx_info();self.save_prefs()
    def refresh_plan(self):
        clear_tree(self.plan_tree)
        for n,d in enumerate(self.plan,1):self.plan_tree.insert('','end',iid=f'p{n}',values=(n,d.get('name',''),len(d.get('criteria') or [])))
        self.plan_count.set(f'Sessieplan: {len(self.plan)} sessies, elk met eigen criteria' if self.plan else 'Sessieplan leeg: het model werkt aan één doorlopend doel')
    def plan_index(self):
        sel=self.plan_tree.selection()
        return int(sel[0][1:])-1 if sel else None
    def plan_changed(self,select=None):
        self.refresh_plan();self.save_prefs()
        if select is not None and 0<=select<len(self.plan):self.plan_tree.selection_set(f'p{select+1}')
    def plan_add(self):
        self.edit_session({},lambda d:(self.plan.append(d),self.plan_changed(len(self.plan)-1)),'Sessie toevoegen aan het plan')
    def plan_edit(self):
        i=self.plan_index()
        if i is None:messagebox.showinfo('Sessieplan','Selecteer eerst een sessie.');return
        self.edit_session(self.plan[i],lambda d:(self.plan.__setitem__(i,d),self.plan_changed(i)),'Sessie bewerken')
    def plan_delete(self):
        i=self.plan_index()
        if i is not None and messagebox.askyesno('Sessieplan',f'Sessie "{self.plan[i]["name"]}" verwijderen uit het plan?'):del self.plan[i];self.plan_changed(min(i,len(self.plan)-1))
    def plan_move(self,delta):
        i=self.plan_index()
        if i is None or not 0<=i+delta<len(self.plan):return
        self.plan[i],self.plan[i+delta]=self.plan[i+delta],self.plan[i];self.plan_changed(i+delta)
    def plan_default(self):
        self.import_bootstrap()
    def plan_clear(self):
        if self.plan and messagebox.askyesno('Sessieplan','Alle sessies uit het plan verwijderen? Zonder sessies werkt Night Shift met één doorlopend doel.'):self.plan=[];self.plan_changed()
    def edit_session(self,data,on_save,title):
        top=tk.Toplevel(self.root);top.title(title);top.configure(bg=PANEL);top.transient(self.root)
        sh=top.winfo_screenheight();top.geometry(f'840x{min(760,sh-80)}+{max(0,(top.winfo_screenwidth()-840)//2)}+20');top.minsize(640,420)
        frm=ttk.Frame(top,style='Card.TFrame',padding=12);frm.pack(fill='both',expand=True)
        # Buttons first, packed at the bottom: they stay visible on small screens.
        bar=ttk.Frame(frm,style='Card.TFrame');bar.pack(side='bottom',fill='x',pady=(8,0))
        err=tk.StringVar();ttk.Label(frm,textvariable=err,foreground=RED,wraplength=760).pack(side='bottom',anchor='w')
        ttk.Label(frm,text='NAAM',style='CardMuted.TLabel').pack(anchor='w');name=tk.StringVar(value=data.get('name',''));ttk.Entry(frm,textvariable=name).pack(fill='x')
        ttk.Label(frm,text='SESSIEDOEL — wat het model in deze sessie moet bereiken (de master goal blijft de context)',style='CardMuted.TLabel').pack(anchor='w',pady=(8,2));goal=tk.Text(frm,height=6,bg=BG,fg=FG,insertbackground=FG,wrap='word',font=('Segoe UI',10),relief='flat',undo=True);goal.pack(fill='x');goal.insert('1.0',data.get('goal',''))
        ttk.Label(frm,text='ACCEPTATIECRITERIA — de sessie sluit pas als ze allemaal in dezelfde cyclus gehaald zijn',style='CardMuted.TLabel').pack(anchor='w',pady=(8,2));crit=tk.Text(frm,height=7,bg=BG,fg=FG,insertbackground=FG,wrap='none',font=('Consolas',10),relief='flat',undo=True);crit.pack(fill='both',expand=True);crit.insert('1.0','\n'.join(data.get('criteria') or []))
        helpbox=ttk.Label(frm,text=sess.HELP,style='CardMuted.TLabel',font=('Consolas',8),justify='left')
        helpvar=tk.StringVar(value='▸ Uitleg criteria tonen')
        def toggle_help():
            if helpbox.winfo_ismapped():helpbox.pack_forget();helpvar.set('▸ Uitleg criteria tonen')
            else:helpbox.pack(anchor='w',pady=(2,0),after=hb);helpvar.set('▾ Uitleg criteria verbergen')
        hb=ttk.Frame(frm,style='Card.TFrame');hb.pack(fill='x',pady=(4,0))
        helpbtn=ttk.Button(hb,textvariable=helpvar,command=toggle_help);helpbtn.pack(side='left')
        def add_rich(group):
            cur=[l for l in crit.get('1.0','end').splitlines() if l.strip()];new=sess.richness_lines(group,cur)
            if new:crit.insert('end',('\n' if crit.get('1.0','end').strip() else '')+'\n'.join(new));crit.see('end')
            err.set(f'{len(new)} criteria toegevoegd ({group}).' if new else 'Deze criteria staan er al in.')
        richmenu=tk.Menu(top,tearoff=0)
        for g in sess.RICHNESS:richmenu.add_command(label=g,command=lambda g=g:add_rich(g))
        rb=ttk.Button(hb,text='＋ Rijkheidscriteria ▾');rb.configure(command=lambda:richmenu.tk_popup(rb.winfo_rootx(),rb.winfo_rooty()+rb.winfo_height()));rb.pack(side='left',padx=6)
        refs=[dict(r) for r in data.get('references') or []]
        rf=ttk.Frame(frm,style='Card.TFrame');rf.pack(fill='x',pady=(6,2))
        ttk.Label(rf,text='REFERENTIE (optioneel)',style='CardMuted.TLabel').pack(side='left')
        reflabel=tk.StringVar()
        def show_refs():reflabel.set(', '.join(r.get('name') or Path(r.get('path') or r.get('source') or '').name for r in refs) or 'geen — het model werkt alleen met doel en criteria')
        def add_ref():
            from tkinter import filedialog
            if len(refs)>=4:err.set('Maximaal 4 referentieafbeeldingen per sessie.');return
            path=filedialog.askopenfilename(parent=top,title='Kies een referentieafbeelding',filetypes=[('Afbeeldingen','*.png *.jpg *.jpeg *.webp')])
            if not path:return
            f=Path(path)
            if f.suffix.lower() not in sess.REFERENCE_EXT:err.set('Gebruik een png-, jpg- of webp-afbeelding.');return
            if f.stat().st_size>sess.REFERENCE_MAX:err.set('Een referentieafbeelding mag maximaal 10 MiB zijn.');return
            refs.append({'source':str(f),'name':f.name});err.set('');show_refs()
        def clear_refs():refs.clear();show_refs()
        self.app.btn(rf,'Afbeelding toevoegen…',add_ref);self.app.btn(rf,'Wissen',clear_refs)
        ttk.Label(rf,textvariable=reflabel,style='CardMuted.TLabel',wraplength=420).pack(side='left',padx=6);show_refs()
        diagnostic=tk.BooleanVar(value=data.get('kind')=='diagnostic');ttk.Checkbutton(frm,text='Nulmeting: bestaande fouten vastleggen (geen oplevering)',variable=diagnostic).pack(anchor='w')
        appr=tk.BooleanVar(value=bool(data.get('approval')));acc=tk.BooleanVar(value=bool(data.get('acceptance')));fl=ttk.Frame(frm,style='Card.TFrame');fl.pack(fill='x',pady=(4,0))
        ttk.Checkbutton(fl,text='Goedkeuring door mij vereist voordat de sessie sluit',variable=appr).pack(side='left');ttk.Checkbutton(fl,text='Deze sessie schrijft de acceptatietests (na goedkeuring vergrendeld)',variable=acc).pack(side='left',padx=10)
        def save():
            d={'id':data.get('id') or sess.new_id(),'name':name.get().strip(),'goal':goal.get('1.0','end').strip(),'criteria':[l.strip() for l in crit.get('1.0','end').splitlines() if l.strip()]}
            if diagnostic.get():d['kind']='diagnostic'
            if appr.get():d['approval']=True
            if acc.get():d['acceptance']=True
            if refs:d['references']=[dict(r) for r in refs]
            errs=sess.validate_session(d)
            if errs:err.set('Niet opgeslagen: '+'; '.join(errs)[:700]);return False
            on_save(d);top.destroy();return True
        self.app.btn(bar,'Opslaan',save,True);self.app.btn(bar,'Annuleren',top.destroy)
        self.last_dialog={'top':top,'name':name,'goal':goal,'criteria':crit,'error':err,'save':save,'approval':appr,'acceptance':acc,'references':refs};return top
    # ---------- sessions of the selected run
    def build_sessions(self,app,f):
        hd=ttk.Frame(f,style='Card.TFrame');hd.pack(fill='x',pady=(10,2));ttk.Label(hd,text='MIJLPALEN',style='CardMuted.TLabel',font=('Segoe UI',9,'bold')).pack(side='left')
        self.sessions_hint=tk.StringVar(value='');ttk.Label(hd,textvariable=self.sessions_hint,style='CardMuted.TLabel',wraplength=520).pack(side='left',padx=8)
        self.session_tree=self.tree(f,('Mijlpaal','Voortgang'),(370,150),expand=False);self.session_tree.configure(height=5);self.session_tree.bind('<<TreeviewSelect>>',lambda _e:self.show_session())
        bar=ttk.Frame(f,style='Card.TFrame');bar.pack(fill='x',pady=(3,0));self.approve_btn=app.btn(bar,'✓ Goedkeuren',lambda:self.decide('approve'));self.reject_btn=app.btn(bar,'✗ Afwijzen…',lambda:self.decide('reject'));self.close_session_btn=app.btn(bar,'★ Tevreden — sessie afronden',self.close_session)
        self.session_box=self.text(f)
    def build_memory(self):
        f=self.tab('Geheugen')
        self.memory_tab=f
        self.mem_request=0
        ttk.Label(f,text='Caveman · gedeeld geheugen',style='Card.TLabel',font=('Segoe UI',14,'bold')).pack(anchor='w')
        row=ttk.Frame(f,style='Card.TFrame')
        row.pack(fill='x', pady=4)
        self.mem_query=tk.StringVar()
        ttk.Label(row,text='Zoekterm',style='Card.TLabel').pack(side='left')
        entry=ttk.Entry(row,textvariable=self.mem_query)
        entry.pack(side='left',fill='x',expand=True,padx=6)
        entry.bind('<Return>',lambda _:self.caveman_action(False))
        self.mem_search=self.app.btn(row,'Zoeken',lambda:self.caveman_action(False))
        row=ttk.Frame(f,style='Card.TFrame')
        row.pack(fill='x')
        ttk.Label(row,text='Runnotitie',style='Card.TLabel').pack(side='left')
        self.mem_note=tk.StringVar()
        self.mem_picker=ttk.Combobox(row,textvariable=self.mem_note)
        self.mem_picker.pack(side='left',fill='x',expand=True,padx=6)
        self.mem_save=self.app.btn(row,'Bewaar in Caveman',lambda:self.caveman_action(True))
        self.mem_status=tk.StringVar(value='Selecteer een uitvoering met Caveman-geheugen.')
        ttk.Label(f,textvariable=self.mem_status,style='CardMuted.TLabel').pack(anchor='w')
        self.mem_hits=self.text(f,height=5,font=('Segoe UI',10))
        self.memory_box=self.text(f,font=('Segoe UI',10))
        self.tabs.bind('<<NotebookTabChanged>>',self.memory_opened,add='+')

    def memory_opened(self,event=None):
        if self.tabs.select()==str(self.memory_tab) and self.current:
            self.refresh_memory()
            if not self.mem_search.instate(['disabled']):
                self.caveman_action(False)

    def caveman_action(self,save):
        import nightshift_mcp as mcp
        run=self.current
        if not run:return
        tool='cavemem_remember' if save else 'cavemem_recall'
        if tool not in self.config().get('mcp',{}).get('caveman',[]):return
        value=(self.mem_note if save else self.mem_query).get().strip()
        if not value:
            self.mem_status.set('Typ of kies een notitie.' if save else 'Vul een zoekterm in.')
            return
        self.mem_request+=1
        request=self.mem_request
        self.mem_status.set('Bewaren…' if save else 'Zoeken in Caveman…')
        def work():
            entry=mcp.allowed(self.control.home,{'caveman':[tool]})['caveman']
            args={'text':value} if save else {'query':value,'limit':8,'token_budget':1200}
            reply=mcp.exchange(entry,'tools/call',{'name':tool,'arguments':args})
            text='\n'.join(item.get('text','') for item in reply.get('content',[]))
            if reply.get('isError'):raise ValueError(text[:300])
            return text
        def done(result,error):
            if run!=self.current or request!=self.mem_request:return
            if error:
                self.mem_status.set(str(error)[:350])
                return
            if save:
                self.mem_status.set('Notitie opgeslagen in Caveman.')
                self.mem_note.set('')
                if not self.mem_search.instate(['disabled']):
                    self.mem_query.set(value)
                    self.caveman_action(False)
                return
            hits=json.loads(result).get('hits',[])
            self.set_text(self.mem_hits,'\n\n'.join(hit['text'] for hit in hits))
            self.mem_status.set('1 resultaat in het gedeelde geheugen.' if len(hits)==1 else f'{len(hits)} resultaten in het gedeelde geheugen.')
        self.bg(work,done)

    def refresh_memory(self):
        d=nd.safe_json(self.current/'memory.json') or {};notes=d.get('notes') or [];td=(nd.safe_json(self.current/'todo.json') or {}).get('items') or []
        selected=self.config().get('mcp',{}).get('caveman',[])
        self.mem_picker.configure(values=notes)
        for button,tool in ((self.mem_search,'cavemem_recall'),(self.mem_save,'cavemem_remember')):
            button.state(['!disabled'] if tool in selected else ['disabled'])
        if getattr(self,'mem_run',None)!=self.current:
            self.mem_run=self.current
            self.mem_request+=1
            self.mem_note.set('')
            self.mem_query.set(Path(self.config().get('project') or '').name or self.config().get('bootstrap') or '')
            self.set_text(self.mem_hits,'')
            self.mem_status.set('Zoek in Caveman of bewaar een runnotitie.' if selected else 'Voor deze run zijn geen Caveman-tools geselecteerd.')
        tasks=(nd.safe_json(self.current/'tasks.json') or {}).get('tasks') or [];op=[t for t in tasks if t.get('status') in ('open','regressed')];vf=[t for t in tasks if t.get('status')=='verified']
        chunks=[('Modeltoelichting: '+('Caveman kort' if self.config().get('compact_output') else 'standaard')+'\n\n','muted'),(f'TAKEN VAN DE CONTROLLER ({len(op)} open, {len(vf)} opgelost) — alleen de controle kan een taak afvinken\n','h')]
        chunks+=[x for t in op for x in ((('↺ ','err') if t['status']=='regressed' else ('○ ','warn')),(t['text']+'\n',None))]+[x for t in vf[-8:] for x in (('✓ ','ok'),(f'{t["text"]}  (cyclus {t.get("verified_in")})\n','muted'))] or [('nog geen taken\n','muted')]
        mark={'done':('✓ ','ok'),'in_progress':('▶ ','warn'),'pending':('○ ','muted')};chunks.append((f'\nTAKENLIJST VAN HET MODEL ({sum(1 for x in td if x.get("status")=="done")}/{len(td)})\n','h'))
        chunks+=[x for it in td for x in (mark.get(it.get('status'),mark['pending']),(str(it.get('text'))+'\n',None))] or [('nog geen takenlijst\n','muted')]
        chunks.append((f'\nWERKGEHEUGEN ({len(notes)} notities)\n','h'))
        chunks+=[x for n,t in enumerate(notes,1) for x in ((f'{n:>2}. ','h'),(t+'\n',None))] or [('nog geen notities\n','muted')]
        self.set_text(self.memory_box,chunks)
    def run_active(self):
        try:return bool(self.current) and Path(json_read(self.runs/'active.lock')['run']).resolve()==self.current.resolve()
        except (OSError,ValueError,KeyError,TypeError):return False
    def run_defs(self):
        try:d=json_read(self.current/'sessions.json');return d if isinstance(d,list) else []
        except (OSError,ValueError):return []
    def selected_run_session(self):
        sel=self.session_tree.selection()
        if not sel:return None
        m=re.fullmatch(r's([0-9]+)',sel[0])
        if not m:return None
        num=int(m.group(1));return next((v for v in nd.session_view(self.current) if v['number']==num),None)
    def run_session_add(self):
        if not self.run_active():messagebox.showinfo('Sessies','Sessies toevoegen kan alleen bij de actieve run. Voor een afgeronde run: Vervolg kandidaat, dan het plan aanvullen en opnieuw starten.');return
        def add(d):
            defs=self.run_defs();defs.append(d);atomic_json(self.current/'sessions.json',defs);self.files_sig=None;self.status.set(f'Sessie toegevoegd aan de run: {d["name"]}')
        self.edit_session({},add,'Sessie toevoegen aan de lopende run')
    def run_session_edit(self):
        v=self.selected_run_session()
        if not v or v['status']!='pending' or not self.run_active():messagebox.showinfo('Sessies','Alleen wachtende sessies van de actieve run kunnen worden bewerkt.');return
        def save(d):
            defs=[d if x.get('id')==v['id'] else x for x in self.run_defs()];atomic_json(self.current/'sessions.json',defs);self.files_sig=None
        self.edit_session(dict({'id':v['id'],'name':v['name'],'goal':v['goal'],'criteria':v['criteria']},**({'approval':True} if v.get('approval') and not v.get('acceptance') else {}),**({'acceptance':True} if v.get('acceptance') else {})),save,'Wachtende sessie bewerken')
    def run_session_delete(self):
        v=self.selected_run_session()
        if not v or v['status']!='pending' or not self.run_active():messagebox.showinfo('Sessies','Alleen wachtende sessies van de actieve run kunnen worden verwijderd.');return
        if messagebox.askyesno('Sessies',f'Wachtende sessie "{v["name"]}" uit deze run verwijderen?'):atomic_json(self.current/'sessions.json',[x for x in self.run_defs() if x.get('id')!=v['id']]);self.files_sig=None
    def refresh_sessions(self):
        view=nd.session_view(self.current);sel=self.session_tree.selection();clear_tree(self.session_tree)
        for v in view:
            if v['status']=='done':state='Afgerond'
            elif v['status']=='awaiting_approval':state='Jouw akkoord nodig'
            elif v['status']=='parked':state='Geparkeerd, komt terug'
            elif v['status']=='active':state=f'{v.get("passed") or 0} van {v.get("total") or 0} doelen'
            else:state='Komt hierna'
            self.session_tree.insert('','end',iid=f's{v["number"]}',values=(v['name'],state),tags=({'done':'ok','active':'warn','awaiting_approval':'warn'}.get(v['status'],'muted'),))
        if sel and sel[0] in [f's{v["number"]}' for v in view]:self.session_tree.selection_set(sel[0])
        elif view:
            act=next((v for v in view if v['status'] in ('awaiting_approval','active')),None)
            if act:self.session_tree.selection_set(f's{act["number"]}')
        waiting=next((v for v in view if v['status']=='awaiting_approval'),None)
        self.approve_btn.state(['!disabled'] if waiting and self.run_active() else ['disabled'])
        self.reject_btn.state(['!disabled'] if waiting and self.run_active() else ['disabled'])
        self.sessions_hint.set((f'{waiting["name"]}: bekijk de preview en kies hieronder goedkeuren of afwijzen.' if waiting else '') if view else 'Deze run heeft één doorlopend doel.')
        self.show_session()
    def show_session(self):
        v=self.selected_run_session()
        if not v:self.set_text(self.session_box,'');return
        chunks=[(f'{v["name"]}\n','h')]
        if v['goal']:
            goal=' '.join(v['goal'].split())
            if len(goal)>520:goal=goal[:517].rstrip()+'…'
            chunks.append((goal+'\n\n',None))
        res={r.get('index'):r for r in v['results']}
        for i,line in enumerate(v['criteria'],1):
            r=res.get(i)
            mark,tag=('✓','ok') if r and r.get('ok') is True else (('✗','err') if r else ('·','muted'))
            chunks+=[(f' {mark} ',tag),(f'{line}\n',None)]
            if r and r.get('ok') is False and r.get('evidence'):chunks.append((f'     {r["evidence"]}\n','muted'))
        self.set_text(self.session_box,chunks)
    # ---------- configuration actions
    def count_goal(self):
        text=self.goal.get('1.0','end').strip();n=len(text);self.goal_count.set(f'{nd.fmt_int(n)} / {nd.fmt_int(GOAL_LIMIT)} tekens'+('  — TE LANG' if n>GOAL_LIMIT else ''))
        if hasattr(self,'goal_summary'):
            first=next((l.strip('# ').strip() for l in text.splitlines() if l.strip()),'') if text and text!=GOAL.strip() else ''
            self.update_ctx_info()
            self.goal_summary.set(f'{first[:70]}{"…" if len(first)>70 else ""} · {nd.fmt_int(n)} tekens'+('  — TE LANG' if n>GOAL_LIMIT else '') if first else 'Nog geen doel: laad een bootstrap of een doelbestand.')
    def load_goal(self):
        f=filedialog.askopenfilename(title='Master goal laden',filetypes=[('Tekst / Markdown','*.txt *.md'),('Alle bestanden','*.*')])
        if not f:return
        try:text=Path(f).read_text(encoding='utf-8-sig')
        except (OSError,UnicodeDecodeError) as e:messagebox.showerror('Goal laden',str(e));return
        self.goal.delete('1.0','end');self.goal.insert('1.0',text);self.count_goal();self.save_prefs()
    def browse(self):
        p=filedialog.askdirectory(initialdir=self.project.get())
        if p:
            if p != self.project.get():self.mcp_selection={}
            self.project.set(p)
    def new_project(self):
        self.app.tabs.select(self.p)
        top=tk.Toplevel(self.root);top.title('Nieuw project starten');top.configure(bg=PANEL);top.geometry('720x240');top.transient(self.root);top.grab_set()
        frm=ttk.Frame(top,style='Card.TFrame',padding=18);frm.pack(fill='both',expand=True)
        ttk.Label(frm,text='Nieuw project starten',style='Card.TLabel',font=('Segoe UI',16,'bold')).pack(anchor='w')
        ttk.Label(frm,text='Selecteer de projectmap die je wilt openen. Night Shift werkt in een aparte kopie; je bronmap blijft onaangetast.',style='CardMuted.TLabel',wraplength=660).pack(anchor='w',pady=(5,12))
        path=tk.StringVar(value='');row=ttk.Frame(frm,style='Card.TFrame');row.pack(fill='x')
        ttk.Entry(row,textvariable=path).pack(side='left',fill='x',expand=True)
        def choose():
            initial=path.get() if Path(path.get()).is_dir() else self.app.workspace.get()
            selected=filedialog.askdirectory(parent=top,title='Map selecteren',initialdir=initial,mustexist=True)
            if selected:path.set(selected)
        self.app.btn(row,'Map selecteren',choose)
        ttk.Label(frm,text='Na het selecteren kun je je doel en projectinstellingen controleren voordat je start.',style='CardMuted.TLabel',wraplength=660).pack(anchor='w',pady=(10,0))
        bar=ttk.Frame(frm,style='Card.TFrame');bar.pack(fill='x',side='bottom',pady=(12,0))
        def use_folder():
            selected=Path(path.get().strip()).expanduser()
            if not path.get().strip() or not selected.is_dir():messagebox.showerror('Projectmap','Selecteer een bestaande map.',parent=top);return
            detected,why=pr.detect_preset(selected)
            if detected!='custom' and detected!=self.preset.get():
                replace=not self.profile_overrides or messagebox.askyesno('Projecttype aanpassen',f'Voor deze map is “{detected}” herkend ({why}). Eigen profielaanpassingen wissen en dit type gebruiken?',parent=top)
                if replace:
                    self.profile_overrides={};self.preset.set(detected);self.preset_changed(save=False)
            self.mcp_selection={};self.project.set(str(selected.resolve()));self.save_prefs();self.update_cfg_status()
            if not self.config_visible:self.toggle_config()
            self.status.set('Projectmap geselecteerd. Controleer het doel en de instellingen voordat je start.')
            top.grab_release();top.destroy();self.project_entry.focus_set()
            if detected=='custom':self.profile_info.set('Geen projecttype herkend. Kies het passende projecttype bij Instellingen.')
            self.app.tabs.select(self.p)
        self.app.btn(bar,'Annuleren',lambda:(top.grab_release(),top.destroy()))
        self.app.btn(bar,'Projectmap gebruiken',use_folder,True)
        top.bind('<Return>',lambda _e:use_folder());top.bind('<Escape>',lambda _e:(top.grab_release(),top.destroy()))
    def refresh_runs(self):
        if not self.runs.is_dir():return
        runs=sorted([p.name for p in self.runs.iterdir() if p.is_dir() and (p/'config.json').is_file()],reverse=True);self.combo['values']=runs
        if not self.current and runs:self.selected_run.set(runs[0]);self.select()
    def select(self):
        p=self.runs/self.selected_run.get()
        if p.is_dir():self.current=p;self.last_log=None
    def state(self):
        if self.current:
            try:return json_read(self.current/'state.json')
            except (OSError,ValueError):pass
        return {}
    def roles(self):
        """One model + optional reserve. The main model also reviews; screenshots go to the main model if it can see, else to the reserve."""
        try:after=max(1,min(50,int(self.esc_after.get() or 3)))
        except ValueError:after=3
        main=self.model.get().strip();reserve=self.escalation.get().strip();reserve='codex' if reserve==CODEX_LABEL else (reserve if reserve!=main else '')
        caps=(self.model_meta.get(main) or (None,None))[1];rcaps=(self.model_meta.get(reserve) or (None,None))[1]
        vision=reserve if reserve and caps is not None and 'vision' not in caps and rcaps and 'vision' in rcaps else ''
        return {'reviewer':'','escalation':reserve,'escalation_after':after,'escalation_cycles':50,'vision':vision}  # 50 = the maximum: the reserve stays until the session is done
    def codex_cfg(self):
        try:n=max(1,min(10,int(self.codex_max.get() or 3)))
        except ValueError:n=3
        try:w=max(1,min(200,int(self.codex_workorder_max.get() or 30)))
        except ValueError:w=30
        out={'enabled':bool(self.codex_ok.get()) and self.escalation.get().strip()==CODEX_LABEL,'max_runs':n,'timeout_min':20,'proactive':self.codex_proactive.get(),
             'workorder':bool(self.codex_workorder.get()),'workorder_max':w,'repair':{v:k for k,v in REPAIR_LABELS.items()}.get(self.codex_repair.get(),'advies')}
        sp=(getattr(getattr(self,'app',None),'pathvars',None) or {}).get('Codex')
        cmd=self.codex_command.get().strip() or (sp.get().strip() if sp is not None else '')
        if cmd:out['command']=cmd
        hl=((getattr(self,'prefs',None) or {}).get('codex') or {}).get('helpers')  # the helper ladder is set in Mission Control; keep it
        if isinstance(hl,list):out['helpers']=hl
        ac=((getattr(self,'prefs',None) or {}).get('codex') or {}).get('accounts')  # added ChatGPT/Claude accounts (Mission Control)
        if isinstance(ac,list):out['accounts']=ac
        return out
    def reserve_changed(self,save=True):
        codex=self.escalation.get().strip()==CODEX_LABEL
        self.reserve_help.configure(text=(('Zit een sessie zo lang vast, dan springt Codex bij: '+{REPAIR_LABELS['projectmap']:'Codex repareert zelf in de projectmap.',REPAIR_LABELS['volledig']:'Codex repareert zelf, met volledige toegang op deze pc.'}.get(self.codex_repair.get(),'Codex geeft hersteladvies aan het lokale model.')+' Daarna controleert Night Shift alles zelf, zoals altijd, en werkt het hoofdmodel verder.') if codex else
            'Optioneel. Zit een sessie zo lang vast, dan neemt de reserve het over tot die sessie klaar is; daarna weer het hoofdmodel. Leeg = geen reserve. Kies "Codex (op deze pc)" om Codex te laten bijspringen.'))
        if codex and not self.codex_visible:self.codex_row.pack(fill='x',after=self.reserve_help);self.codex_visible=True;self.check_codex()
        elif not codex and self.codex_visible:self.codex_row.pack_forget();self.codex_visible=False
        if save:self.save_prefs()
    def configure_codex(self):
        """Codex connection: find/choose the CLI, test installation, sign-in and a real read-only task, sign in, and how Night Shift uses Codex."""
        top=tk.Toplevel(self.root);top.title('Codex-verbinding');top.geometry('800x660');top.minsize(700,600);top.transient(self.root)
        settings_path=(getattr(self.app,'pathvars',None) or {}).get('Codex')
        if settings_path is not None and settings_path.get().strip() and not self.codex_command.get().strip():self.codex_command.set(settings_path.get().strip())
        bottom=ttk.Frame(top,padding=(18,0,18,14));bottom.pack(fill='x',side='bottom')  # packed first, so the buttons never fall off the window
        box=ttk.Frame(top,padding=18);box.pack(fill='both',expand=True)
        ttk.Label(box,text='Codex-verbinding',font=('Segoe UI',15,'bold')).pack(anchor='w')
        ttk.Label(box,text='Codex draait op deze pc met je ChatGPT-account, alleen-lezen. Het bereidt werk voor en adviseert; het lokale model schrijft de code en Night Shift controleert alles zelf.',wraplength=720).pack(anchor='w',pady=(4,10))
        con=ttk.LabelFrame(box,text='Verbinding',padding=10);con.pack(fill='x')
        row=ttk.Frame(con);row.pack(fill='x')
        ttk.Label(row,text='Codex-programma').pack(side='left')
        ttk.Entry(row,textvariable=self.codex_command,width=58).pack(side='left',padx=6,fill='x',expand=True)
        def browse():
            f=filedialog.askopenfilename(parent=top,title='Codex-programma kiezen',filetypes=[('Codex','codex.exe codex.cmd codex'),('Alle bestanden','*.*')])
            if f:self.codex_command.set(f);run_test()
        ttk.Button(row,text='Bladeren…',command=browse).pack(side='left')
        ttk.Label(con,text='Hetzelfde pad als Instellingen › Paden › Codex. Leeg = automatisch zoeken (PATH).').pack(anchor='w')
        checks={k:tk.StringVar(value='–  nog niet getest') for k in ('install','login','task')}
        names={'install':'Installatie','login':'Aanmelding','task':'Proefopdracht (alleen-lezen)'}
        grid=ttk.Frame(con);grid.pack(fill='x',pady=(8,4))
        for r,k in enumerate(checks):
            ttk.Label(grid,text=names[k],width=26).grid(row=r,column=0,sticky='w',pady=2)
            ttk.Label(grid,textvariable=checks[k],wraplength=480).grid(row=r,column=1,sticky='w',pady=2)
        btns=ttk.Frame(con);btns.pack(fill='x',pady=(6,0))
        test_btn=ttk.Button(btns,text='Verbinding testen');test_btn.pack(side='left')
        def console(args,title):
            # A visible console: the owner completes sign-in or installation there; Night Shift never handles credentials.
            try:subprocess.Popen(['cmd','/k']+list(args),creationflags=getattr(subprocess,'CREATE_NEW_CONSOLE',0))
            except OSError as e:messagebox.showerror('Codex',str(e),parent=top)
        def login():
            console([self.codex_command.get().strip() or 'codex','login'],'Codex aanmelden')
            messagebox.showinfo('Codex aanmelden','Er opent een venster met "codex login". Meld je daar en in de browser aan met je ChatGPT-account. Klik daarna op "Verbinding testen".',parent=top)
        def install():
            if messagebox.askyesno('Codex installeren','Codex installeren met npm (npm i -g @openai/codex) in een nieuw venster?',parent=top):console(['npm','i','-g','@openai/codex'],'Codex installeren')
        ttk.Button(btns,text='Aanmelden…',command=login).pack(side='left',padx=6)
        ttk.Button(btns,text='Installeren…',command=install).pack(side='left')
        use=ttk.LabelFrame(box,text='Gebruik in Night Shift',padding=10);use.pack(fill='x',pady=(12,0))
        ttk.Checkbutton(use,text='Codex inschakelen',variable=self.codex_ok).pack(anchor='w')
        ttk.Checkbutton(use,text='Werkorder per cyclus: Codex kiest bestanden, regels en stappen; het lokale model voert uit',variable=self.codex_workorder).pack(anchor='w',pady=(4,0))
        row=ttk.Frame(use);row.pack(fill='x',padx=(22,0));ttk.Label(row,text='Maximaal werkorders per run').pack(side='left');ttk.Spinbox(row,from_=1,to=200,textvariable=self.codex_workorder_max,width=5).pack(side='left',padx=8)
        ttk.Checkbutton(use,text='Advies bij de start van een sessie als er geen werkorder of ontwerpbrief is',variable=self.codex_proactive).pack(anchor='w',pady=(6,0))
        acc=ttk.LabelFrame(use,text='Wat Codex mag als een sessie vastzit',padding=8);acc.pack(fill='x',pady=(8,4))
        for key in ('advies','projectmap','volledig'):
            ttk.Radiobutton(acc,text=REPAIR_LABELS[key],value=REPAIR_LABELS[key],variable=self.codex_repair).pack(anchor='w')
        ttk.Label(acc,text=REPAIR_HELP,wraplength=560,style='CardMuted.TLabel').pack(anchor='w',pady=(4,0))
        row=ttk.Frame(use);row.pack(fill='x',pady=4);ttk.Label(row,text='Hulp bij vastlopen: maximaal').pack(side='left');ttk.Spinbox(row,from_=1,to=10,textvariable=self.codex_max,width=4).pack(side='left',padx=6)
        ttk.Label(row,text='keer per run, na').pack(side='left');ttk.Spinbox(row,from_=1,to=50,textvariable=self.esc_after,width=4).pack(side='left',padx=6);ttk.Label(row,text='cycli zonder vooruitgang').pack(side='left')
        def save():
            if self.codex_ok.get():self.escalation.set(CODEX_LABEL)
            if settings_path is not None and settings_path.get().strip()!=self.codex_command.get().strip():
                settings_path.set(self.codex_command.get().strip())
                try:self.app.save_settings()
                except Exception as e:self.status.set(f'Codex-pad niet opgeslagen in Instellingen: {e}')
            self.reserve_changed();self.save_prefs();self.status.set('Codex-instellingen opgeslagen voor de volgende run.');top.destroy()
        ttk.Button(bottom,text='Opslaan',command=save).pack(side='right')
        ttk.Button(bottom,text='Annuleren',command=top.destroy).pack(side='right',padx=6)
        def run_test():
            for k in checks:checks[k].set('…  bezig')
            test_btn.state(['disabled'])
            def done(res,err):
                try:test_btn.state(['!disabled'])
                except tk.TclError:return
                res=res or {}
                for k in checks:
                    ok,msg=res.get(k,(None,str(err or 'niet getest')))
                    checks[k].set(('✓  ' if ok else '–  ' if ok is None else '✗  ')+msg)
                self.codex_status_from(res)
            self.bg(lambda:codex_connection_test(self.codex_command.get().strip() or None),done)
        test_btn.configure(command=run_test)
        run_test()
    def codex_status_from(self,res):
        if (res.get('install') or (False,))[0]:
            self.codex_path=res.get('exe')
            self.codex_info.set('Codex: '+('verbonden ✓ ('+res['task'][1]+')' if (res.get('task') or (False,))[0] else 'geïnstalleerd, maar '+('niet aangemeld — open Codex-verbinding › Aanmelden' if not (res.get('login') or (False,))[0] else 'de proefopdracht mislukte')))
        else:self.codex_info.set('Codex niet gevonden: open Codex-verbinding om het programma te kiezen of te installeren.')
        self.update_cfg_status()

    def enable_codex(self):
        self.escalation.set(CODEX_LABEL)
        self.codex_ok.set(True)
        self.reserve_changed()
        self.status.set('Codex ingesteld voor de volgende run: hersteladvies na stagnatie, gevolgd door onafhankelijke controles.')
    def check_codex(self):
        """Quick check under the checkbox: installation and sign-in (no test task); the worker checks again at the start."""
        self.codex_info.set('Codex controleren…')
        self.bg(lambda:codex_connection_test(self.codex_command.get().strip() or None,task=False),lambda res,err:self.codex_status_from(dict(res or {},task=(True,'niet getest — Codex-verbinding › Verbinding testen')) if res and (res.get('login') or (False,))[0] else (res or {})))
    def reserve_selected(self):
        self.reserve_changed()
        name=self.escalation.get().strip()
        if name in self.model_tags and name not in self.model_meta:self.bg(lambda:ollama('/api/show',{'model':name}),lambda res,err:self.model_meta.__setitem__(name,show_info(res) if res else (None,[])))
        self.save_prefs()
    def build_config(self):
        """UI fields -> run config (the same structure a bootstrap produces)."""
        routes=routes_list(self.routes.get()) if self.routes.get().strip() else []
        over=pr.deep_merge(self.profile_overrides,{'qa':{'routes':routes}})
        prof=pr.resolve_profile(self.preset.get(),over);kind=(prof.get('deps') or {}).get('kind') or 'none'
        packages=parse_packages(self.packages.get(),kind) if self.packages.get().strip() else []
        return {'direct_work':self.direct_work.get(),'compact_output':self.compact_output.get(),'mcp':self.mcp_selection,'project':str(Path(self.project.get()).resolve()) if self.project.get().strip() else '','preset':self.preset.get(),'profile':prof,'model':self.model.get().strip(),'num_ctx':int(self.ctx.get() or CTX),
                'hours':float(self.hours.get().replace(',','.')),'cycles':int(self.cycles.get() or 0),'actions':int(self.actions.get() or ACTIONS),'goal':self.goal.get('1.0','end').strip(),'routes':routes,
                'visual_review':self.vision.get(),'think':self.think.get(),'sessions':[{k:v for k,v in d.items() if k!='model'} for d in self.plan],'packages':packages,'allow_model_packages':self.model_pkgs.get(),'auto_compact':int(self.compact.get() or 0),
                'allow_commands':self.allow_cmds.get(),'command_network':self.cmd_net.get(),'allow_fetch':self.allow_fetch.get(),'models':self.roles(),'perf':{'auto_ctx':self.auto_ctx.get()},'plugins':self.plugins.get(),'codex':self.codex_cfg(),
                'bootstrap':(self.bootstrap or {}).get('name'),'bootstrap_path':(self.bootstrap or {}).get('_path')}
    def start(self):
        try:
            cfg=self.build_config();errs=ncontrol.validate_run_config(cfg)
            if self.model_tags and cfg['model'] not in self.model_tags:errs.append(f'Model {cfg["model"]} staat niet in de lijst van lokale Ollama-modellen. Klik Vernieuwen of kies een ander model.')
            for role,m in cfg['models'].items():
                if isinstance(m,str) and m and m!='codex' and self.model_tags and m not in self.model_tags:errs.append(f'{role}-model {m} is niet lokaal aanwezig.')
            if errs:raise ValueError('\n'.join('• '+e for e in errs[:12]))
            if not self.downloads.get():raise ValueError('Bevestig de Docker/dependency-downloads. Er worden geen AI-modellen gedownload.')
            if self.control.active() or (self.child is not None and self.child.poll() is None):raise ValueError('Er is al een actieve Night Shift. Gebruik “Ideeën → wachtrij” om iets na de huidige run te laten starten.')
            prof=cfg['profile'];ver=[x for x in (('build' if prof.get('build') else ''),('tests' if prof.get('tests') else ''),('server' if prof.get('server') else ''),('browser' if prof['qa'].get('mode') in ('static','server') and cfg['routes'] else ''),('services: '+', '.join(s['name'] for s in prof.get('services') or []) if prof.get('services') else '')) if x]
            roles=('reserve Codex (op deze pc, max '+str(cfg['codex']['max_runs'])+f'×, na {cfg["models"]["escalation_after"]} cycli vast)' if cfg['models'].get('escalation')=='codex' else (f'reserve {cfg["models"]["escalation"]} (na {cfg["models"]["escalation_after"]} cycli vast)' if cfg['models'].get('escalation') else 'geen reserve'))
            if not messagebox.askyesno('Start Night Shift',f'MCP: {cfg.get("mcp") or "uit"}\nProject: {cfg["project"] or "nieuw (scaffold)"}\nProfiel: {prof.get("label")} · verificatie: {", ".join(ver) or "alleen sessiecriteria"}\nModel: {cfg["model"]} · context {nd.fmt_int(cfg["num_ctx"])}{" (automatisch verlagen)" if self.auto_ctx.get() else ""} · {roles}\nMaximaal {cfg["hours"]:g} uur actieve looptijd · {"onbeperkt aantal" if not cfg["cycles"] else cfg["cycles"]} cycli · {cfg["actions"]} acties per cyclus · auto-compact {str(cfg["auto_compact"])+"%" if cfg["auto_compact"] else "uit"}\nDoel: {nd.fmt_int(len(cfg["goal"]))} tekens · packages vooraf: {", ".join(cfg["packages"]) or "geen"} · model mag packages toevoegen: {"ja" if cfg["allow_model_packages"] else "nee"}\nCommando’s in sandbox: {("ja, met netwerk" if cfg["command_network"] else "ja, zonder netwerk") if cfg["allow_commands"] else "nee"} · web-docs: {"ja" if cfg["allow_fetch"] else "nee"} · plugins: {"ja" if cfg["plugins"] else "nee"}\nSessies: {len(cfg["sessions"]) or "geen (één doorlopend doel)"}'+(f' · {sum(1 for d in cfg["sessions"] if sess.requires_approval(d))} met goedkeuring door jou' if any(sess.requires_approval(d) for d in cfg["sessions"]) else '')+'\n\nSluit andere agents die in het bronproject schrijven. Werkmodus staat bij Project aangegeven. Docker mag images en dependencies downloaden; de verificatie draait zonder internet. Geen automatische merge of publicatie.\n\nStarten?'):return
            p=self.control.create_run(cfg);self.save_prefs();self.child=self.control.start_worker(p)
            self.current=p;self.selected_run.set(p.name);self.refresh_runs();self.last_log=None;self.start_btn.state(['disabled']);self.stop_btn.state(['!disabled']);self.status.set('Worker opstarten…');self.app.note('Night Shift gestart: '+p.name)
        except Exception as e:messagebox.showerror('Night Shift',str(e))
    def stop(self):
        if self.current and messagebox.askyesno('Night Shift stoppen','Stop aanvragen? Night Shift bewaart het werk en maakt een agentoverdracht met open taken, controles en vervolgstappen. Wacht tot de run gestopt is voordat je het programma sluit.'):
            (self.current/'STOP').touch();self.status.set('Stop aangevraagd — werk bewaren en overdracht maken…')
    def recover_lock(self):
        lock=self.runs/'active.lock'
        try:raw=lock.read_text(encoding='utf-8');data=json.loads(raw);pid=data['pid']
        except (OSError,ValueError,KeyError):messagebox.showinfo('Lock','Geen leesbare actieve lock. Controleer de runmap.');return
        alive=process_alive(pid)
        if alive is not False:messagebox.showinfo('Lock',f'PID {pid} is nog actief of niet met zekerheid controleerbaar. Lock blijft behouden.');return
        if messagebox.askyesno('Achtergebleven lock',f'PID {pid} bestaat niet meer. Alleen de achtergebleven lock vrijgeven? Er worden geen containers verwijderd. Bekijk de oude logs voordat je opnieuw start.'):
            try:
                if lock.read_text(encoding='utf-8')==raw:lock.unlink();self.status.set('Lock vrijgegeven; eerdere kandidaat blijft behouden.')
            except OSError as e:messagebox.showerror('Lock',str(e))
    def open(self,relative):
        if not self.current:return
        p=project_workdir(self.current) if relative=='candidate' else self.current/relative
        if not p.exists():messagebox.showinfo('Night Shift','Nog niet beschikbaar: '+p.name);return
        if os.name=='nt':
            if p.suffix.lower() in ('.md','.log','.txt'):subprocess.Popen(['notepad.exe',str(p)])
            else:os.startfile(str(p))
    def continue_run(self):
        s=self.state()
        if not self.current or s.get('status') not in TERMINAL or not project_workdir(self.current).is_dir():messagebox.showinfo('Vervolg','Selecteer een afgeronde run met kandidaat.');return
        cfg=json_read(self.current/'config.json');self.project.set(str(project_workdir(self.current)));self.routes.set(', '.join(cfg.get('routes') or []))
        prof=cfg.get('profile') or {}
        if prof.get('preset') in pr.all_presets():
            self.preset.set(prof['preset']);base=pr.all_presets()[prof['preset']];self.profile_overrides={k:v for k,v in prof.items() if k not in ('preset','label','description','runtime') and base.get(k)!=v}
        if cfg.get('model'):self.model.set(cfg['model'])
        if cfg.get('num_ctx'):self.ctx.set(str(cfg['num_ctx']))
        if cfg.get('actions'):self.actions.set(str(cfg['actions']))
        if 'auto_compact' in cfg:self.compact.set(str(cfg['auto_compact']))
        if 'allow_commands' in cfg:self.allow_cmds.set(bool(cfg['allow_commands']));self.cmd_net.set(bool(cfg.get('command_network',True)))
        if 'allow_fetch' in cfg:self.allow_fetch.set(bool(cfg['allow_fetch']))
        view=nd.session_view(self.current)
        if view:self.plan=[{'id':sess.new_id(),'name':v['name'],'goal':v['goal'],'criteria':v['criteria']} for v in view if v['status']!='done'];self.plan_changed()
        self.goal.delete('1.0','end');self.goal.insert('1.0',cfg['goal']+'\n\nVervolg vorige kandidaat; beoordeel de eerdere beperkingen opnieuw.');self.count_goal();self.preset_changed();self.status.set('Vervolg voorbereid; druk op Start Night Shift.')
    def open_preview(self):
        s=self.state();good=s.get('last_good_dist');raw=good if good and Path(good).is_dir() else s.get('last_build_dist');p=Path(raw) if raw else None
        if not self.current or not p or not p.is_dir() or not p.resolve().is_relative_to(self.current.resolve()):messagebox.showinfo('Preview','Nog geen geslaagde build beschikbaar.');return
        which='de laatste build die QA volledig haalde' if raw==good else 'de laatste build die wél slaagde maar nog QA-fouten had'
        if not messagebox.askyesno('Lokale preview',f'Open {which} in je browser? De preview is lokaal, maar website-JavaScript kan internetverzoeken doen. Bekijk alleen vertrouwde kandidaatcode.'):return
        if self.preview:self.preview.shutdown();self.preview.server_close()
        class Handler(http.server.SimpleHTTPRequestHandler):
            extensions_map={**http.server.SimpleHTTPRequestHandler.extensions_map,'.glb':'model/gltf-binary','.gltf':'model/gltf+json','.wasm':'application/wasm','.webp':'image/webp','.avif':'image/avif','.mjs':'text/javascript'}
            def log_message(self,*a):pass
            def list_directory(self,path):self.send_error(403);return None
            def send_head(self):
                f=Path(self.translate_path(self.path))
                if not f.resolve().is_relative_to(p.resolve()):self.send_error(403);return None
                return super().send_head()
        self.preview=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(p)));threading.Thread(target=self.preview.serve_forever,daemon=True).start();webbrowser.open(f'http://127.0.0.1:{self.preview.server_port}/')
    # ---------- monitoring views
    def reset_views(self,clear=True):
        self.codex_reports=[];self.view_run=None;self.event_offset=0;self.event_n=0;self.event_data={};self.legacy_count=-1;self.files_sig=None;self.live_sig=None;self.cfg_cache=(None,None);self.shot_paths=[];self.photo=None;self.cycle_detail={};self.has_events=False;self.live_cache=None;self.live_placeholder=False;self.recent_events=[]
        if not clear:return
        self.monitor.clear()
        for t in (self.timeline,self.qa_tree,self.cycle_tree):clear_tree(t)
        for box in (self.live_box,self.codex_result,self.event_box,self.qa_box,self.cycle_box,self.review_box,self.log,self.memory_box):self.set_text(box,'')
        self.set_text(self.codex_result,'Nog geen Codex-inzet in deze run.\n\nMet Codex ingeschakeld (Instellingen › Codex-verbinding…) verschijnt hier per cyclus de werkorder: samenvatting, stappen en de meegegeven regels. Hersteladvies bij vastlopen komt er ook bij.')
        self.shot_list.delete(0,'end');self.shot_label.configure(image='',text='Selecteer een screenshot');self.qa_head.set('Nog geen QA-resultaat')
        self.preview_label.configure(image='',text='Je project verschijnt hier na de eerste controle.');self.preview_caption.set('Na de eerste controle verschijnt hier een beeld van je project.');self.dashboard_photo=None
    def config(self):
        p=self.current/'config.json'
        try:m=p.stat().st_mtime
        except OSError:return {}
        if self.cfg_cache[0]!=m:
            try:self.cfg_cache=(m,json_read(p))
            except (OSError,ValueError):return self.cfg_cache[1] or {}
        return self.cfg_cache[1] or {}
    def tick(self):
        if getattr(self.app,'closed',False):return
        try:
            self.refresh_view();self.ui_error.set('')
        except Exception as e:
            self.ui_error.set(f'UI-weergavefout (run gaat door): {type(e).__name__}: {e}'[:300])
        finally:
            try:self.root.after(1000,self.tick)
            except tk.TclError:pass
    def refresh_view(self):
        self.update_cfg_status()
        if hasattr(self,'adaptive_status') and time.monotonic()-getattr(self,'_adaptive_refresh',0)>10:
            from nightshift_intelligence_service import store as adaptive_store
            data=adaptive_store();mode=data.get('settings','adaptive',{}).get('mode','manual')
            reports=data.list('programming_benchmark')
            self.adaptive_status.set(self.lora_summary(data)[0])
            self._adaptive_refresh=time.monotonic()
        if hasattr(self,'start_plan') and time.monotonic()-getattr(self,'_plan_refresh',0)>3:
            self.refresh_start_plan();self._plan_refresh=time.monotonic()
        self.drain();lock=self.runs/'active.lock';active=bool(self.control.active()) or (self.child is not None and self.child.poll() is None)
        if time.monotonic()-self.last_pump>10:
            self.last_pump=time.monotonic()
            try:
                started=self.control.pump()
                if started:self.current=self.runs/started;self.selected_run.set(started);self.refresh_runs();self.app.note('Wachtrij: volgende run gestart: '+started)
            except Exception as e:self.ui_error.set(f'Wachtrij: {e}'[:300])
            self.refresh_platform()
        # Reattach after closing/reopening the launcher, unless the user selected history.
        if lock.exists() and self.current is None:
            try:self.current=Path(json_read(lock)['run']);self.selected_run.set(self.current.name);self.refresh_runs()
            except (OSError,ValueError,KeyError):pass
        if self.current!=self.view_run:
            self.reset_views();self.view_run=self.current
            if self.current and self.config_visible:self.toggle_config()
        s=self.state();status=s.get('status','STARTING' if active else 'IDLE');selected_active=False
        if active and self.current:
            try:selected_active=Path(json_read(lock)['run']).resolve()==self.current.resolve() and status in ('RUNNING','STARTING')
            except (OSError,ValueError,KeyError):selected_active=self.child is not None and self.child.poll() is None and status in ('RUNNING','STARTING')
        labels={'RUNNING':'BEZIG','STARTING':'STARTEN','CANDIDATE_READY':'KLAAR OM TE BEKIJKEN','BLOCKED':'AANDACHT NODIG','ERROR':'FOUT','STOPPED':'GESTOPT','LIMIT':'LIMIET BEREIKT','IDLE':'GEREED','AWAITING_APPROVAL':'WACHT OP JOU'}
        self.start_btn.state(['disabled'] if active else ['!disabled']);self.stop_btn.state(['!disabled'] if selected_active and self.current else ['disabled']);self.badge.configure(text=labels.get(status,status),foreground=COLORS.get(status,ACC))
        if not self.current:self.refresh_overview();return
        cfg=self.config();live=self.read_live(selected_active)
        if hasattr(self,'adaptive_status') and s.get('adaptive_decision'):
            decision=s['adaptive_decision']
            self.adaptive_status.set('Deze run: '+decision.get('provider','ollama')+' · '+decision.get('reason',''))
        self.refresh_overview(cfg,s)
        for k,v in nd.metrics(s,cfg,live).items():self.metric_vars[k].set(v)
        if s:
            phase=nd.PHASE_NL.get(s.get('phase'),'')
            self.status.set({'RUNNING':f'Night Shift werkt aan je project{(" · "+phase) if phase else ""}.','STARTING':'Night Shift wordt gestart…','CANDIDATE_READY':'Je kandidaat is klaar. Bekijk de preview en beslis of je de wijzigingen wilt toepassen.','STOPPED':'Deze run is gestopt. Je kunt hem hervatten of het resultaat bekijken.','BLOCKED':'Deze run heeft aandacht nodig. Bekijk de details voor de oorzaak.','ERROR':'Er is een fout opgetreden. Bekijk de details voor meer informatie.','LIMIT':s.get('message') or 'De ingestelde runlimiet is bereikt.'}.get(status,s.get('message','')));cycles=int(cfg.get('cycles') or 0);cycle=int(s.get('cycle') or 0);step=int(s.get('step') or 0);per=int(s.get('actions_per_cycle') or 12);sv=s.get('session') if isinstance(s.get('session'),dict) else None
            if sv and sv.get('total'):frac=(max(0,int(sv.get('number') or 1)-1)+(1 if sv.get('done') else (sv.get('passed') or 0)/max(1,sv.get('criteria') or 1)))/sv['total']
            elif cycles:frac=(max(0,cycle-1)+min(1,step/per))/cycles if s.get('phase')=='model' and cycle else cycle/cycles
            else:frac=min(1,step/per) if s.get('phase')=='model' else 0
            self.progress['value']=100 if status=='CANDIDATE_READY' else min(100,100*frac)
            if status in ('RUNNING','STARTING') and not active:self.badge.configure(text='ONDERBROKEN',foreground=RED);self.status.set('De run is onverwacht onderbroken. Kies Verdergaan om hem te hervatten.')
            elif s.get('awaiting_approval') and active:self.badge.configure(text='WACHT OP JOU',foreground=WARN);self.status.set(f'Mijlpaal “{s["awaiting_approval"].get("name")}” is klaar voor jouw akkoord.')
        self.refresh_events();self.monitor.refresh(s,live,selected_active,self.current.name);self.refresh_files();self.refresh_log()
    def read_live(self,active=False):
        p=self.current/'live.json'
        try:sig=(p.stat().st_mtime_ns,active)
        except OSError:
            if not self.live_placeholder:self.set_text(self.live_box,[('Geen live modeldata voor deze run.\n','muted'),('Runs van vóór V0.3.1 hebben geen live.json; hun modelacties staan wel in de Tijdlijn (uit de prompts-map).','muted')]);self.live_placeholder=True
            return {}
        if sig==self.live_sig and self.live_cache is not None:return self.live_cache
        try:live=json_read(p)
        except (OSError,ValueError):return self.live_cache or {}
        self.live_cache=live;self.live_sig=sig;chunks=[]
        if not active and live.get('active'):
            live = dict(live, active=False)
            self.live_cache=live
            chunks.append(('Opgeslagen modelstream · run niet actief\n','muted'))
        try:self.live_who.set(('● ' if live.get('active') else '○ ')+nd.live_model(live).split('\n')[0].replace('Model: ','') if nd.live_model(live) else '')
        except (AttributeError,tk.TclError):pass
        for block in nd.live_text(live).split('\n\n'):
            if block.startswith('──'):head,_,body=block.partition('\n');chunks+=[(head+'\n','h'),(body+'\n\n',None)]
            else:chunks.append((block+'\n\n','ok' if '● ACTIEF' in block else None))
        self.set_text(self.live_box,chunks,scroll=self.autoscroll.get())
        return live
    def cycle_events(self):
        """Events of the current cycle (after the last cycle_start), for the live view."""
        ev=list(getattr(self,'recent_events',[]));start=max((n for n,e in enumerate(ev) if e.get('type')=='cycle_start'),default=-1)
        return ev[start+1:]
    def event_row(self,e):
        k=e.get('type');t=(e.get('t') or '')[11:19];cyc=str(e.get('cycle','') if e.get('cycle') is not None else '');tokens='';dur='';path='';tag=''
        if k=='model':return None
        if k=='action':
            tok=e.get('tokens') or {};tokens=f'{nd.fmt_int(tok.get("prompt_tokens"))}→{nd.fmt_int(tok.get("output_tokens"))}' if tok.get('prompt_tokens') is not None else ''
            dur=nd.fmt_seconds(e['seconds']) if e.get('seconds') is not None else '';what=e.get('action','');path=e.get('path') or '';soort=f'stap {e.get("step","")}'
            text=e.get('reasoning') or ('' if e.get('ok',True) else e.get('result','')) or e.get('result','')
            if not e.get('ok',True):tag='err';text=e.get('result','')+('  |  '+e['reasoning'] if e.get('reasoning') else '')
            elif what=='done':tag='ok'
            elif what in ('edit','multiedit','patch'):path=path or 'meerdere bestanden';text=((e.get('result','')+' · '+(e.get('reasoning') or '')) if e.get('ok',True) else text)
            elif what in ('run','bash','command'):tag='ok' if str(e.get('result','')).startswith('exit 0') else 'warn';text=(e.get('result','').split('\n',1)[0]+' · '+(e.get('reasoning') or ''))
        elif k=='qa':
            soort='QA';what=('OK' if e.get('ok') else 'FAIL')+f' · cyclus {e.get("qa_cycle","")}';w=e.get('webgl') or {}
            text=f'{e.get("errors",0)} fouten · {e.get("warnings",0)} waarschuwingen · {e.get("pages",0)} pagina’s · typecheck {e.get("typecheck","—")} · WebGL {"ja" if w.get("available") else "nee/onbekend"}'+(' · '+' | '.join(e.get('first_errors') or [])[:200] if e.get('first_errors') else '');tag='ok' if e.get('ok') else 'err'
        elif k=='review':
            soort='review';what='akkoord' if e.get('accepted') else 'niet akkoord';text=e.get('summary') or '; '.join(e.get('remaining') or []);tag='ok' if e.get('accepted') else 'warn'
        elif k=='cycle':
            soort='cyclus';d=e.get('diff') or {};what=f'commit {str(e.get("commit",""))[:8]}';text=f'QA {"OK" if e.get("qa_ok") else "FAIL"} ({e.get("errors",0)} fouten) · '+(f'criteria {e["criteria"]}' if e.get('criteria') else f'review {"akkoord" if e.get("review_accepted") else "niet akkoord"}')+f' · {d.get("files",0)} bestanden +{d.get("insertions",0)}/-{d.get("deletions",0)} · {e.get("note","")}';tokens=nd.fmt_int(e.get('tokens'));dur=nd.fmt_seconds(e.get('seconds'));tag='ok' if e.get('qa_ok') else 'warn'
        elif k=='cycle_start':soort='cyclus';what=f'start cyclus {e.get("cycle")}';text=e.get('session_name') or '';tag='muted'
        elif k=='session_start':soort='sessie';what='start';text=f'{e.get("name","")} · {e.get("criteria","?")} criteria';tag='warn'
        elif k=='session_done':soort='sessie';what='afgerond ✓';text=f'{e.get("name","")} · {e.get("cycles","?")} cycli · commit {str(e.get("commit",""))[:8]}';tag='ok'
        elif k=='packages':soort='packages';what='door model' if e.get('by')=='model' else 'vooraf (eigenaar)';text=', '.join(e.get('packages') or [])+(' (dev)' if e.get('dev') else '')+(f' · commit {str(e["commit"])[:8]}' if e.get('commit') else '');tag='warn'
        elif k=='shell':soort='sandbox';what='gestart';text=f'{e.get("name","")} · netwerk {"aan" if e.get("network") else "uit"}';tag='muted'
        elif k=='view':soort='bekijken';what='afbeelding';path=e.get('path','');text=f'{e.get("width","?")}×{e.get("height","?")} · {human_size(e.get("bytes") or 0)}';tag='ok'
        elif k=='web':soort='web';what=e.get('mode','');text=e.get('query') or e.get('url') or '';text+=(f' · {e["results"]} resultaten' if 'results' in e else f' · {human_size(e.get("bytes") or 0)}');tag='muted'
        elif k=='todo':soort='taken';what=f'{e.get("done")}/{e.get("total")} klaar';text=' | '.join(('✓ ' if x.get('status')=='done' else '▶ ' if x.get('status')=='in_progress' else '○ ')+str(x.get('text')) for x in e.get('items') or []);tag='muted'
        elif k=='model_switch':soort='model';what=('→ ' if e.get('ok') else '✗ ')+str(e.get('model',''));text=('gewisseld' + (' · kan afbeeldingen bekijken' if e.get('vision') else '')) if e.get('ok') else str(e.get('reason',''));tag='warn' if e.get('ok') else 'err'
        elif k=='remember':soort='geheugen';what='+ onthouden';text=f'{e.get("note","")} ({e.get("count")} notities)';tag='ok'
        elif k=='forget':soort='geheugen';what='− vergeten';text=e.get('note','');tag='muted'
        elif k=='compact':soort='compact';what=f'#{e.get("number")} · voor stap {e.get("step")}';text=f'≈{nd.fmt_int(e.get("tokens_before"))} tokens · {nd.fmt_int(e.get("chars_before"))} → {nd.fmt_int(e.get("chars_after"))} tekens · {e.get("summary","")}';tag='warn'
        elif k=='workorder':
            soort='werkorder';what='Codex bezig' if e.get('what')=='start' else (f'{e.get("steps")} stap(pen) · {len(e.get("files") or [])} bestand(en)' if e.get('ok') else 'mislukt')
            text=(f'inzet {e.get("run")}/{e.get("max")} · {e.get("session","")}' if e.get('what')=='start' else (e.get('summary') or '') if e.get('ok') else (e.get('error') or ''));dur=nd.fmt_seconds(e.get('seconds')) if e.get('seconds') else '';tag='muted' if e.get('what')=='start' else ('ok' if e.get('ok') else 'warn')
        elif k=='codex':soort='codex';what=('start '+str(e.get('run'))+'/'+str(e.get('max'))) if e.get('what')=='start' else (f'{len(e.get("files") or [])} bestand(en)'+(f' · {len(e.get("reverted") or [])} teruggedraaid' if e.get('reverted') else ''));text=(f'sessie {e.get("session","")} zit vast: Codex springt bij' if e.get('what')=='start' else ((e.get('failure') or '')+' '+(e.get('summary') or '')).strip());dur=nd.fmt_seconds(e.get('seconds')) if e.get('seconds') is not None else '';tag='warn' if e.get('what')=='start' else ('ok' if e.get('ok') else 'err')
        elif k=='progress':soort='voortgang';what=('cyclus gestopt' if e.get('stopped') else 'melding')+f' · {e.get("since_edit")} acties';text='Het model onderzocht lang zonder iets te veranderen.';tag='err' if e.get('stopped') else 'warn'
        elif k=='task':soort='taak';what=e.get('what','');text=e.get('text','');tag='ok' if e.get('what')=='verified' else 'err'
        elif k=='diagnosis':soort='diagnose';what=f'{len(e.get("items") or [])} bekende oorzaak/oorzaken';text=' | '.join(str(x.get('nl')) for x in e.get('items') or []);tag='warn'
        elif k=='loop':soort='lus';what=('cyclus gestopt' if e.get('stopped') else 'waarschuwing')+f' · {e.get("action","")} ×{e.get("repeats")}';path=e.get('path','');text=('Het model herhaalde dezelfde actie; de controller stopte de cyclus (verificatie, daarna een schone context). ' if e.get('stopped') else 'Het model herhaalt zichzelf; de controller gaf een waarschuwing met het bewijs van de schijf. ')+e.get('reasoning','');tag='err' if e.get('stopped') else 'warn'
        elif k=='session_invalid':soort='sessie';what='genegeerd';text='; '.join(e.get('errors') or []);tag='err'
        elif k=='criteria':soort='criteria';what=f'{e.get("passed")}/{e.get("total")} gehaald';text=('open: '+' | '.join(e.get('failing') or [])) if e.get('failing') else 'alle criteria gehaald';tag='ok' if e.get('passed')==e.get('total') else 'warn'
        elif k=='process':
            soort='proces';what=e.get('label','');text=f'exit {e.get("rc")}'+(' · onderbroken' if e.get('interrupted') else '')+(' · log '+e['log'] if e.get('log') else '');dur=nd.fmt_seconds(e.get('seconds'));tag='warn' if e.get('rc') not in (0,) else 'muted'
        elif k=='model_repetition':soort='herhaling';what=e.get('purpose','');text=f'Het model herhaalde steeds dezelfde tekst; antwoord na {e.get("seconds")} s afgebroken (scheelt minuten wachten).';tag='warn'
        elif k=='model_error':soort='modelfout';what=e.get('purpose','');text=f'poging {e.get("attempt")}: {e.get("error","")}';tag='err'
        elif k=='snapshot':soort='snapshot';what=f'{e.get("files")} bestanden';text=f'{human_size(e.get("bytes") or 0)} · {e.get("assets")} assets'+(' · GLB: '+', '.join(Path(x).name for x in e.get('glb') or []) if e.get('glb') else ' · geen GLB in snapshot');tag='muted'
        elif k=='run':soort='run';what=e.get('status','');text=e.get('reason') or f'V{e.get("version")} · {e.get("model")} · {e.get("hours")} u / {e.get("cycles")} cycli';tag={'CANDIDATE_READY':'ok','ERROR':'err','BLOCKED':'warn'}.get(e.get('status'),'')
        else:soort=k;what='';text=json.dumps(e,ensure_ascii=False)
        return (t,cyc,soort,one_line(what,80),path,one_line(text),tokens,dur),tag
    def add_events(self,events):
        last=None
        if not hasattr(self,'recent_events'):self.recent_events=[]
        self.recent_events.extend(events);del self.recent_events[:-800]
        for e in events:
            row=self.event_row(e)
            self.monitor.add(e,row)
            report=codex_report(e)
            if report:
                reps=self.__dict__.setdefault('codex_reports',[])
                if e.get('what')!='start' and reps and reps[-1][0]==(e.get('type'),e.get('cycle')):reps[-1]=((e.get('type'),e.get('cycle')),report)  # result replaces its own 'bezig' line
                else:reps.append(((e.get('type'),e.get('cycle')),report))
                del reps[:-30]
                self.set_text(self.codex_result,('\n\n'+'─'*60+'\n\n').join(r for _,r in reversed(reps)))
            if not row:continue
            values,tag=row;self.event_n+=1;iid=f'e{self.event_n}';self.event_data[iid]=e;self.timeline.insert('','end',iid=iid,values=values,tags=(tag,) if tag else ());last=iid
        kids=self.timeline.get_children()
        if len(kids)>4000:
            for iid in kids[:len(kids)-4000]:self.timeline.delete(iid);self.event_data.pop(iid,None)
        if events:
            self.monitor.update_count();self.monitor.latest()
        if last and self.autoscroll.get():self.timeline.see(last)
    def refresh_events(self):
        p=self.current/'events.jsonl'
        if p.is_file():
            if not self.has_events:clear_tree(self.timeline);self.event_data.clear();self.recent_events=[];self.monitor.clear();self.has_events=True
            events,self.event_offset=nd.read_events(p,self.event_offset);self.add_events(events);return
        count=len(list((self.current/'prompts').glob('cycle-*-step-*.json'))) if (self.current/'prompts').is_dir() else 0
        if count!=self.legacy_count:
            self.legacy_count=count;clear_tree(self.timeline);self.event_data.clear();self.recent_events=[];self.monitor.clear();self.add_events(nd.legacy_actions(self.current))
    def show_event(self):
        sel=self.timeline.selection()
        if not sel:return
        e=self.event_data.get(sel[0]) or {};chunks=[]
        title=f'{e.get("type","")} · cyclus {e.get("cycle","")}'+(f' · stap {e["step"]}' if e.get('step') else '')+(f' · {e["t"]}' if e.get('t') else '')
        chunks.append((title+'\n','h'))
        if e.get('type')=='action':
            chunks.append((f'actie: {e.get("action")}  {e.get("path") or ""}\n',None))
            if e.get('reasoning'):chunks+=[('\nREDENERING\n','h'),(str(e['reasoning'])+'\n',None)]
            if e.get('thinking'):chunks+=[('\nDENKSTAPPEN (laatste deel)\n','h'),(str(e['thinking'])+'\n','muted')]
            if e.get('tokens'):tk_=e['tokens'];chunks+=[('\nMODEL\n','h'),(f'prompt {nd.fmt_int(tk_.get("prompt_tokens"))} tokens · output {nd.fmt_int(tk_.get("output_tokens"))} · {tk_.get("tokens_per_second") or "—"} tok/s · prompt-eval {tk_.get("prompt_seconds") or "—"} s · context {tk_.get("context_used") or "—"}% · stop: {tk_.get("done_reason")}\n',None)]
            chunks+=[('\nRESULTAAT VAN DE CONTROLLER\n','h'),(str(e.get('result',''))+'\n','err' if not e.get('ok',True) else None)]
        else:
            for key,val in e.items():
                if key in ('t','type'):continue
                chunks.append((f'{key}: ','h'));chunks.append(((json.dumps(val,ensure_ascii=False,indent=1) if isinstance(val,(dict,list)) else str(val))+'\n',None))
        self.set_text(self.event_box,chunks)
    def refresh_files(self):
        run=self.current;sig=[]
        for p in [run/'baseline-qa.json',run/'baseline-review.json',run/'sessions.json',run/'sessions-state.json',run/'memory.json',run/'todo.json',*nd.cycle_files(run)]:
            try:sig.append((p.name,p.stat().st_mtime))
            except OSError:pass
        sig=tuple(sig)
        if sig==self.files_sig:return
        self.files_sig=sig
        label,qa=nd.latest_qa(run);self.refresh_qa(label,qa);self.refresh_checks(label,qa);self.refresh_cycles();self.refresh_review();self.refresh_shots(qa);self.refresh_sessions();self.refresh_memory()
        self.evidence_text.set(nd.progress_evidence(run))
    def refresh_qa(self,label,qa):
        clear_tree(self.qa_tree)
        if not qa:self.qa_head.set('Nog geen QA-resultaat');self.set_text(self.qa_box,'');return
        w=qa.get('webgl') or {};errors=qa.get('errors') or [];warnings=qa.get('warnings') or []
        self.qa_head.set(f'{label} · {"OK" if qa.get("ok") else "FAIL"} · {len(errors)} fouten · {len(warnings)} waarschuwingen · typecheck: {qa.get("typecheck","—")} · '+(f'build exit {qa.get("build_exit_code")} · QA exit {qa.get("qa_exit_code","—")}' if 'build_exit_code' in qa else f'exit {qa.get("exit_code","—")} (build of QA)')+' · WebGL: '+(f'{w.get("version")} ({w.get("renderer") or "?"})' if w.get('available') else ('niet beschikbaar' if w else 'niet gemeten (V0.3)'))+(f' · QA-duur {nd.fmt_seconds(qa["durationMs"]/1000)}' if qa.get('durationMs') else ''))
        if qa.get('mode') == 'none':
            self.qa_head.set(label + ' · Browsercontrole staat uit in dit profiel. Route- en DOM-criteria zijn nog niet gemeten.')
        for row in nd.qa_route_rows(qa):
            bad=row[2]!='200' or row[3]=='—' or row[4] not in ('1','—') or (row[5].endswith('px') and float(row[5][:-2] or 0)>3) or row[6] not in ('0','—')
            self.qa_tree.insert('','end',values=row,tags=('err',) if bad else ())
        chunks=[(f'FOUTEN ({len(errors)})\n','h')]+[('• '+str(x)+'\n','err') for x in errors]+[(f'\nWAARSCHUWINGEN ({len(warnings)})\n','h')]+[('• '+str(x)+'\n','warn') for x in warnings]
        vis=[(r['route'],sel,v) for r in qa.get('routes') or [] for sel,v in (r.get('visible') or {}).items()]
        if vis:chunks+=[('\nZICHTBAARHEID (gemeten op de screenshot: % pixels dat afwijkt van de achtergrond)\n','h')]+[(f'{route} {sel}: '+(f'{v.get("pct",0):g}% in {v.get("w")}×{v.get("h")}' if v.get('found') else 'niet gevonden')+(f' — {v["note"]}' if v.get('note') else '')+'\n','ok' if v.get('found') and (v.get('pct') or 0)>=5 else 'err') for route,sel,v in vis]
        big=[r for r in qa.get('routes') or [] if r.get('largest')]
        if big:chunks+=[('\nGROOTSTE BESTANDEN PER PAGINA (desktop)\n','h')]+[(f'{r["route"]}: '+', '.join(f'{x["url"]} {human_size(x["bytes"])}' for x in r['largest'])+'\n',None) for r in big if r.get('viewport')=='desktop']
        if not qa.get('ok') and qa.get('log_tail'):chunks+=[('\nBUILD/QA-LOG (laatste regels)\n','h'),('\n'.join(str(qa['log_tail']).splitlines()[-40:])+'\n','muted')]
        self.set_text(self.qa_box,chunks)
    def refresh_cycles(self):
        clear_tree(self.cycle_tree)
        for row in nd.cycle_rows(self.current):
            tag='ok' if row[5].endswith('✓') or (row[3]=='OK' and row[5]=='akkoord') else ('err' if row[3]=='FAIL' else 'warn');self.cycle_tree.insert('','end',values=row,tags=(tag,))
    def show_cycle(self):
        sel=self.cycle_tree.selection()
        if not sel:return
        name=self.cycle_tree.item(sel[0],'values')[0]
        d=nd.safe_json(self.current/('baseline-qa.json' if name=='Baseline' else f'cycle-{int(name):03d}.json')) or {}
        qa=d if name=='Baseline' else d.get('qa') or {};review=(nd.safe_json(self.current/'baseline-review.json') if name=='Baseline' else d.get('review')) or {}
        diff=d.get('diff') or {};chunks=[(f'{name}\n','h')]
        if d.get('note'):chunks+=[('Notitie model: ','h'),(str(d['note'])+'\n',None)]
        if diff:chunks+=[(f'\nWIJZIGINGEN ({diff.get("files",0)} bestanden, +{diff.get("insertions",0)}/-{diff.get("deletions",0)})\n','h')]+[('  '+x+'\n',None) for x in diff.get('paths') or []]
        chunks+=[(f'\nQA-FOUTEN ({len(qa.get("errors") or [])})\n','h')]+[('• '+str(x)+'\n','err') for x in (qa.get('errors') or [])[:40]]
        if isinstance(d.get('criteria'),list):
            sn=d.get('session') or {};chunks+=[(f'\nSESSIE {sn.get("number","")}: {sn.get("name","")}\n','h')]
            for r in d['criteria']:chunks+=[(' ✓ ' if r.get('ok') else ' ✗ ','ok' if r.get('ok') else 'err'),(f'[{r.get("kind")}] {r.get("text")}\n',None),(f'     {r.get("evidence","")}\n','muted')]
            if review.get('summary'):chunks+=[('\nModeloordeel: ','h'),(str(review['summary'])+'\n',None)]
        else:
            chunks+=[('\nREVIEW: '+('akkoord' if review.get('accepted') else 'niet akkoord')+'\n','h')]+([(str(review['summary'])+'\n',None)] if review.get('summary') else [])+[('• '+str(x)+'\n','warn') for x in (review.get('remaining') or [])[:40]]
        self.set_text(self.cycle_box,chunks)
    def refresh_review(self):
        files=nd.cycle_files(self.current);last=nd.safe_json(files[-1]) if files else None
        if isinstance(last,dict) and isinstance(last.get('criteria'),list):
            rv=last.get('review') or {};sn=last.get('session') or {};res=last['criteria'];ok=sum(1 for x in res if x.get('ok'))
            chunks=[(f'Cyclus {last.get("cycle")} · sessie {sn.get("number","")}: {sn.get("name","")}\n','h'),(f'{ok}/{len(res)} criteria gehaald'+(' — SESSIE AFGEROND\n' if ok==len(res) else '\n'),'ok' if ok==len(res) else 'warn')]
            if rv.get('summary'):chunks+=[('\nModeloordeel (samenvatting)\n','h'),(str(rv['summary'])+'\n',None)]
            if rv.get('reasoning'):chunks+=[('\nRedenering van de beoordelaar\n','h'),(str(rv['reasoning'])+'\n',None)]
            chunks.append(('\nCriteria\n','h'))
            for x in res:chunks+=[(' ✓ ' if x.get('ok') else ' ✗ ','ok' if x.get('ok') else 'err'),(f'[{x.get("kind")}] {x.get("text")}\n',None),(f'     {x.get("evidence","")}\n','muted')]
            chunks.append(('\nAuto-criteria controleert de controller zelf; modelcriteria beoordeelt hetzelfde model dat de code schrijft.\n','muted'));self.set_text(self.review_box,chunks);return
        r=nd.latest_review(self.current)
        if not r:self.set_text(self.review_box,[('Nog geen review. De modelreview draait pas nadat build en browser-QA slagen.','muted')]);return
        chunks=[(f'{r.get("_label")} · ','h'),review_verdict(r)]
        if r.get('_label')=='Baseline' and not r.get('summary'):chunks.append(('Geen modelreview: die draait pas als build en browser-QA slagen. Hieronder de openstaande QA-punten.\n','muted'))
        if r.get('summary'):chunks+=[('\nSamenvatting\n','h'),(str(r['summary'])+'\n',None)]
        if r.get('reasoning'):chunks+=[('\nRedenering\n','h'),(str(r['reasoning'])+'\n',None)]
        rem=r.get('remaining') or []
        if isinstance(rem,str):rem=[rem]
        chunks+=[(f'\nNog open ({len(rem)})\n','h')]+[('• '+str(x)+'\n','warn') for x in rem]
        v=r.get('visual_review')
        if isinstance(v,dict):chunks+=[('\nVisuele AI-review (experimenteel)\n','h'),(('akkoord' if v.get('accepted') else 'niet akkoord')+(' · '+str(v.get('summary')) if v.get('summary') else '')+(' · fout: '+str(v['error']) if v.get('error') else '')+'\n',None)]+[('• '+str(x)+'\n','warn') for x in (v.get('remaining') or [])]
        chunks.append(('\nEen modelreview is geen menselijke ontwerpacceptatie; hetzelfde model schrijft en beoordeelt.\n','muted'))
        self.set_text(self.review_box,chunks)
    def refresh_shots(self,qa):
        paths=nd.screenshots(qa)
        if paths==self.shot_paths:return
        self.shot_paths=paths;self.shot_list.delete(0,'end')
        for p in paths:self.shot_list.insert('end',p.name)
        if paths:self.shot_list.selection_set(0);self.show_shot()
    def open_v2(self):
        """Start the NightShift service if needed (detached: it keeps the queue when this window closes) and open the Edge app window."""
        def work():
            try:
                import nightshift_service as nsv; nsv.open_app(self.control.home)
            except Exception as e:
                self.root.after(0,lambda:messagebox.showerror('Mission Control (V2)',f'V2 kon niet openen: {e}\n\nIs de frontend gebouwd? (NightShift-V2\\apps\\desktop: npm run build)'))
        threading.Thread(target=work,daemon=True).start()
    def _reshow_shot(self):
        """Re-fit the screenshot after the window or pane changes size (debounced)."""
        if getattr(self,'_reshow_job',None):
            try:self.root.after_cancel(self._reshow_job)
            except tk.TclError:pass
        self._reshow_job=self.root.after(200,self.show_shot)
    def show_shot(self):
        sel=self.shot_list.curselection()
        if not sel or sel[0]>=len(self.shot_paths):return
        try:
            path=self.shot_paths[sel[0]];img=tk.PhotoImage(file=str(path))
            self.photo=fit_photo(img,max(320,self.shot_label.winfo_width()-16),max(240,self.shot_label.winfo_height()-16) if self.shot_label.winfo_height()>50 else 10**6);self.shot_label.configure(image=self.photo,text='')
            self.dashboard_photo=fit_photo(img,max(320,self.preview_label.winfo_width()-24),max(240,self.preview_label.winfo_height()-24))
            self.preview_label.configure(image=self.dashboard_photo,text='')
            result='De voorbeeldweergave is een screenshot uit de browsercontrole. Open de live website om ermee te werken.'
            self.preview_caption.set(result)
        except (tk.TclError,OSError) as e:self.shot_label.configure(image='',text='Kan screenshot niet tonen: '+str(e))
    def open_shot(self):
        sel=self.shot_list.curselection()
        if sel and os.name=='nt':os.startfile(str(self.shot_paths[sel[0]]))
    def refresh_log(self):
        f=self.current/'nightshift.log'
        if not f.exists():f=self.current/'worker-bootstrap.log'
        if f.is_file():
            with f.open('rb') as h:h.seek(max(0,f.stat().st_size-24000));text=h.read().decode('utf-8','replace')
            if text!=self.last_log:self.last_log=text;self.set_text(self.log,text,scroll=True)
    def cfg_status(self):
        """Per configuration tab: (ok, what is missing). Used for the ✓/• marks and the readiness line."""
        miss=[[],[],[],[]]
        proj=self.project.get().strip()
        try:prof=pr.resolve_profile(self.preset.get(),self.profile_overrides)
        except ValueError:prof=None;miss[0].append('profiel ongeldig')
        if not proj and not (prof or {}).get('scaffold'):miss[0].append('kies een projectmap (of importeer een bootstrap)')
        elif proj and not Path(proj).is_dir():miss[0].append('projectmap bestaat niet')
        m=self.model.get().strip()
        if not m:miss[1].append('kies een model')
        elif self.model_tags and m not in self.model_tags:miss[1].append('model niet lokaal aanwezig')
        goal=self.goal.get('1.0','end').strip()
        try:want=int(self.ctx.get() or CTX)
        except ValueError:want=CTX
        floor=min_useful_ctx(prompt_goal_chars(len(goal)))
        if goal and goal!=GOAL.strip() and want<floor:miss[1].append(f'context {nd.fmt_int(want)} is te klein voor dit doel (minimaal {nd.fmt_int(floor)})')
        if not goal or goal==GOAL.strip():miss[2].append('laad of schrijf een doel')
        elif len(goal)>GOAL_LIMIT:miss[2].append('doel te lang')
        bad=[d.get('name') for d in self.plan if sess.validate_session(d)]
        if bad:miss[2].append('ongeldige sessie: '+', '.join(str(x) for x in bad[:2]))
        if any(sess.needs_vision(sess.parse_criteria(d.get('criteria') or [])) for d in self.plan):
            caps=(self.model_meta.get(m) or (None,None))[1];rcaps=(self.model_meta.get(self.escalation.get().strip()) or (None,None))[1]
            if caps is not None and 'vision' not in caps and not (rcaps and 'vision' in rcaps):miss[1].append('sessies laten het model screenshots beoordelen (look): kies een model of reserve dat kan kijken (vision)')
        if self.escalation.get().strip()==CODEX_LABEL:
            if not self.codex_ok.get():miss[1].append('vink “Codex mag bijspringen” aan, of kies een andere reserve')
            elif self.codex_info.get().startswith('Codex niet gevonden'):miss[1].append('Codex is niet geïnstalleerd op deze pc')
        if not self.downloads.get():miss[3].append('vink “downloads toestaan” aan')
        return miss
    def update_cfg_status(self):
        if not hasattr(self,'sec_marks'):return
        miss=self.cfg_status()
        for v,mm in zip(self.sec_marks,miss):v.set('' if not mm else 'Nog nodig: '+' · '.join(mm))
        self.refresh_stepper()
        todo=[x for mm in miss for x in mm]
        self.ready_info.set('Startklaar ✓ — controleer de samenvatting na START.' if not todo else 'Nog nodig: '+' · '.join(todo))
        try:self.ready_label.configure(foreground=GREEN if not todo else WARN)
        except Exception:pass
    # ---------- V1.0: bootstraps, profiles, approval, resume ----------
    def preset_changed(self,save=True):
        try:
            prof=pr.resolve_profile(self.preset.get(),self.profile_overrides);kind=(prof.get('deps') or {}).get('kind')
            ver=[x for x in (f'build `{prof["build"]["command"]}`' if prof.get('build') else '',('tests '+', '.join(t['id'] for t in prof['tests'])) if prof.get('tests') else '',f'server :{prof["server"]["port"]}' if prof.get('server') else '',{'static':'browser-QA op de output','server':'browser/HTTP tegen de app'}.get(prof['qa'].get('mode'),''),('services '+', '.join(s['name'] for s in prof['services'])) if prof.get('services') else '',f'acceptatietests in {prof["acceptance"]["dir"]}/' if prof.get('acceptance') else '') if x]
            self.profile_info.set(f'{prof.get("label")} · {pr.DEPS[kind]["label"]} · image {prof["runtime"]["image"]}'+(f' · aangepast: {", ".join(sorted(self.profile_overrides))}' if self.profile_overrides else '')+f'\nVerificatie: {"; ".join(ver) or "alleen sessiecriteria"}')
        except ValueError as e:self.profile_info.set('Profiel ongeldig: '+str(e)[:300])
        if save:self.save_prefs()
    def detect_profile(self):
        name,why=pr.detect_preset(self.project.get())
        if name!=self.preset.get() and self.profile_overrides and not messagebox.askyesno('Profiel',f'Gedetecteerd: {name} ({why}). Eigen profielaanpassingen wissen en overschakelen?'):return
        if name!=self.preset.get():self.profile_overrides={}
        self.preset.set(name);self.preset_changed();self.status.set(f'Profiel gedetecteerd: {name} ({why})')
    def edit_profile(self):
        top=tk.Toplevel(self.root);top.title('Profiel bewerken — aanpassingen op '+self.preset.get());top.configure(bg=PANEL);top.geometry('860x720');top.transient(self.root)
        frm=ttk.Frame(top,style='Card.TFrame',padding=12);frm.pack(fill='both',expand=True)
        ttk.Label(frm,text='Alleen wat afwijkt van het basisprofiel (JSON). Sleutels: runtime{image,env} · deps{kind,preinstall} · build{command,output} · typecheck · tests[{id,command,kind,timeout}] · server{start,port,ready,timeout} · qa{mode,routes,html_checks,crawl,viewports} · http[{method,path,status,contains}] · services[{name,image,env,ready,port}] · env · files{exclude,protected,readonly,dirs} · acceptance{dir,command,source} · scaffold{command} · prompt{role,facts}',style='CardMuted.TLabel',wraplength=820,justify='left').pack(anchor='w')
        txt=tk.Text(frm,bg=BG,fg=FG,insertbackground=FG,font=('Consolas',10),relief='flat',undo=True,wrap='none');txt.pack(fill='both',expand=True,pady=6);txt.insert('1.0',json.dumps(self.profile_overrides,indent=2,ensure_ascii=False))
        base=tk.Text(frm,height=8,bg=TEXTBG,fg=MUTED,font=('Consolas',8),relief='flat',wrap='none');base.pack(fill='x');base.insert('1.0','BASISPROFIEL '+self.preset.get()+':\n'+json.dumps({k:v for k,v in pr.all_presets()[self.preset.get()].items() if k not in ('label','description')},indent=1,ensure_ascii=False));base.configure(state='disabled')
        err=tk.StringVar();ttk.Label(frm,textvariable=err,foreground=RED,wraplength=820).pack(anchor='w')
        def save():
            try:
                d=json.loads(txt.get('1.0','end') or '{}')
                if not isinstance(d,dict):raise ValueError('JSON-object verwacht')
                pr.resolve_profile(self.preset.get(),d)
            except ValueError as e:err.set('Niet opgeslagen: '+str(e)[:600]);return False
            self.profile_overrides=d;self.preset_changed();top.destroy();return True
        bar=ttk.Frame(frm,style='Card.TFrame');bar.pack(fill='x');self.app.btn(bar,'Opslaan',save,True);self.app.btn(bar,'Annuleren',top.destroy)
        self.last_profile_dialog={'top':top,'text':txt,'save':save,'error':err};return top
    def apply_bootstrap(self,boot,variant=None):
        v=dict(pr.variants(boot)).get(variant or 'Basis',boot);proj=v.get('project') or {};agent=pr.deep_merge(pr.AGENT_DEFAULTS,v.get('agent') or {});prof=dict(v.get('profile') or {})
        self.mcp_selection=v.get('mcp',{});self.compact_output.set(v.get('compact_output',False))
        if not self.project.get().strip():
            self.project.set(proj.get('source') or '')
            if not self.project.get().strip():self.direct_work.set(False)  # from scratch: no folder to work in directly
        self.preset.set(proj.get('preset') or 'static-site')
        qa=dict(prof.get('qa') or {});routes=qa.pop('routes',None)
        if routes is None:routes=(pr.all_presets()[self.preset.get()].get('qa') or {}).get('routes') or []
        if qa:prof['qa']=qa
        else:prof.pop('qa',None)
        deps=dict(prof.get('deps') or {});pre=deps.pop('preinstall',[])
        if deps:prof['deps']=deps
        else:prof.pop('deps',None)
        self.profile_overrides=prof;self.routes.set(', '.join(routes));self.packages.set(', '.join(pre))
        if agent.get('model'):self.model.set(agent['model'])
        self.ctx.set(str(agent['num_ctx']));self.actions.set(str(agent['actions']));self.compact.set(str(agent['auto_compact']));self.hours.set(f'{agent["hours"]:g}');self.cycles.set(str(agent['cycles']));self.think.set(bool(agent.get('think')))
        al=agent.get('allow') or {};self.allow_cmds.set(al.get('commands',True));self.cmd_net.set(al.get('network',True));self.model_pkgs.set(al.get('packages',True));self.allow_fetch.set(al.get('fetch',True));self.plugins.set(al.get('plugins',False))
        m=agent.get('models') or {};self.reviewer.set('');self.vision_model.set('');self.escalation.set(CODEX_LABEL if m.get('escalation')=='codex' else (m.get('escalation') or ''));self.reserve_changed(save=False);self.esc_after.set(str(m.get('escalation_after',3)));self.auto_ctx.set(bool((agent.get('perf') or {}).get('auto_ctx')))
        cx=pr.codex_settings(agent)  # permission for Codex stays what the owner set on this pc
        if 'workorder' in cx:self.codex_workorder.set(cx['workorder'])
        if 'proactive' in cx:self.codex_proactive.set(cx['proactive'])
        if 'workorder_max' in cx:self.codex_workorder_max.set(str(cx['workorder_max']))
        self.goal.delete('1.0','end');self.goal.insert('1.0',v.get('goal') or '');self.count_goal()
        self.plan=[{k2:v2 for k2,v2 in dict(s,id=s.get('id') or sess.new_id()).items() if k2!='model'} for s in v.get('sessions') or []];self.plan_changed()  # one model for the whole run
        self.bootstrap=boot;ideas=len(boot.get('ideas') or []);self.boot_label.set(f'{boot["name"]}'+(f' · {ideas} idee(ën)' if ideas else '')+(f' · variant {variant}' if variant and variant!='Basis' else ''))
        self.preset_changed();self.update_model_info()
    def restore_bootstrap_ref(self):
        """After a restart the settings (incl. the goal) come back from prefs; remember which bootstrap they came from."""
        ref=self.prefs.get('bootstrap') if isinstance(self.prefs.get('bootstrap'),dict) else {}
        if not ref.get('name'):return
        self.boot_label.set(f'{ref["name"]} (instellingen van vorige keer)')
        try:
            if ref.get('path') and Path(ref['path']).is_file():self.bootstrap=pr.load_bootstrap(ref['path']);self.bootstrap_path=ref['path']
        except (ValueError,OSError):self.bootstrap=None
    def import_bootstrap(self):
        f=filedialog.askopenfilename(title='Bootstrap importeren',filetypes=[('Night Shift bootstrap','*.nsboot.json *.json'),('Alle bestanden','*.*')],initialdir=str(Path(__file__).with_name('bootstraps')))
        if not f:return
        try:boot=pr.load_bootstrap(f)
        except ValueError as e:messagebox.showerror('Bootstrap',str(e));return
        if (self.plan or self.goal.get('1.0','end').strip() not in ('',GOAL)) and not messagebox.askyesno('Bootstrap',f'“{boot["name"]}” laden? De gekozen projectmap blijft geselecteerd. Profiel, doel, sessieplan en agent-instellingen worden geladen.'):return
        source=self.project.get().strip() or (boot.get('project') or {}).get('source')
        if source and not Path(source).is_dir():
            selected=filedialog.askdirectory(parent=self.root,title='Projectmap ontbreekt — kies de map voor deze bootstrap',mustexist=True)
            if not selected:return
            self.project.set(selected)
        self.bootstrap_path=f;self.apply_bootstrap(boot);self.save_prefs();self.status.set(f'Bootstrap geladen: {boot["name"]} ({len(boot.get("sessions") or [])} sessies, {len(boot.get("ideas") or [])} ideeën)')
    def export_bootstrap(self):
        try:cfg=self.build_config()
        except ValueError as e:messagebox.showerror('Exporteren',str(e));return
        name=(self.bootstrap or {}).get('name') or Path(cfg['project'] or 'project').name or 'project'
        boot=pr.export_bootstrap(cfg,name)
        if self.bootstrap and self.bootstrap.get('ideas'):boot['ideas']=self.bootstrap['ideas']
        errs=pr.validate_bootstrap(boot)
        if errs and not messagebox.askyesno('Exporteren','Deze bootstrap is nog niet startklaar:\n• '+'\n• '.join(errs[:8])+'\n\nToch opslaan?'):return
        f=filedialog.asksaveasfilename(title='Bootstrap opslaan',defaultextension='.nsboot.json',initialfile=re_safe(name)+'.nsboot.json',filetypes=[('Night Shift bootstrap','*.nsboot.json')])
        if not f:return
        Path(f).write_text(json.dumps(boot,indent=2,ensure_ascii=False)+'\n',encoding='utf-8');self.status.set('Bootstrap opgeslagen: '+f)
    def queue_ideas(self):
        if not self.bootstrap:messagebox.showinfo('Ideeën','Importeer eerst een bootstrap met "ideas" (of zet de huidige instellingen in de wachtrij via Exporteren → Importeren).');return
        top=tk.Toplevel(self.root);top.title('Varianten in de wachtrij zetten');top.configure(bg=PANEL);top.geometry('640x460');top.transient(self.root)
        frm=ttk.Frame(top,style='Card.TFrame',padding=12);frm.pack(fill='both',expand=True)
        ttk.Label(frm,text='Elke variant wordt een eigen run met een eigen kandidaat. Ze draaien na elkaar (één tegelijk) zolang de launcher of de API open is. Model, context, uren en acties komen uit de huidige instellingen links.',style='CardMuted.TLabel',wraplength=600).pack(anchor='w')
        picks=[]
        for label,v in pr.variants(self.bootstrap):
            var=tk.BooleanVar(value=label!='Basis');picks.append((label,var));ttk.Checkbutton(frm,text=label+(f' — {len(v.get("sessions") or [])} sessies' if v.get('sessions') else ''),variable=var).pack(anchor='w')
        def go():
            chosen=[l for l,v in picks if v.get()]
            if not chosen:return
            try:
                over={'model':self.model.get().strip(),'num_ctx':int(self.ctx.get() or CTX),'hours':float(self.hours.get().replace(',','.')),'actions':int(self.actions.get() or ACTIONS)}
                plan = dict(self.bootstrap, project=dict(self.bootstrap.get('project') or {}, source=self.project.get().strip()), mcp=self.mcp_selection, compact_output=self.compact_output.get())
                n=self.control.enqueue_bootstrap(plan,chosen,over,codex=self.codex_cfg());started=self.control.pump()
            except Exception as e:messagebox.showerror('Wachtrij',str(e));return
            top.destroy();self.status.set(f'{n} variant(en) in de wachtrij'+(f'; gestart: {started}' if started else ' (start na de huidige run)'));self.refresh_platform()
        bar=ttk.Frame(frm,style='Card.TFrame');bar.pack(fill='x',pady=(10,0));self.app.btn(bar,'In wachtrij zetten',go,True);self.app.btn(bar,'Annuleren',top.destroy)
        self.last_ideas_dialog={'top':top,'picks':picks,'go':go};return top
    def delete_selected_run(self,run_id=None):
        rid=run_id or (self.current.name if self.current else '')
        if not rid:return
        try:
            self.control.deletion_target(rid)
            if not messagebox.askyesno('Run verwijderen',f'Run {rid} uit het overzicht verwijderen?\n\nDe runmap met logboeken, controles en eventuele werkkopie gaat naar DeletedRuns. Je kunt hem daar terugvinden. Een externe projectmap blijft behouden.',parent=self.root):
                return
            destination=self.control.delete_run(rid)
        except (ncontrol.ControlError,OSError,ValueError) as error:
            messagebox.showerror('Verwijderen mislukt',str(error),parent=self.root)
            return
        if self.current and self.current.name==rid:
            self.current=None;self.selected_run.set('');self.reset_views()
        self.refresh_runs()
        self.status.set('Run verwijderd uit het overzicht.')
        self.app.note('Run verplaatst naar '+str(destination))
    def resume_run(self):
        if not self.current:return
        s=self.state()
        if s.get('status') in TERMINAL:
            self.continue_run()
            if not self.config_visible:self.toggle_config()
            self.status.set('Vervolg met bestaand werk voorbereid. Kies de looptijd en klik START NIGHT SHIFT.')
            return
        if not messagebox.askyesno('Hervatten',f'Run {self.current.name} hervatten vanaf cyclus {s.get("cycle",0)}? Niet-geverifieerde wijzigingen van de onderbroken cyclus worden eerst vastgelegd; de resterende looptijd telt door.'):return
        try:self.control.resume(self.current.name);self.status.set('Hervatten gestart…');self.app.note('Night Shift hervat: '+self.current.name)
        except ncontrol.ControlError as e:messagebox.showerror('Hervatten',str(e))
    def try_auto_resume(self,attempt=0):
        """After a reboot/power cut: resume the newest interrupted run once Docker and Ollama are reachable (max ~10 min)."""
        try:runs=self.control.interrupted_runs()
        except Exception:return
        if not runs or self.control.active():return
        ok_o=ok_d=False
        try:ok_o=bool(perf.ollama('/api/version',timeout=3))
        except Exception:pass
        try:ok_d=subprocess.run(['docker','info','--format','{{.OSType}}'],capture_output=True,text=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout.strip()=='linux'
        except Exception:pass
        if not (ok_o and ok_d):
            if attempt<20:self.status.set(f'Onderbroken run {runs[0]} gevonden; wachten op '+' en '.join(x for x,ok in (('Ollama',ok_o),('Docker',ok_d)) if not ok)+' om automatisch te hervatten…');self.root.after(30000,lambda:self.try_auto_resume(attempt+1))
            return
        try:
            rid=self.control.auto_resume()
            if rid:self.current=self.runs/rid;self.selected_run.set(rid);self.refresh_runs();self.app.note('Onderbroken run automatisch hervat: '+rid);self.status.set('Onderbroken run automatisch hervat: '+rid)
        except ncontrol.ControlError as e:self.status.set('Automatisch hervatten niet gelukt: '+str(e))
    def close_session(self):
        v=self.selected_run_session()
        if not v:
            v=next((x for x in nd.session_view(self.current) if x['status'] in ('active','awaiting_approval')),None) if self.current else None
        if not v or v['status'] not in ('active','awaiting_approval'):messagebox.showinfo('Sessie afronden','Selecteer de sessie waaraan nu gewerkt wordt.');return
        if not messagebox.askyesno('Sessie afronden',f'Ben je tevreden met “{v["name"]}”?\n\nNight Shift maakt de lopende stap af, controleert nog één keer (build en QA) en sluit de sessie dan, ook als nog niet alle doelen groen zijn. Daarna gaat hij door met de volgende sessie; was dit de laatste, dan rondt de run af.'):return
        try:self.control.accept_session(self.current.name,v['id']);self.status.set(f'Sessie “{v["name"]}” wordt afgerond na de lopende stap.');self.app.note('Sessie afgerond door eigenaar: '+v['name'])
        except ncontrol.ControlError as e:messagebox.showerror('Sessie afronden',str(e))
    def decide(self,decision):
        v=self.selected_run_session()
        if not v or v['status']!='awaiting_approval':messagebox.showinfo('Goedkeuring','Selecteer een sessie met status WACHT OP GOEDKEURING.');return
        note=''
        if decision=='reject':
            top=tk.Toplevel(self.root);top.title('Afwijzen');top.configure(bg=PANEL);top.geometry('560x300');top.transient(self.root)
            ttk.Label(top,text='Wat moet beter? Het model krijgt dit als eerste punt in de volgende cyclus.',style='CardMuted.TLabel').pack(anchor='w',padx=10,pady=6)
            t=tk.Text(top,height=8,bg=BG,fg=FG,insertbackground=FG,wrap='word');t.pack(fill='both',expand=True,padx=10)
            def send():
                try:self.control.approve(self.current.name,v['id'],'reject',t.get('1.0','end').strip());top.destroy();self.status.set('Afgewezen; de sessie gaat verder met jouw feedback.')
                except ncontrol.ControlError as e:messagebox.showerror('Afwijzen',str(e))
            b=ttk.Frame(top);b.pack(fill='x',padx=10,pady=6);self.app.btn(b,'Afwijzen en terugsturen',send,True);self.app.btn(b,'Annuleren',top.destroy);self.last_reject_dialog={'top':top,'text':t,'send':send};return
        extra=' De acceptatietests worden daarna vergrendeld: het model kan ze niet meer wijzigen.' if v.get('acceptance') else ''
        if not messagebox.askyesno('Goedkeuren',f'Sessie “{v["name"]}” goedkeuren?{extra} Bekijk eerst de wijzigingen in de kandidaat (knop Kandidaat).'):return
        try:self.control.approve(self.current.name,v['id'],'approve');self.status.set('Goedgekeurd; de run gaat verder.')
        except ncontrol.ControlError as e:messagebox.showerror('Goedkeuren',str(e))
    def adopt_run(self):
        """Apply the run (and the runs it continued from) to the original project: back-up, dry run, then apply."""
        import nightshift_adopt as ad
        if not self.current:return
        if self.config().get('direct_work'):messagebox.showinfo('Projectmap','Deze run schrijft al direct in de projectmap.');return
        if self.run_active():messagebox.showinfo('Overnemen','Deze run loopt nog. Overnemen kan als hij klaar is (en de laatste sessie is goedgekeurd).');return
        try:info=ad.plan(self.control,self.current.name)
        except (ad.AdoptError,ncontrol.ControlError,OSError,ValueError) as e:messagebox.showerror('Overnemen',str(e));return
        if info['errors']:messagebox.showerror('Overnemen','Niet mogelijk:\n• '+'\n• '.join(info['errors']));return
        steps='\n'.join(f'  {n}. {x["run"]}'+(f' ({x["label"]})' if x.get('label') else '')+f' — {x.get("status") or "?"}'+(f', {x["files"]} bestanden' if x.get('files') is not None else '') for n,x in enumerate(info['steps'],1))
        warn=('\n\nLET OP:\n• '+'\n• '.join(info['warnings'])) if info['warnings'] else ''
        force=bool(info['warnings'])
        if not messagebox.askyesno('Overnemen in origineel',f'Origineel: {info["origin"]}\n\nDeze runs worden in volgorde toegepast:\n{steps}\n\nWat er gebeurt:\n1. back-up naast het origineel ({Path(info["origin"]).name}-backup-…), zonder node_modules/dist\n2. proefrun op een kopie: past er iets niet, dan verandert er niets\n3. de wijzigingen gaan in je origineel, ook verwijderde bestanden; .git, .env en node_modules blijven onaangeroerd{warn}\n\nDoorgaan?'):return
        if force and not messagebox.askyesno('Overnemen','Er zijn waarschuwingen (zie vorige melding). Weet je zeker dat je toch wilt overnemen?'):return
        self.status.set('Overnemen… (back-up en proefrun)')
        def done(rec,err):
            if err:messagebox.showerror('Overnemen',str(err));self.status.set('Overnemen niet gelukt; het origineel is niet gewijzigd.');return
            self.app.note(f'Overgenomen in {rec["origin"]} (back-up {rec["backup"]})');self.status.set('Overgenomen in het origineel. Back-up: '+rec['backup'])
            messagebox.showinfo('Overgenomen',f'Klaar. Je project {rec["origin"]} bevat nu het resultaat van {len(rec["runs"])} run(s).\n\nBack-up: {rec["backup"]}\n\nVolgende stap in die map:  npm ci  en daarna  npm run build  (of je eigen build). Niet tevreden? Klik Terugzetten.')
        self.bg(lambda:ad.adopt(self.control,self.current.name,force=force,log=lambda m:self.ui_queue.put((lambda r,e,m=m:self.status.set(m),None,None))),done)
    def restore_run(self):
        import nightshift_adopt as ad
        if not self.current:return
        f=self.current/'ADOPTED.json'
        if not f.is_file():messagebox.showinfo('Terugzetten','Deze run is niet overgenomen; er is niets terug te zetten.');return
        rec=json_read(f)
        if not messagebox.askyesno('Terugzetten',f'De back-up van {rec.get("at")} terugzetten in {rec.get("origin")}?\n\nDe huidige map wordt niet verwijderd maar hernoemd naar …-na-overname-…; node_modules en dist gaan mee terug. Sluit eerst editors en dev-servers die in die map werken.'):return
        def done(res,err):
            if err:messagebox.showerror('Terugzetten',str(err));return
            self.status.set('Teruggezet. De overgenomen versie staat in '+res['aside']);messagebox.showinfo('Teruggezet',f'Het origineel is teruggezet uit de back-up.\nDe overgenomen versie staat nog in:\n{res["aside"]}')
        self.bg(lambda:ad.restore(self.control,self.current.name),done)
    # ---------- V1.0 tabs: checks, performance, platform, validation ----------
    def build_checks(self):
        f=self.tab('Checks');self.checks_head=tk.StringVar(value='Nog geen verificatie');ttk.Label(f,textvariable=self.checks_head,style='Card.TLabel',wraplength=900).pack(anchor='w')
        self.check_tree=self.tree(f,('Controle','Soort','Resultaat','Exit','Duur','Dekking'),(140,90,100,50,70,70),expand=False);self.check_tree.configure(height=6);self.check_tree.bind('<<TreeviewSelect>>',lambda _e:self.show_check())
        self.http_tree=self.tree(f,('Verzoek','HTTP','Verwacht','Resultaat','Antwoord / fout'),(220,60,70,80,600),expand=False);self.http_tree.configure(height=4)
        self.check_box=self.text(f,height=12);self.check_data={}
    def refresh_checks(self,label,qa):
        clear_tree(self.check_tree);clear_tree(self.http_tree);self.check_data=(qa or {}).get('checks') or {}
        if not qa:self.checks_head.set('Nog geen verificatie');self.set_text(self.check_box,'');return
        self.checks_head.set(f'{label} · verificatie {"OK" if qa.get("ok") else "FAIL"} · modus {qa.get("mode","static")}'+(f' · dekking {qa["coverage"]:g}%' if qa.get('coverage') is not None else '')+(' · selecteer een controle voor de uitvoer' if self.check_data else ' · (run van vóór V1.0: zie tab QA)'))
        for row in nd.check_rows(qa):self.check_tree.insert('','end',iid='c_'+row[0],values=row,tags=({'OK':'ok','FAIL':'err'}.get(row[2],'muted'),))
        for row in nd.http_rows(qa):self.http_tree.insert('','end',values=row,tags=({'OK':'ok','FAIL':'err'}.get(row[3],''),))
        if qa.get('server_log_tail'):self.set_text(self.check_box,[('SERVERLOG (laatste regels)\n','h'),(qa['server_log_tail'][-4000:],'muted')])
        else:self.set_text(self.check_box,'')
    def show_check(self):
        sel=self.check_tree.selection()
        if not sel:return
        c=self.check_data.get(sel[0][2:]) or {}
        chunks=[(f'{sel[0][2:]} ({c.get("kind")})\n','h'),(f'commando: {c.get("command","")}\n','muted'),(f'exit {c.get("rc")} · {c.get("seconds","?")} s'+(' · overgeslagen: build mislukt' if c.get('skipped') else '')+'\n',None)]
        if c.get('error_lines'):chunks+=[('\nFOUTREGELS\n','h')]+[(x+'\n','err') for x in c['error_lines']]
        chunks+=[('\nUITVOER (staart)\n','h'),(c.get('log_tail') or '(geen uitvoer)','muted')];self.set_text(self.check_box,chunks)
    def build_perf(self):
        f=self.tab('Prestaties');bar=ttk.Frame(f,style='Card.TFrame');bar.pack(fill='x')
        for text,fn in (('Vernieuwen',self.refresh_perf),('Aanbevolen Ollama-instellingen zetten',self.apply_ollama),('Benchmark geselecteerd model',self.run_benchmark)):self.app.btn(bar,text,fn)
        self.perf_box=self.text(f,height=12,font=('Segoe UI',9))
        ttk.Label(f,text='BENCHMARKS (zelfde korte meting per model: laden, prompt- en generatiesnelheid, eerste token, JSON-betrouwbaarheid)',style='CardMuted.TLabel').pack(anchor='w',pady=(6,0))
        self.bench_tree=self.tree(f,('Model','Context','Laden','Prompt tok/s','Gen tok/s','1e token','JSON ok','GPU %','Wanneer'),(200,70,60,90,80,70,70,60,150),expand=False);self.bench_tree.configure(height=5)
        ttk.Label(f,text='UIT EERDERE RUNS (per model)',style='CardMuted.TLabel').pack(anchor='w',pady=(6,0))
        self.stats_tree=self.tree(f,('Model','Runs','Cycli','Verificatie OK','Sessies klaar','Gen tok/s','Ongeldige JSON','Validatie'),(200,50,60,100,90,80,100,90),expand=False);self.stats_tree.configure(height=5)
        self.perf_loaded=False
    def refresh_perf(self):
        name=self.model.get();t=self.model_tags.get(name) or {}
        def work():
            gpu=perf.gpu_info();settings=perf.ollama_settings();info={}
            try:info=(perf.ollama('/api/show',{'model':name}) or {}).get('model_info') or {}
            except Exception:pass
            try:ps=perf.ollama('/api/ps').get('models',[])
            except Exception:ps=[]
            return gpu,settings,info,ps,perf.load_benchmarks(self.control.home),perf.run_stats(self.runs)
        def done(res,err):
            if err:self.set_text(self.perf_box,'Prestaties niet op te halen: '+str(err));return
            gpu,settings,info,ps,bench,stats=res;ctx=int(self.ctx.get() or CTX);kv=settings.get('OLLAMA_KV_CACHE_TYPE') or 'f16'
            est=perf.estimate(t.get('size'),info,ctx,kv,gpu.get('total'));chunks=[('GPU\n','h'),((f'{gpu["name"]} · {human_size(gpu["total"])} VRAM · nu {human_size(gpu["used"])} in gebruik' if gpu else 'nvidia-smi niet gevonden; VRAM onbekend')+'\n',None)]
            chunks+=[(f'\nSCHATTING voor {name} met context {nd.fmt_int(ctx)} (KV-cache {kv})\n','h')]
            if est['kv'] is None:chunks.append(('Architectuur onbekend; geen schatting mogelijk. Kijk na de start naar GPU % in de contextkaart.\n','muted'))
            else:
                chunks.append((f'gewichten {human_size(est["weights"])} + KV-cache {human_size(est["kv"])} ({human_size(est["kv_per_token"])}/token) + overhead {human_size(est["overhead"])} = {human_size(est["total"])}',None))
                chunks.append(((' → past in het VRAM\n','ok') if est['fits'] else (' → past NIET volledig; een deel gaat naar het systeem-RAM (veel trager)\n','err') if est['fits'] is False else ('\n',None)))
                if est['fits'] is False:
                    rec=perf.recommend_ctx(info,(t.get('size') or 0)+est['kv']+est['overhead'],gpu.get('total'),ctx,CTX_CHOICES,kv)
                    chunks.append((f'Advies: context {nd.fmt_int(rec)} of KV-cache q8_0/q4_0.\n' if rec else 'Advies: kleiner model of KV-cache-kwantisatie.\n','warn'))
            for x in ps:chunks.append((f'Geladen nu: {x.get("name")} · {human_size(x.get("size") or 0)}, waarvan {round(100*(x.get("size_vram") or 0)/max(1,x.get("size") or 1))}% op de GPU · context {nd.fmt_int(x.get("context_length"))}\n','muted'))
            chunks+=[('\nOLLAMA-SERVERINSTELLINGEN (gebruikersomgeving; Ollama herstarten na wijzigen)\n','h'),(', '.join(f'{k}={v}' for k,v in settings.items()) or 'geen expliciete instellingen (standaard: KV-cache f16, flash attention automatisch)',None),('\n',None)]
            chunks+=[('• '+x+'\n','warn') for x in perf.settings_advice(settings,gpu)];self.set_text(self.perf_box,chunks)
            clear_tree(self.bench_tree)
            for b in sorted(bench,key=lambda x:x.get('when',''),reverse=True):self.bench_tree.insert('','end',values=(b.get('model'),nd.fmt_int(b.get('num_ctx')),f'{b.get("load_seconds","—")} s',b.get('prompt_tps') or '—',b.get('gen_tps') or '—',f'{b.get("first_token_seconds","—")} s',f'{b.get("schema_ok",0)}/{b.get("schema_runs",0)}',b.get('gpu_pct','—'),(b.get('when') or '')[:16]))
            per={};clear_tree(self.stats_tree)
            for m,st in sorted(stats.items()):self.stats_tree.insert('','end',values=(m,st['runs'],st['cycles'],f'{st["verified_rate"]}%' if st['verified_rate'] is not None else '—',st['sessions_done'],st['gen_tps'] or '—',f'{st["invalid_rate"]}%' if st['invalid_rate'] is not None else '—',f'{per[m]["rate"]}%' if m in per and per[m]['rate'] is not None else '—'))
        self.set_text(self.perf_box,'Ophalen…');self.bg(work,done)
    def apply_ollama(self):
        if not messagebox.askyesno('Ollama-instellingen','Zet als gebruikersomgevingsvariabelen:\n'+'\n'.join(f'{k}={v}' for k,v in perf.RECOMMENDED.items())+'\n\nflash attention + KV-cache q8_0 halveren het cachegeheugen (meer context in hetzelfde VRAM, vrijwel gelijke kwaliteit). Daarna Ollama afsluiten via het systeemvak en opnieuw starten. Doorgaan?'):return
        try:done=perf.apply_recommended();messagebox.showinfo('Ollama-instellingen','Gezet: '+', '.join(done)+'\nHerstart Ollama nu via het systeemvak (Quit Ollama en opnieuw openen).')
        except OSError as e:messagebox.showerror('Ollama-instellingen',str(e))
        self.refresh_perf()
    def run_benchmark(self):
        name=self.model.get()
        if not name or (self.control.active() and not messagebox.askyesno('Benchmark','Er draait een Night Shift; een benchmark verstoort die en meet onbetrouwbaar. Toch doorgaan?')):return
        self.set_text(self.perf_box,f'Benchmark {name} loopt (duurt 1–3 minuten)…')
        self.bg(lambda:perf.save_benchmark(self.control.home,perf.benchmark(name,8192)),lambda res,err:(self.set_text(self.perf_box,'Benchmark mislukt: '+str(err)) if err else self.refresh_perf()))
    def build_platform(self):
        f=self.tab('Platform')
        ttk.Label(f,text='WACHTRIJ — varianten en validatietaken die na elkaar starten (één run tegelijk)',style='CardMuted.TLabel').pack(anchor='w')
        self.queue_tree=self.tree(f,('#','Variant / taak','Toegevoegd'),(40,520,160),expand=False);self.queue_tree.configure(height=6)
        qb=ttk.Frame(f,style='Card.TFrame');qb.pack(fill='x',pady=(2,8))
        for text,fn in (('Verwijderen uit wachtrij',self.queue_delete),('Volgende nu starten',self.queue_next)):self.app.btn(qb,text,fn)
        ttk.Label(f,text='LOKALE API (127.0.0.1, met token) — voor scripts, nsctl en andere tools',style='CardMuted.TLabel').pack(anchor='w')
        ar=ttk.Frame(f,style='Card.TFrame');ar.pack(fill='x');ttk.Checkbutton(ar,text='API aan',variable=self.api_enabled,command=self.toggle_api).pack(side='left');ttk.Label(ar,text='poort',style='Card.TLabel').pack(side='left',padx=(8,2));ttk.Spinbox(ar,from_=1024,to=65535,textvariable=self.api_port,width=6).pack(side='left');self.app.btn(ar,'Token kopiëren',self.copy_token);ttk.Label(ar,textvariable=self.api_status,style='CardMuted.TLabel').pack(side='left',padx=8)
        ttk.Label(f,text='HERSTEL NA CRASH / REBOOT / STROOMUITVAL',style='CardMuted.TLabel').pack(anchor='w',pady=(10,0))
        ttk.Checkbutton(f,text='Onderbroken run automatisch hervatten zodra de launcher start (wacht op Docker en Ollama)',variable=self.auto_resume,command=self.save_prefs).pack(anchor='w')
        sr=ttk.Frame(f,style='Card.TFrame');sr.pack(fill='x');self.app.btn(sr,'Launcher starten bij aanmelden (Windows)',lambda:self.set_autostart(True));self.app.btn(sr,'Niet meer automatisch starten',lambda:self.set_autostart(False))
        ttk.Label(f,text='PLUGINS (eigen Python-code op de host; alleen gebruiken als je de code vertrouwt)',style='CardMuted.TLabel').pack(anchor='w',pady=(10,0))
        pr_=ttk.Frame(f,style='Card.TFrame');pr_.pack(fill='x');self.plugin_info=tk.StringVar(value='');ttk.Label(pr_,textvariable=self.plugin_info,style='Card.TLabel').pack(side='left');self.app.btn(pr_,'Pluginmap openen',self.open_plugins)
    def refresh_platform(self):
        if not hasattr(self,'queue_tree'):return
        items=self.control.queue();clear_tree(self.queue_tree)
        for n,x in enumerate(items,1):self.queue_tree.insert('','end',iid='q_'+x['id'],values=(n,x.get('label'),(x.get('added') or '').replace('T',' ')))
        import nightshift_sdk as sdkm
        files=[p.name for p in sdkm.plugin_files(self.control.plugins)];self.plugin_info.set(f'{len(files)} plugin(s): '+', '.join(files) if files else f'geen plugins in {self.control.plugins}')
    def queue_delete(self):
        sel=self.queue_tree.selection()
        if sel:self.control.dequeue(sel[0][2:]);self.refresh_platform()
    def queue_next(self):
        if self.control.active():messagebox.showinfo('Wachtrij','Er draait al een run; de volgende start daarna automatisch.');return
        started=self.control.pump();self.refresh_platform()
        if started:self.current=self.runs/started;self.selected_run.set(started);self.refresh_runs()
    def toggle_api(self):
        if self.api_enabled.get() and not self.api:
            try:
                import nightshift_api
                self.api=nightshift_api.ApiServer(self.control,int(self.api_port.get() or 8765)).start();self.api_status.set(f'API actief op http://127.0.0.1:{self.api.port}/v1/health')
            except Exception as e:self.api=None;self.api_enabled.set(False);self.api_status.set('API kon niet starten: '+str(e)[:150])
        elif not self.api_enabled.get() and self.api:
            self.api.stop();self.api=None;self.api_status.set('API uit')
        self.save_prefs()
    def copy_token(self):
        t=self.control.api_token();self.root.clipboard_clear();self.root.clipboard_append(t);self.api_status.set(f'Token gekopieerd (staat ook in {self.control.token_file})')
    def open_plugins(self):
        self.control.plugins.mkdir(parents=True,exist_ok=True)
        if os.name=='nt':os.startfile(str(self.control.plugins))
    def set_autostart(self,on):
        if os.name!='nt':messagebox.showinfo('Autostart','Alleen op Windows.');return
        link=Path(os.environ.get('APPDATA',''))/'Microsoft'/'Windows'/'Start Menu'/'Programs'/'Startup'/'AI Command Center (Night Shift).lnk'
        if not on:
            link.unlink(missing_ok=True);messagebox.showinfo('Autostart','De launcher start niet meer automatisch.');return
        exe=Path(sys.executable);pyw=exe.with_name('pythonw.exe') if exe.with_name('pythonw.exe').is_file() else exe;script=Path(__file__).with_name('control_center.pyw')
        ps=f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{link}');$s.TargetPath='{pyw}';$s.Arguments='\"{script}\" --autoresume';$s.WorkingDirectory='{script.parent}';$s.Save()"
        r=subprocess.run(['powershell','-NoProfile','-Command',ps],capture_output=True,text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        messagebox.showinfo('Autostart','De launcher start voortaan bij aanmelden en hervat een onderbroken run automatisch. Zet Docker Desktop en Ollama ook op automatisch starten.' if r.returncode==0 else 'Snelkoppeling maken mislukt: '+(r.stderr or r.stdout)[-300:])
def re_safe(name):
    import re as _re
    return _re.sub(r'[^A-Za-z0-9 _.-]+','',str(name)).strip() or 'project'
