"""Readable run summary and portable run dossier export."""
import json, os, stat, tempfile, zipfile
from pathlib import Path
from datetime import datetime

def read(path, default=None):
    try:return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError,ValueError):return default

def summary(run):
    run=Path(run);s=read(run/'state.json',{});cfg=read(run/'config.json',{})
    ss=read(run/'sessions-state.json',{}).get('sessions',{})
    snap=read(run/'verification-snapshot.json',{});qa=snap.get('qa',{})
    if not qa:
        cycles=sorted(run.glob('cycle-[0-9][0-9][0-9].json'))
        qa=read(cycles[-1],{}).get('qa',{}) if cycles else read(run/'baseline-qa.json',{})
    from nightshift_feedback import items
    feedback=items(run)
    events=[]
    try:
        with (run/'events.jsonl').open(encoding='utf-8') as f:
            for line in f:
                try:events.append(json.loads(line))
                except ValueError:pass
    except OSError:pass
    mcp=[e for e in events if e.get('type')=='mcp']
    pending=[r['text'] for v in ss.values() for r in v.get('results',[]) if r.get('ok') is not True]
    pending+=['Feedback: '+f['text'] for f in feedback if not f['closed']]
    pending+=['Afgesloten feedback zonder ontvangstregistratie: '+f['text'] for f in feedback if f['closed'] and not f['receipt']]
    pending+=list(qa.get('errors') or [])
    boot=cfg.get('bootstrap');name=boot.get('name') if isinstance(boot,dict) else boot
    tokens=s.get('tokens',{});diff=s.get('patch_diff') or {}
    lines=[f'# {name or Path(cfg.get("project") or run.name).name}', '',
           f'Run: {run.name}',f'Status: {s.get("status","onbekend")}',f'Reden: {s.get("message","Nog geen status beschikbaar")}',
           f'Start: {s.get("started","—")} · Einde: {s.get("finished","nog actief")}',
           f'Werkmap: {s.get("candidate") or cfg.get("project") or "—"}',
           '', '## Resultaat en bewijs',
           f'- {sum(v.get("status")=="done" for v in ss.values())}/{len(ss)} mijlpalen volgens de controller afgerond.',
           f'- Netto wijziging: {diff.get("files","nog niet vastgesteld")} bestanden; +{diff.get("insertions",0)}/−{diff.get("deletions",0)} regels.',
           f'- Laatste technische QA: {"geslaagd" if qa.get("ok") is True else "niet geslaagd" if qa.get("ok") is False else "niet beschikbaar"}.',
           f'- Browsermetingen: {len(qa.get("routes") or [])}; screenshots: {len(qa.get("screenshots") or [])}.',
           '- Technische QA en modeloordelen zijn geen menselijke goedkeuring of garantie van visuele kwaliteit.',
           '', '## Sessies']
    lines += [f'- {v.get("name",k)}: {v.get("status")} · {v.get("passed",0)}/{v.get("total","?")} doelen · {v.get("cycles",0)} rondes' for k,v in ss.items()]
    lines+=['','## Aandacht nodig']+(['- '+str(x) for x in pending] or ['- Geen open punten geregistreerd. Bekijk de preview en beoordeel het resultaat zelf.'])
    lines+=['','## Inzet en efficiëntie',f'- Codex: {s.get("codex_runs",0)} adviesrondes.',
            f'- MCP: {len(mcp)} aanroepen; {sum(e.get("ok") is False for e in mcp)} mislukt.',
            f'- Model: {tokens.get("requests",0)} verzoeken; {tokens.get("prompt",0):,} invoer- en {tokens.get("output",0):,} uitvoertokens.',
            f'- Feedback: {len(feedback)} berichten; {sum(not f["closed"] for f in feedback)} open.',
            '', '## Volgende stap', 'Bekijk het resultaat en de open punten. Gebruik Feedback om gericht bij te sturen; gebruik HANDOFF.md om verder te werken.']
    return {'state':s,'text':'\n'.join(lines)+'\n','done':sum(v.get('status')=='done' for v in ss.values()),'total':len(ss),'qa':qa,'pending':pending}

def files(root):
    skip={'.git','node_modules','__pycache__','.venv','project-backup','candidate','input','build','deps'}
    for folder,dirs,names in os.walk(root,followlinks=False):
        def linked(p):return p.is_symlink() or bool(getattr(p.lstat(),'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT)
        dirs[:]=[d for d in dirs if d not in skip and not linked(Path(folder)/d)]
        for n in names:
            p=Path(folder)/n
            if linked(p) or n.startswith('.env') or n in ('STOP','active.lock') or p.suffix.lower() in ('.zip','.tmp','.pem','.key'):continue
            yield p

def export_run(run,destination):
    run=Path(run).resolve();destination=Path(destination).resolve()
    if not (run/'state.json').is_file():raise ValueError('Geen leesbare run geselecteerd.')
    if destination==run or run in destination.parents:raise ValueError('Bewaar de export buiten de runmap.')
    report=summary(run);s=report['state'];included=[]
    fd,tmp=tempfile.mkstemp(suffix='.zip',dir=destination.parent);os.close(fd)
    try:
        with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED) as z:
            z.writestr('LEESMIJ.md',report['text']+'\nExport bevat rungegevens en mogelijk projectinhoud uit logs/prompts. Controleer deze vóór delen. Installaties, caches, Git en oorspronkelijke projectback-ups zijn niet inbegrepen.\nBij een actieve run is dit een momentopname; bestanden kunnen tijdens export veranderen.\n')
            for p in files(run):
                name='run/'+p.relative_to(run).as_posix();z.write(p,name);included.append(name)
            build=Path(s.get('last_good_dist') or run/'missing').resolve()
            if run in build.parents and build.is_dir():
                for p in files(build):
                    name='gecontroleerde-build/'+p.relative_to(build).as_posix();z.write(p,name);included.append(name)
            z.writestr('export-manifest.json',json.dumps({'run':run.name,'exported':datetime.now().astimezone().isoformat(),'status':s.get('status'),'files':included},ensure_ascii=False,indent=2))
        os.replace(tmp,destination)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return str(destination)

class RunOverview:
    def __init__(self,parent,get_run):
        import tkinter as tk
        from tkinter import ttk
        self.parent=parent;self.get_run=get_run;self.key=None
        self.head=ttk.Label(parent,text='Selecteer een run',font=('Segoe UI',18,'bold'));self.head.pack(anchor='w',padx=12,pady=10)
        bar=ttk.Frame(parent);bar.pack(fill='x',padx=12,pady=8);self.values=[]
        for title in ('Actieve tijd','Werkrondes','Mijlpalen','Technische QA'):
            card=tk.Frame(bar,bg='#19233a',padx=14,pady=12);card.pack(side='left',fill='x',expand=True,padx=3)
            tk.Label(card,text=title,bg='#19233a',fg='#afbdd3',font=('Segoe UI',10)).pack(anchor='w')
            value=tk.Label(card,text='—',bg='#19233a',fg='#f1f3fc',font=('Segoe UI',16,'bold'));value.pack(anchor='w');self.values.append(value)
        frame=ttk.Frame(parent);frame.pack(fill='both',expand=True,padx=12,pady=8)
        self.body=tk.Text(frame,bg='#101728',fg='#f1f3fc',wrap='word',font=('Segoe UI',11),relief='flat',padx=14,pady=12,state='disabled')
        self.body.tag_configure('heading',font=('Segoe UI',14,'bold'),foreground='#afa7ff',spacing1=12,spacing3=6)
        scroll=ttk.Scrollbar(frame,command=self.body.yview);self.body.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');self.body.pack(fill='both',expand=True)
        self.tick()
    def tick(self):
        if not self.parent.winfo_exists():return
        run=self.get_run()
        try:
            key=(str(run),(Path(run)/'state.json').stat().st_mtime_ns) if run else None
            if key!=self.key:
                self.key=key
                if run:
                    report=summary(run);s=report['state'];self.head.configure(text='Runoverzicht · '+Path(run).name)
                    values=[f'{round((s.get("active_seconds") or 0)/60)} min',str(s.get('cycle',0)),f'{report["done"]}/{report["total"]}','Geslaagd' if report['qa'].get('ok') is True else 'Open / onbekend']
                    for label,value in zip(self.values,values):label.configure(text=value)
                    self.body.configure(state='normal');self.body.delete('1.0','end')
                    for line in report['text'].splitlines():
                        if line.startswith('#'):self.body.insert('end',line.lstrip('# ')+'\n','heading')
                        else:self.body.insert('end',('• '+line[2:] if line.startswith('- ') else line)+'\n')
                    self.body.configure(state='disabled')
        except (OSError,ValueError):pass
        self.parent.after(3000,self.tick)
