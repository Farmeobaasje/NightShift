import os, sys, json, shutil, subprocess as sp, threading, queue, time, urllib.request, urllib.parse, webbrowser, ctypes, socket, tkinter as tk
from nightshift_ui import NightShiftPanel
from nightshift_mcp_ui import ConnectionsPage
from pathlib import Path
from tkinter import ttk, filedialog, messagebox
from datetime import datetime
BASE=Path(__file__).resolve().parent; sys.path.insert(0,str(BASE)) if str(BASE) not in sys.path else None
import nightshift_paths; ROOT=nightshift_paths.root()
CFG=BASE/'settings.json'; LOG=BASE/'control-center.log'
BG='#0b111c'; PANEL='#141e2e'; FG='#e6edf7'; MUTED='#8da2bd'; ACC='#8ea5ff'; GREEN='#67d9ad'; WARN='#f4bf75'
NAMES=['AionUi','Codex','OpenCode','Claude Code','Goose','OpenHands','Ollama','Docker']
DEFAULTS={'AionUi':r'C:\Program Files\AionUi\AionUi.exe','Codex':str(ROOT/'Agents/Codex/codex.cmd'),'OpenCode':str(ROOT/'Agents/OpenCode/opencode.cmd'),'Goose':str(ROOT/'Agents/Goose/goose.cmd'),'OpenHands':str(ROOT/'Agents/OpenHands/agent-canvas.cmd'),'Docker':r'C:\Program Files\Docker\Docker\Docker Desktop.exe'}
REPOS={'AionUi':'iOfficeAI/AionUi','Codex':'openai/codex','OpenCode':'anomalyco/opencode','Goose':'aaif-goose/goose','OpenHands':'OpenHands/OpenHands','Ollama':'ollama/ollama'}
PACKAGES={'Codex':'@openai/codex','OpenCode':'@opencode/cli','Goose':'@aaif/goose-acp','OpenHands':'@openhands/agent-canvas'}
WIN=os.name=='nt'; NO_WINDOW=getattr(sp,'CREATE_NO_WINDOW',0); NEW_CONSOLE=getattr(sp,'CREATE_NEW_CONSOLE',0)
def read_config():
 try:
  x=json.loads(CFG.read_text(encoding='utf-8')); return x if isinstance(x,dict) else {}
 except (OSError,ValueError): return {}
def atomic_save(data):
 p=CFG.with_suffix('.tmp'); p.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8'); p.replace(CFG)
def environment():
 e=os.environ.copy(); e['PATH']=os.pathsep.join(str(ROOT/'Agents'/p) for p in ('Codex','OpenCode','Goose','OpenHands'))+os.pathsep+e.get('PATH',''); e['UV_CACHE_DIR']=str(ROOT/'Storage/Cache/uv'); e['UV_PYTHON_INSTALL_DIR']=str(ROOT/'Runtime/Python'); return e
def command(path,args=()):
 # Only trusted local launchers and fixed arguments; never interpolate user paths into shell text.
 if WIN and str(path).lower().endswith('.cmd'):
  vals=[str(path),*map(str,args)]
  if any(any(c in v for c in '%!\r\n"&|<>^') for v in vals): raise ValueError('Onveilige tekens in CMD-pad of argument.')
  shell=os.environ.get('COMSPEC',r'C:\Windows\System32\cmd.exe')
  return '"'+shell+'" /d /v:off /s /c "'+' '.join('"'+v+'"' for v in vals)+'"' 
 return [str(path),*map(str,args)]
def run(path,args=(),timeout=12):
 r=sp.run(command(path,args),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout,creationflags=NO_WINDOW,env=environment());
 if r.returncode: raise RuntimeError((r.stderr or r.stdout or f'Exit {r.returncode}').strip()[:1500])
 return r.stdout.strip()
def request(url, data=None, timeout=4):
 req=urllib.request.Request(url,data=json.dumps(data).encode() if data is not None else None,headers={'User-Agent':'AI-Control-Center/0.2','Content-Type':'application/json','Accept':'application/json'})
 with urllib.request.urlopen(req,timeout=timeout) as r: return json.load(r)
def reachable(url):
 try:
  with urllib.request.urlopen(url,timeout=2) as r: return r.status==200
 except Exception:return False
def tcp_ready(port):
 try:
  with socket.create_connection(('127.0.0.1',port),timeout=2):return True
 except OSError:return False
def json_lines(s): return [json.loads(l) for l in s.splitlines() if l.strip()]
class App:
 def __init__(self,root):
  self.root=root; self.cfg=read_config(); self.children={}; self.events=queue.Queue(); self.pending=set(); self.closed=False; self.status={}; self.model_rows={}; self.container_rows={}; self.cpu_prev=None; self.batch=False; self.batch_steps={}; self.batch_deadline=0; self.batch_started=set(); self.batch_opened=False; self.start_buttons={}; self.service_fail={}; self.service_since={}
  root.title('AI Command Center  /  V1.1-RC1'); root.geometry('1560x1000'); root.minsize(1150,820); root.configure(bg=BG); root.protocol('WM_DELETE_WINDOW',self.close)
  s=ttk.Style(); s.theme_use('clam'); s.configure('.',font=('Segoe UI',10),background=BG,foreground=FG); s.configure('TFrame',background=BG); s.configure('Card.TFrame',background=PANEL); s.configure('TLabel',background=BG,foreground=FG); s.configure('Card.TLabel',background=PANEL,foreground=FG); s.configure('Muted.TLabel',foreground=MUTED); s.configure('CardMuted.TLabel',background=PANEL,foreground=MUTED); s.configure('Title.TLabel',font=('Segoe UI',24,'bold')); s.configure('Metric.TLabel',background=PANEL,foreground=ACC,font=('Segoe UI',19,'bold')); s.configure('TButton',background='#22324a',foreground=FG,borderwidth=0,padding=(11,7)); s.map('TButton',background=[('active','#344967'),('disabled','#172233')],foreground=[('disabled',MUTED)]); s.configure('Primary.TButton',background='#4055a1'); s.map('Primary.TButton',background=[('active','#536bc2')]); s.configure('TEntry',fieldbackground=PANEL,foreground=FG,insertcolor=FG,padding=7); s.configure('TSpinbox',fieldbackground=PANEL,foreground=FG,insertcolor=FG,selectbackground='#4055a1',selectforeground=FG,arrowcolor=FG,background='#22324a',padding=3); s.configure('TCombobox',fieldbackground=PANEL,foreground=FG,padding=5); s.map('TCombobox',fieldbackground=[('readonly',PANEL)],foreground=[('readonly',FG)]); s.configure('TNotebook',background=BG,borderwidth=0); s.configure('TNotebook.Tab',background=PANEL,foreground=MUTED,padding=(16,10)); s.map('TNotebook.Tab',background=[('selected','#28395b')],foreground=[('selected',FG)]); s.configure('Treeview',background=PANEL,fieldbackground=PANEL,foreground=FG,rowheight=29,borderwidth=0); s.configure('Treeview.Heading',background='#22324a',foreground=FG,padding=6); s.map('Treeview',background=[('selected','#4055a1')]); s.configure('Horizontal.TProgressbar',background=ACC,troughcolor='#25354b',borderwidth=0)
  outer=ttk.Frame(root,padding=20); outer.pack(fill='both',expand=True)
  header=ttk.Frame(outer); header.pack(fill='x'); ttk.Label(header,text='AI COMMAND CENTER',style='Title.TLabel').pack(side='left'); ttk.Label(header,text='V1.1 RC1  /  ADAPTIVE INTELLIGENCE',style='Muted.TLabel').pack(side='right',anchor='s')
  ttk.Label(outer,text='E: drive  •  Websites, webapps en software  •  Geen automatische updates of publicatie',style='Muted.TLabel').pack(anchor='w',pady=(0,12))
  self.workspace=tk.StringVar(value=self.cfg.get('workspace',str(ROOT/'Workspaces/Sandbox'))); self.profile=tk.StringVar(); self.profiles=self.cfg.get('profiles',{}); self.paths=self.cfg.get('paths',{}); self.selected_model=tk.StringVar(value=self.cfg.get('model',''))
  row=ttk.Frame(outer); row.pack(fill='x',pady=(0,10)); ttk.Label(row,text='WORKSPACE').pack(side='left',padx=(0,10)); ttk.Entry(row,textvariable=self.workspace).pack(side='left',fill='x',expand=True); self.btn(row,'Project aanmaken',self.create_project,True); self.btn(row,'Bladeren',self.choose_workspace); self.btn(row,'Open map',lambda:self.open_path(self.workspace.get())); self.btn(row,'Terminal',self.open_terminal); self.btn(row,'Vernieuwen',self.refresh)
  row.pack_forget()
  body=ttk.Frame(outer)
  body.pack(fill='both',expand=True)
  sidebar=tk.Frame(body,bg='#191d32',padx=12,pady=16)
  sidebar.pack(side='left',fill='y')
  s.layout('Studio.TNotebook.Tab', [])
  self.tabs=ttk.Notebook(body,style='Studio.TNotebook')
  self.tabs.pack(side='left',fill='both',expand=True)
  self.pages={}
  nav={}
  for name in ['Dashboard','Night Shift','Chat','Projecten','Koppelingen','Intelligence','Instellingen','Diensten','Ollama','Docker','Updates','Logboek']:
   page=ttk.Frame(self.tabs,padding=12)
   self.tabs.add(page,text=name)
   self.pages[name]=page
   if name in ('Dashboard','Diensten'):
    tk.Label(sidebar,text='WERKRUIMTE' if name=='Dashboard' else 'BEHEER',bg='#191d32',fg='#b49bff',font=('Segoe UI',9,'bold')).pack(anchor='w',pady=(12,8))
   btn=tk.Button(sidebar,text=name,width=16,anchor='w',padx=12,pady=9,relief='flat',bd=0,bg='#191d32',fg='#eff0ff',activebackground='#403460',activeforeground='white',command=lambda tab=page:self.tabs.select(tab))
   btn.pack(fill='x')
   nav[name]=btn
  def highlight(event):
   for name,btn in nav.items():
    btn.configure(bg='#493766' if str(self.pages[name])==self.tabs.select() else '#191d32')
  self.tabs.bind('<<NotebookTabChanged>>',highlight)
  row.pack(in_=self.pages['Instellingen'],fill='x',pady=8)
  from studio import Studio
  self.studio=Studio(self,self.pages['Dashboard'])
  self.build_dashboard(); self.build_models(); self.build_docker(); self.build_projects(); self.build_updates(); self.build_settings(); self.build_log(); self.nightshift=NightShiftPanel(self,self.pages['Night Shift'])
  self.connections=ConnectionsPage(self.nightshift,self.pages['Koppelingen'])
  from nightshift_chat import ChatPage
  self.chat=ChatPage(self.pages['Chat'],lambda:getattr(getattr(self,'nightshift',None),'current',None))
  from nightshift_intelligence_ui import IntelligenceCenter
  self.intelligence_center=IntelligenceCenter(self.pages['Intelligence'])
  self.footer=tk.StringVar(value='Gereed • geen agents gestart'); ttk.Label(outer,textvariable=self.footer,style='Muted.TLabel').pack(anchor='w',pady=(8,0)); self.root.after(150,self.drain); self.root.after(400,self.refresh); self.root.after(700,self.monitor_tick); self.root.after(8000,self.status_tick)
 def btn(self,p,text,fn,primary=False):
  b=ttk.Button(p,text=text,command=fn,style='Primary.TButton' if primary else 'TButton'); b.pack(side='left',padx=3); return b
 def section(self,p,title,sub):
  ttk.Label(p,text=title,font=('Segoe UI',16,'bold')).pack(anchor='w'); ttk.Label(p,text=sub,style='Muted.TLabel').pack(anchor='w',pady=(2,12))
 def tree(self,p,cols,widths):
  f=ttk.Frame(p); f.pack(fill='both',expand=True,pady=8); t=ttk.Treeview(f,columns=cols,show='headings',selectmode='browse'); y=ttk.Scrollbar(f,orient='vertical',command=t.yview); t.configure(yscrollcommand=y.set); y.pack(side='right',fill='y'); t.pack(fill='both',expand=True)
  for c,w in zip(cols,widths): t.heading(c,text=c); t.column(c,width=w,minwidth=60)
  return t
 def build_dashboard(self):
  p=self.pages['Diensten']; launch=ttk.Frame(p,style='Card.TFrame',padding=10); launch.pack(fill='x',pady=(0,8)); self.one_button=self.btn(launch,'CHECK & START',self.check_start,True); self.batch_text=tk.StringVar(value='Controleer alle agents en start Docker, Ollama en AionUi.'); ttk.Label(launch,textvariable=self.batch_text,style='Card.TLabel',wraplength=730).pack(side='left',padx=8); self.include_oh=tk.BooleanVar(value=False); ttk.Checkbutton(launch,text='Ook OpenHands',variable=self.include_oh).pack(side='right'); self.batch_bar=ttk.Progressbar(p,maximum=100); self.batch_bar.pack(fill='x',pady=(0,8)); metrics=ttk.Frame(p); metrics.pack(fill='x',pady=(0,12)); self.metrics={}; self.bars={}
  for i,(k,title) in enumerate([('cpu','CPU'),('ram','SYSTEM RAM'),('gpu','GPU / VRAM'),('disk','E: OPSLAG')]):
   metrics.columnconfigure(i,weight=1); f=ttk.Frame(metrics,style='Card.TFrame',padding=12); f.grid(row=0,column=i,sticky='nsew',padx=4); ttk.Label(f,text=title,style='CardMuted.TLabel').pack(anchor='w'); v=tk.StringVar(value='—'); self.metrics[k]=v; ttk.Label(f,textvariable=v,style='Metric.TLabel').pack(anchor='w',pady=4); bar=ttk.Progressbar(f,maximum=100); bar.pack(fill='x'); self.bars[k]=bar
  grid=ttk.Frame(p); grid.pack(fill='both',expand=True); self.labels={}; self.details={}; self.stop_buttons={}
  for i,n in enumerate(NAMES):
   r,c=divmod(i,2); grid.columnconfigure(c,weight=1); grid.rowconfigure(r,weight=1); f=ttk.Frame(grid,style='Card.TFrame',padding=10); f.grid(row=r,column=c,sticky='nsew',padx=4,pady=4); h=ttk.Frame(f,style='Card.TFrame'); h.pack(fill='x'); ttk.Label(h,text=n,style='Card.TLabel',font=('Segoe UI',13,'bold')).pack(side='left'); l=ttk.Label(h,text='Controleren…',style='CardMuted.TLabel'); l.pack(side='right'); self.labels[n]=l; d=ttk.Label(f,text='ACP-client vereist' if n=='Goose' else '—',style='CardMuted.TLabel'); d.pack(anchor='w',pady=(1,5)); self.details[n]=d; b=ttk.Frame(f,style='Card.TFrame'); b.pack(fill='x'); self.start_buttons[n]=self.btn(b,'ACP Help' if n=='Goose' else 'Start',lambda n=n:self.start(n),True); self.stop_buttons[n]=self.btn(b,'Stop',lambda n=n:self.stop(n)); self.stop_buttons[n].state(['disabled']);
   if n=='OpenHands': self.btn(b,'Open web',lambda:webbrowser.open('http://127.0.0.1:8088'))
   if n=='Goose': self.btn(b,'GitHub',lambda:webbrowser.open('https://github.com/aaif-goose/goose'))
 def build_models(self):
  p=self.pages['Ollama']; self.section(p,'Lokale modellen','Beheer de lokale Ollama-server. Downloads kunnen groot zijn; verwijderen is definitief.'); b=ttk.Frame(p); b.pack(fill='x'); self.btn(b,'Vernieuwen',self.load_models); self.btn(b,'Selecteer voor profiel',self.select_model); self.btn(b,'Uit geheugen halen',lambda:self.model_action('unload')); self.btn(b,'Verwijderen',lambda:self.model_action('delete')); self.models=self.tree(p,['Model','Grootte','Status'],[440,130,160]); row=ttk.Frame(p); row.pack(fill='x'); self.pull_name=tk.StringVar(); ttk.Entry(row,textvariable=self.pull_name).pack(side='left',fill='x',expand=True); self.btn(row,'Model downloaden',lambda:self.model_action('pull')); ttk.Label(p,text='Profielmodel is een voorkeur, geen automatische providerconfiguratie.',style='Muted.TLabel').pack(anchor='w',pady=8); ttk.Label(p,textvariable=self.selected_model,style='Muted.TLabel').pack(anchor='w')
 def build_docker(self):
  p=self.pages['Docker']; self.section(p,'Docker containers','Bestaande Job Scout-containers worden niet automatisch gewijzigd. Kies bewust een container.'); b=ttk.Frame(p); b.pack(fill='x'); self.btn(b,'Vernieuwen',self.load_containers); self.btn(b,'Start',lambda:self.container_action('start')); self.btn(b,'Stop',lambda:self.container_action('stop')); self.btn(b,'Logs',lambda:self.container_action('logs')); self.containers=self.tree(p,['Naam','Image','Status','ID'],[250,320,160,100]); ttk.Label(p,text='Geen prune, remove of volume-acties beschikbaar.',style='Muted.TLabel').pack(anchor='w')
 def build_projects(self):
  p=self.pages['Projecten']; self.section(p,'Projectprofielen','Bewaar werkmappen en een lokale modelvoorkeur. Een profiel start geen agent.'); b=ttk.Frame(p); b.pack(fill='x'); ttk.Entry(b,textvariable=self.profile,width=25).pack(side='left'); self.btn(b,'Opslaan / bijwerken',self.save_profile); self.btn(b,'Laden',self.load_profile); self.btn(b,'Verwijderen',self.delete_profile); self.projects=self.tree(p,['Profiel','Werkmap','Model'],[180,450,180]); self.projects.bind('<Double-1>',lambda e:self.load_profile()); self.render_profiles()
 def build_updates(self):
  p=self.pages['Updates']; self.section(p,'Versiecontrole','Controleert officiële NPM-registermetadata en GitHub-releases. Installeert nooit automatisch.'); b=ttk.Frame(p); b.pack(fill='x'); self.btn(b,'Controleer versies',self.check_updates,True); self.btn(b,'Open releasepagina',self.open_release); self.updates=self.tree(p,['Agent','Geïnstalleerd','Beschikbaar','Bron'],[180,180,180,320]);
 def build_settings(self):
  tabs=ttk.Notebook(self.pages['Instellingen']);tabs.pack(fill='both',expand=True)
  p=ttk.Frame(tabs);tabs.add(p,text='Algemeen')
  feedback=ttk.Frame(tabs);tabs.add(feedback,text='Feedback')
  from nightshift_feedback import FeedbackTab
  self.feedback_tab=FeedbackTab(feedback,lambda:getattr(getattr(self,'nightshift',None),'current',None))
  self.section(p,'Paden en integraties','Afwijkende executable-paden worden lokaal opgeslagen. Geef alleen vertrouwde executables op.'); self.pathvars={}
  for n in NAMES:
   r=ttk.Frame(p); r.pack(fill='x',pady=3); ttk.Label(r,text=n,width=14).pack(side='left'); v=tk.StringVar(value=self.paths.get(n,DEFAULTS.get(n,'') if Path(DEFAULTS.get(n,'')).is_file() else '')); self.pathvars[n]=v; ttk.Entry(r,textvariable=v).pack(side='left',fill='x',expand=True); self.btn(r,'Bladeren',lambda n=n:self.choose_exe(n))
  b=ttk.Frame(p); b.pack(fill='x',pady=10); self.btn(b,'Opslaan',self.save_settings,True); self.btn(b,'Codex-verbinding…',lambda:self.nightshift.configure_codex()); self.btn(b,'Open installatie',lambda:self.open_path(ROOT)); self.btn(b,'MCP-map',lambda:self.open_path(ROOT/'MCP')); self.btn(b,'MCP bestanden',self.inspect_mcp); ttk.Label(p,text='OpenCodex blijft uitgeschakeld. MCP-configuratie en provider-authenticatie blijven bij de agents.',style='Muted.TLabel').pack(anchor='w')
  self.btn(b,'Koppelingen',lambda:self.tabs.select(self.pages['Koppelingen']))
 def inspect_mcp(self):
  def work():
   folder=ROOT/'MCP';return '\n'.join(str(p.relative_to(folder)) for p in list(folder.rglob('*'))[:300] if p.is_file()) or 'Geen MCP-bestanden gevonden.'
  self.job('MCP inventaris',work,lambda x:(self.note(x,persist=False),self.tabs.select(self.pages['Logboek'])))
 def build_log(self):
  p=self.pages['Logboek']; self.section(p,'Activiteitenlog','Launcheracties en opgevraagde Docker-logs. Agentterminals blijven afzonderlijk.'); b=ttk.Frame(p); b.pack(fill='x'); self.btn(b,'Logbestand openen',lambda:self.open_path(LOG)); self.btn(b,'Scherm wissen',self.clear_log); self.log=tk.Text(p,bg='#080e18',fg=FG,insertbackground=FG,font=('Consolas',10),wrap='word',state='disabled',relief='flat'); self.log.pack(fill='both',expand=True,pady=8); self.note('Control Center v0.6 gestart. Geen automatische agentstart.')
 def clear_log(self): self.log.configure(state='normal'); self.log.delete('1.0','end'); self.log.configure(state='disabled')
 def note(self,msg,persist=True):
  line=f'[{datetime.now():%H:%M:%S}] {msg}'; self.footer.set(line.splitlines()[0][:140]) if hasattr(self,'footer') else None
  self.log.configure(state='normal'); self.log.insert('end',line+'\n'); self.log.see('end'); self.log.configure(state='disabled')
  if persist:
   try:
    with LOG.open('a',encoding='utf-8') as f:f.write(line+'\n')
   except OSError:pass
 def job(self,key,fn,done):
  if key in self.pending:return
  self.pending.add(key)
  def work():
   try:self.events.put((key,done,fn(),None))
   except Exception as e:self.events.put((key,done,None,str(e)))
  threading.Thread(target=work,daemon=True).start()
 def drain(self):
  if self.closed:return
  while True:
   try:k,cb,value,err=self.events.get_nowait()
   except queue.Empty:break
   self.pending.discard(k)
   if err:
    if k not in ('monitor','status'):self.note(f'{k}: {err}')
   else:
    try:cb(value)
    except Exception as e:self.note(f'{k}: {e}')
  self.root.after(150,self.drain)
 def resolve(self,n):
  explicit=self.paths.get(n) or DEFAULTS.get(n)
  if explicit and Path(explicit).is_file():return explicit
  if self.paths.get(n):return None
  if n=='Goose':
   for name in ('goose-acp.exe','goose.exe','goose-acp.cmd','goose.cmd'):
    p=ROOT/'Agents/Goose'/name
    if p.is_file():return str(p)
  return shutil.which({'Claude Code':'claude.exe','Ollama':'ollama.exe','Docker':'docker.exe','OpenHands':'agent-canvas.cmd','Goose':'goose.cmd','Codex':'codex.cmd','OpenCode':'opencode.cmd'}.get(n,n)) if n not in ('AionUi','Docker') else None
 def save(self):
  self.cfg.update(workspace=self.workspace.get(),profiles=self.profiles,paths=self.paths,model=self.selected_model.get()); atomic_save(self.cfg)
 def choose_workspace(self):
  p=filedialog.askdirectory(initialdir=self.workspace.get());
  if p:self.workspace.set(p); self.save()
 def create_project(self):
  if hasattr(self,'nightshift'):
   self.nightshift.new_project()
 def choose_exe(self,n):
  p=filedialog.askopenfilename(filetypes=[('Windows programma','*.exe *.cmd'),('Alle bestanden','*.*')]);
  if p:self.pathvars[n].set(p)
 def save_settings(self):
  paths={n:v.get().strip() for n,v in self.pathvars.items() if v.get().strip()}; bad=[n for n,p in paths.items() if not Path(p).is_file()]
  if bad:messagebox.showerror('Pad ongeldig',', '.join(bad));return
  self.paths=paths; self.save(); self.refresh(); self.note('Instellingen opgeslagen.')
 def open_path(self,p):
  if not Path(p).exists():messagebox.showerror('Niet gevonden',str(p));return
  if WIN:os.startfile(str(p))
 def open_terminal(self):
  wd=Path(self.workspace.get())
  if not wd.is_dir():messagebox.showerror('Werkmap','Selecteer een bestaande werkmap.');return
  try:sp.Popen(['powershell.exe','-NoProfile'],cwd=str(wd),env=environment(),creationflags=NEW_CONSOLE)
  except Exception as e:self.note(str(e))
 def start(self,n):
  p=self.resolve(n); wd=Path(self.workspace.get())
  if not p or not Path(p).is_file():messagebox.showerror('Niet gevonden',n+' — stel het pad in bij Instellingen.');return
  if not wd.is_dir():messagebox.showerror('Werkmap','Selecteer een bestaande werkmap.');return
  if n=='Goose':
   self.job('Goose ACP help',lambda:run(p,['--help'],10),lambda text:(self.note(text,persist=False),self.tabs.select(self.pages['Logboek'])));return
  if n in self.children and self.children[n].poll() is None:return
  if n=='AionUi' and self.status.get(n)=='Online':self.note('AionUi is al actief.');return
  if n in ('Ollama','OpenHands','Docker') and self.status.get(n)=='Online':self.note(n+' is al online.');return
  if n=='OpenHands' and not messagebox.askokcancel('OpenHands','Agent Canvas kan lokale bestanden benaderen. Docker-isolatie is niet bewezen. Start alleen met een veilige werkmap. Doorgaan?'):return
  args={'Goose':['--help'],'Ollama':['serve'],'OpenHands':['--host','127.0.0.1','--port','8088']}.get(n,[])
  try:
   self.children[n]=sp.Popen(command(p,args),cwd=str(Path(p).parent if n in ('AionUi','Docker') else wd),env=environment(),creationflags=0 if n in ('AionUi','Docker') else NEW_CONSOLE); self.service_since[n]=time.monotonic(); self.service_fail.pop(n,None); self.save(); self.note(f'{n} start aangevraagd (PID {self.children[n].pid}).'); self.refresh()
  except Exception as e:messagebox.showerror('Startfout',str(e))
 def stop(self,n):
  p=self.children.get(n)
  if n=='Docker' or not p or p.poll() is not None:return
  if not messagebox.askyesno('Proces stoppen',f'{n} en onderliggende processen geforceerd stoppen? Niet-opgeslagen werk kan verloren gaan.'):return
  def kill():
   if p.poll() is not None:return 'Al gestopt'
   if WIN:return run('taskkill.exe',['/PID',str(p.pid),'/T','/F'])
   p.terminate();return 'Stop aangevraagd'
  self.job('stop '+n,kill,lambda x:(self.note(n+': '+x),self.refresh()))
 def paint_status(self):
  for n in NAMES:
   p=self.resolve(n); child=self.children.get(n); active=child is not None and child.poll() is None
   service=n in ('Ollama','Docker','OpenHands','AionUi'); online=self.status.get(n)=='Online'
   starting=service and n in self.service_since and time.monotonic()-self.service_since[n]<180 and (active or n in ('Docker','AionUi'))
   if service and not online and n in self.service_since and (time.monotonic()-self.service_since[n]>=180 or (n in ('Ollama','OpenHands') and child is not None and child.poll() is not None)) and not self.batch:
    self.service_fail[n]='Service niet bereikbaar; controleer terminal';self.service_since.pop(n,None)
   if online: text,color='ACTIEF / BEREIKBAAR',GREEN
   elif n in self.service_fail: text,color='FOUT / NIET BEREIKBAAR', '#f28b91'
   elif starting: text,color='BEZIG MET STARTEN…',WARN
   elif active: text,color='SESSIE GEOPEND',GREEN
   elif child is not None and child.poll() not in (None,0):text,color=f'GESTOPT (exit {child.poll()})','#f28b91'
   elif not p:text,color='NIET GEVONDEN','#f28b91'
   elif n=='Goose':text,color='ACP BESCHIKBAAR',ACC
   elif service:text,color='NIET ACTIEF',MUTED
   else:text,color='GEÏNSTALLEERD / GEREED',ACC
   self.labels[n].configure(text=text,foreground=color)
   self.details[n].configure(text=(self.service_fail.get(n) or ('ACP • gebruik via client' if n=='Goose' else Path(p).name if p else 'Pad instellen'))[:75])
   self.stop_buttons[n].state(['!disabled'] if active and n!='Docker' else ['disabled'])
   self.start_buttons[n].state(['disabled'] if (online or active or starting or self.batch) and n!='Goose' else ['!disabled'])
 def refresh(self):
  self.paint_status()
  def probe():
   result={'Ollama':'Online' if reachable('http://127.0.0.1:11434/api/version') else 'Offline','OpenHands':'Online' if reachable('http://127.0.0.1:8088') and reachable('http://127.0.0.1:8088/server_info') and tcp_ready(18000) and tcp_ready(18001) else 'Offline'}
   try:result['Docker']='Online' if run('docker',['info','--format','{{.ServerVersion}}'],6) else 'Offline'
   except Exception:result['Docker']='Offline'
   try:result['AionUi']='Online' if WIN and 'aionui.exe' in run('tasklist.exe',['/FI','IMAGENAME eq AionUi.exe','/FO','CSV','/NH'],5).lower() else 'Offline'
   except Exception:result['AionUi']='Offline'
   return result
  def apply(x):
   self.status=x
   for n,v in x.items():
    if v=='Online':self.service_fail.pop(n,None);self.service_since.pop(n,None)
   self.paint_status()
   if self.batch:self.batch_advance()
   elif self.batch_steps:
    wanted=list(self.batch_steps);offline=[n for n in wanted if x.get(n)!='Online'];self.batch_text.set(('Gereed' if not offline else 'Aandacht nodig')+' • '+str(len(wanted)-len(offline))+'/'+str(len(wanted))+' services bereikbaar'+(' • '+', '.join(offline) if offline else ''))
  self.job('status',probe,apply)
 def check_start(self):
  if self.batch:return
  if not Path(self.workspace.get()).is_dir():messagebox.showerror('Werkmap','Selecteer een bestaande werkmap.');return
  if self.include_oh.get() and not messagebox.askyesno('OpenHands','OpenHands kan lokale bestanden benaderen. Docker-isolatie is niet bewezen. Ook starten?'):return
  self.batch=True;self.batch_started=set();self.batch_opened=False;self.batch_deadline=time.monotonic()+240
  self.batch_steps={n:'wacht' for n in ('Docker','Ollama','AionUi')+ (('OpenHands',) if self.include_oh.get() else ())}
  self.one_button.state(['disabled']);self.batch_text.set('Controleren…');self.batch_bar['value']=0;self.note('Check & Start gestart. Geen interactieve terminals of bestaande containers worden automatisch gestart.');self.refresh()
 def batch_advance(self):
  # Called only after a fresh probe, on the Tk thread.
  for n in self.batch_steps:
   if self.batch_steps[n]=='fout':continue
   if self.batch_steps[n]=='klaar' and self.status.get(n)=='Online':continue
   if self.batch_steps[n]=='klaar':self.batch_steps[n]='start'
   if self.status.get(n)=='Online':self.batch_steps[n]='klaar';continue
   if n in self.batch_started:
    child=self.children.get(n)
    if (n in ('Ollama','OpenHands') and child is not None and child.poll() is not None) or time.monotonic()>=self.batch_deadline:
     self.batch_steps[n]='fout';self.service_fail[n]='Start mislukt of timeout; zie eigen terminal';continue
    continue
   if time.monotonic()>=self.batch_deadline:self.batch_steps[n]='fout';continue
   p=self.resolve(n)
   if not p:self.batch_steps[n]='fout';self.service_fail[n]='Installatiepad ontbreekt';continue
   child=self.children.get(n)
   try:
    if not child or child.poll() is not None:
     args={'Ollama':['serve'],'OpenHands':['--host','127.0.0.1','--port','8088']}.get(n,[])
     self.children[n]=sp.Popen(command(p,args),cwd=str(Path(p).parent) if n in ('AionUi','Docker') else self.workspace.get(),env=environment(),creationflags=0 if n in ('AionUi','Docker') else NEW_CONSOLE)
    self.batch_started.add(n);self.service_since[n]=time.monotonic();self.service_fail.pop(n,None);self.batch_steps[n]='start';self.note(n+': start aangevraagd')
   except Exception as e:self.batch_steps[n]='fout';self.service_fail[n]=str(e);self.note(n+': '+str(e))
  done=sum(v in ('klaar','fout') for v in self.batch_steps.values());self.batch_bar['value']=100*done/len(self.batch_steps)
  self.batch_text.set(' | '.join(n+': '+v for n,v in self.batch_steps.items()))
  if done==len(self.batch_steps):
   self.batch=False;self.one_button.state(['!disabled']);missing=[n for n in NAMES if not self.resolve(n) and self.status.get(n)!='Online'];failed=[n for n,v in self.batch_steps.items() if v=='fout'];self.batch_text.set(('Gereed' if not failed and not missing else 'Aandacht nodig')+' • '+str(done-len(failed))+'/'+str(done)+' services actief • '+('Ontbreekt/fout: '+', '.join(dict.fromkeys(failed+missing)) if failed or missing else 'Agents beschikbaar; kies een sessie.'));self.note(self.batch_text.get())
   if self.batch_steps.get('OpenHands')=='klaar':webbrowser.open('http://127.0.0.1:8088')
  self.paint_status()
  if self.batch:self.root.after(2000,self.refresh)
 def status_tick(self): self.refresh(); self.root.after(8000,self.status_tick)
 def monitor_tick(self):
  def probe():
   out={}
   try:
    d=shutil.disk_usage(ROOT if ROOT.exists() else ROOT.anchor or BASE);out['disk']=(f'{d.free/2**30:.0f} GiB vrij',100*d.used/d.total)
   except OSError:pass
   if WIN:
    try:
     class Mem(ctypes.Structure):_fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong)]+[(k,ctypes.c_ulonglong) for k in ('total','avail','page','pageavail','virtual','virtualavail','extended')]
     m=Mem();m.length=ctypes.sizeof(m)
     if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):out['ram']=(f'{(m.total-m.avail)/2**30:.1f} / {m.total/2**30:.0f} GiB',m.load)
     class FT(ctypes.Structure):_fields_=[('lo',ctypes.c_uint32),('hi',ctypes.c_uint32)]
     a,b,c=FT(),FT(),FT()
     if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(a),ctypes.byref(b),ctypes.byref(c)):
      idle,kernel,user=[(z.hi<<32)+z.lo for z in (a,b,c)]; now=(idle,kernel+user); prev=self.cpu_prev;self.cpu_prev=now
      if prev and now[1]>prev[1]:v=max(0,min(100,100*(1-(now[0]-prev[0])/(now[1]-prev[1]))));out['cpu']=(f'{v:.0f}%',v)
    except Exception:pass
   try:
    line=run('nvidia-smi',['--query-gpu=memory.used,memory.total,temperature.gpu,utilization.gpu','--format=csv,noheader,nounits'],5).splitlines()[0]; u,t,temp,util=map(float,line.split(','));out['gpu']=(f'{u/1024:.1f}/{t/1024:.1f} GiB • {temp:.0f}°C',100*u/t)
   except Exception:pass
   return out
  def apply(x):
   for k,v in x.items():self.metrics[k].set(v[0]);self.bars[k]['value']=v[1]
  self.job('monitor',probe,apply);self.root.after(3000,self.monitor_tick)
 def load_models(self):
  def fetch():
   tags=request('http://127.0.0.1:11434/api/tags')['models']; running={m['name'] for m in request('http://127.0.0.1:11434/api/ps')['models']};return [(m['name'],f"{m['size']/1e9:.2f} GB",'In geheugen' if m['name'] in running else 'Beschikbaar') for m in tags]
  self.job('Ollama modellen',fetch,lambda rows:self.fill(self.models,rows))
 def fill(self,t,rows):
  for x in t.get_children():t.delete(x)
  for row in rows:t.insert('','end',values=row)
 def selected(self,t):
  s=t.selection();return t.item(s[0],'values') if s else None
 def select_model(self):
  row=self.selected(self.models)
  if row:self.selected_model.set(row[0]);self.save();self.note('Modelvoorkeur: '+row[0])
 def model_action(self,action):
  row=self.selected(self.models); name=self.pull_name.get().strip() if action=='pull' else row[0] if row else ''
  if not name:return
  if not messagebox.askyesno('Ollama',f'{action}: {name}?'):return
  if action=='pull':
   p=self.resolve('Ollama')
   if not p:return
   try:sp.Popen([p,'pull',name],creationflags=NEW_CONSOLE,env=environment());self.note('Download gestart in eigen terminal: '+name)
   except Exception as e:self.note(str(e))
   return
  def work():
   if action=='delete':
    req=urllib.request.Request('http://127.0.0.1:11434/api/delete',data=json.dumps({'model':name}).encode(),method='DELETE',headers={'Content-Type':'application/json'});urllib.request.urlopen(req,timeout=30).close();return 'Verwijderd'
   request('http://127.0.0.1:11434/api/generate',{'model':name,'keep_alive':0,'stream':False},30);return 'Uit geheugen gehaald'
  self.job('model '+action,work,lambda x:(self.note(x+': '+name),self.load_models()))
 def load_containers(self):
  self.job('Docker containers',lambda:[(x['Names'],x['Image'],x['Status'],x['ID']) for x in json_lines(run('docker',['ps','-a','--format','{{json .}}']))],lambda rows:self.fill(self.containers,rows))
 def container_action(self,a):
  row=self.selected(self.containers)
  if not row:return
  if a!='logs' and not messagebox.askyesno('Docker',f'{a}: {row[0]}? Dit beïnvloedt de gekozen container.'):return
  args=['logs','--tail','100',row[3]] if a=='logs' else [a,row[3]]
  def done(x):
   self.note(f'{row[0]}: {x}',persist=a!='logs');self.load_containers();
   if a=='logs':self.tabs.select(self.pages['Logboek'])
  self.job('Docker '+a,lambda:run('docker',args,30),done)
 def render_profiles(self):self.fill(self.projects,[(n,v.get('workspace',''),v.get('model','')) for n,v in self.profiles.items()])
 def save_profile(self):
  n=self.profile.get().strip()
  if not n or not Path(self.workspace.get()).is_dir():messagebox.showerror('Profiel','Naam en bestaande werkmap vereist.');return
  self.profiles[n]={'workspace':self.workspace.get(),'model':self.selected_model.get()};self.save();self.render_profiles();self.note('Profiel opgeslagen: '+n)
 def load_profile(self):
  row=self.selected(self.projects)
  if row:self.profile.set(row[0]);self.workspace.set(row[1]);self.selected_model.set(row[2]);self.save();self.note('Profiel geladen: '+row[0])
 def delete_profile(self):
  row=self.selected(self.projects)
  if row and messagebox.askyesno('Profiel','Alleen profiel verwijderen, niet de bestanden?'):self.profiles.pop(row[0],None);self.save();self.render_profiles()
 def check_updates(self):
  paths={n:self.resolve(n) for n in REPOS}
  def work():
   rows=[]
   for n,repo in REPOS.items():
    p=paths[n];current='Niet vastgesteld';latest='Onbekend';source='GitHub release'
    try:
     if n in PACKAGES:
      if p:
       meta=Path(p).parent/'node_modules'/PACKAGES[n]/'package.json'
       if meta.is_file():current=json.loads(meta.read_text(encoding='utf-8'))['version']
      source='NPM latest';latest=request('https://registry.npmjs.org/'+urllib.parse.quote(PACKAGES[n],safe='')+'/latest',timeout=8)['version']
     else:
      if n=='Ollama' and p:current=run(p,['--version'],5)
      latest=request('https://api.github.com/repos/'+repo+'/releases/latest',timeout=8)['tag_name']
    except Exception as e:latest='Niet vastgesteld';source+=' (controle mislukt)'
    rows.append((n,current,latest,source))
   return rows
  self.note('Versiecontrole gestart.');self.job('Updates',work,lambda rows:(self.fill(self.updates,rows),self.note('Versiecontrole afgerond.')))
 def open_release(self):
  row=self.selected(self.updates)
  if row:webbrowser.open('https://github.com/'+REPOS[row[0]]+'/releases')
 def close(self):
  if hasattr(self,'nightshift') and getattr(self.nightshift,'api',None):
   try:self.nightshift.api.stop()
   except Exception:pass
  if hasattr(self,'nightshift') and self.nightshift.preview:
   self.nightshift.preview.shutdown();self.nightshift.preview.server_close()
  try:self.save()
  except OSError as e:messagebox.showwarning('Opslaan',str(e))
  self.closed=True;self.root.destroy()
if __name__=='__main__':
 root=tk.Tk()
 try: root.iconbitmap(default=str(Path(__file__).with_name('nightshift.ico')))
 except Exception: pass
 app=App(root)
 if '--nightshift' in sys.argv: root.after(300,lambda:app.tabs.select(app.pages['Night Shift'])); root.title('NightShift  /  V1.1-RC1')
 if '--autoresume' in sys.argv: root.after(5000,app.nightshift.try_auto_resume)
 root.mainloop()
