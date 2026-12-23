"""Tk interface: all displayed results originate from application services."""
import hashlib
import json
import re
import queue
import threading
import uuid
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from pathlib import Path
from nightshift_intelligence import merge_config
from nightshift_intelligence_service import store, settings, audit, smoke_benchmark, latest_run_events
from nightshift_hub import Hub, classify_file, is_projector

class IntelligenceCenter:
    def __init__(self,parent):
        self.parent=parent; self.queue=queue.Queue(); self.busy=False; self.results=[]; self.inspected=None
        self.cancel=threading.Event()
        ttk.Label(parent,text='Intelligence Center',font=('Segoe UI',22,'bold')).pack(anchor='w')
        ttk.Label(parent,text='Development · mogelijkheden worden pas geverifieerd na echte lokale tests.').pack(anchor='w',pady=(4,16))
        ttk.Button(parent,text='Night Shift: automatische adapterkeuze en programmeerbenchmarks',command=lambda:__import__('nightshift_adaptive_ui').open_settings(parent)).pack(anchor='w',pady=(0,12))
        book=ttk.Notebook(parent); book.pack(fill='both',expand=True); self.book=book
        self.pages={}; self.outputs={}
        for name in ('Runtime','LoRA Library','Geïnstalleerd','Benchmark Lab','Experience','Tijdlijn'):
            page=ttk.Frame(book,padding=16); book.add(page,text=name); self.pages[name]=page
        cfg=settings(); p=self.pages['Runtime']
        self.runtime=tk.StringVar(value=cfg['provider']); self.endpoint=tk.StringVar(value=cfg['endpoint'])
        ttk.Label(p,text='Provider voor inspectie en contractbenchmarks').pack(anchor='w')
        ttk.Combobox(p,textvariable=self.runtime,values=['ollama','llamacpp'],state='readonly').pack(anchor='w',pady=6)
        ttk.Entry(p,textvariable=self.endpoint,width=65).pack(anchor='w')
        bar=ttk.Frame(p);bar.pack(fill='x',pady=10)
        ttk.Button(bar,text='Instellingen opslaan',command=self.save).pack(side='left')
        ttk.Button(bar,text='Detecteer runtime en GPU',command=self.detect).pack(side='left',padx=8)
        ttk.Label(p,text='Dit zijn inspectie-instellingen. Automatische workerkeuze wordt apart ingesteld bij Adaptive engine en vereist programmeerbewijs.',wraplength=900).pack(anchor='w')
        self.output('Runtime')
        p=self.pages['LoRA Library']; self.query=tk.StringVar(value='Inkling adapter')
        bar=ttk.Frame(p);bar.pack(fill='x');ttk.Entry(bar,textvariable=self.query,width=45).pack(side='left')
        ttk.Button(bar,text='Zoek Hugging Face',command=self.search).pack(side='left',padx=8)
        ttk.Button(bar,text='Inspecteer repository',command=self.inspect).pack(side='left')
        ttk.Label(p,text='Stap 1: zoek (tip: "adapter" of "lora"). Stap 2: klik een repository; de bestanden verschijnen hieronder. Stap 3: kies een .gguf-LoRA en download (of een .safetensors-adapter en klik Omzetten naar GGUF…). Stap 4: activeer hem in de tab Geïnstalleerd.',wraplength=1100).pack(anchor='w',pady=8)
        self.listbox=tk.Listbox(p,height=8,bg='#141e2e',fg='#e6edf7',selectbackground='#4055a1',exportselection=False); self.listbox.pack(fill='x')
        self.listbox.bind('<<ListboxSelect>>',lambda _e:self.inspect())
        self.filename=tk.StringVar(); self.file_labels={}
        fr=ttk.Frame(p);fr.pack(fill='x',pady=6);ttk.Label(fr,text='Bestand:').pack(side='left',padx=(0,6))
        self.files=ttk.Combobox(fr,textvariable=self.filename,state='readonly',width=110); self.files.pack(side='left',fill='x',expand=True)
        bar=ttk.Frame(p);bar.pack(fill='x')
        ttk.Button(bar,text='Download geselecteerd bestand',command=self.download).pack(side='left')
        ttk.Button(bar,text='Omzetten naar GGUF…',command=self.convert_selected).pack(side='left',padx=(8,0))
        ttk.Button(bar,text='Pauzeer download',command=self.cancel.set).pack(side='left',padx=8)
        ttk.Button(bar,text='Naar Geïnstalleerd',command=lambda:(self.refresh_installed(),self.book.select(self.pages['Geïnstalleerd']))).pack(side='left')
        self.output('LoRA Library')
        p=self.pages['Geïnstalleerd']
        ttk.Label(p,text='LoRA\'s op deze pc. Alle ingeschakelde LoRA\'s worden tegelijk geladen; Night Shift kiest per modelverzoek zelf welke bij de taak past (of geen). Wisselen tussen LoRA\'s kost niets; wisselen naar het hoofdmodel laadt de LoRA-server automatisch uit.',wraplength=1100).pack(anchor='w')
        self.active_info=tk.StringVar(value='');ttk.Label(p,textvariable=self.active_info,font=('Segoe UI',10,'bold'),wraplength=1100).pack(anchor='w',pady=(6,6))
        cols=('Aan','Naam','Bron','Grootte','Taken','Status')
        self.installed=ttk.Treeview(p,columns=cols,show='headings',height=10)
        for c,w in zip(cols,(50,300,320,80,240,300)):self.installed.heading(c,text=c);self.installed.column(c,width=w,anchor='w')
        self.installed.pack(fill='x');self.installed.bind('<Double-1>',lambda _e:self.toggle())
        bar=ttk.Frame(p);bar.pack(fill='x',pady=8)
        ttk.Button(bar,text='Aan / uit',command=self.toggle).pack(side='left')
        ttk.Button(bar,text='Taken bewerken…',command=self.edit_tasks).pack(side='left',padx=8)
        ttk.Button(bar,text='Laadtest',command=self.test_load).pack(side='left')
        ttk.Button(bar,text='Vernieuwen',command=self.refresh_installed).pack(side='left',padx=8)
        ttk.Button(bar,text='Map openen',command=self.open_folder).pack(side='left')
        self.lora_mode=tk.BooleanVar(value=True)
        ttk.Checkbutton(bar,text='LoRA\'s gebruiken in Night Shift',variable=self.lora_mode,command=self.set_mode).pack(side='left',padx=16)
        ttk.Label(p,text='Taken = waar de LoRA goed in is: code, security, writing, agent en/of eigen woorden (bijv. "three.js, shader"). Zonder taken raadt Night Shift ze uit de naam. Dubbelklik een regel om hem aan of uit te zetten.',wraplength=1100).pack(anchor='w')
        self.installed_rows={}
        self.output('Geïnstalleerd')
        p=self.pages['Benchmark Lab']; self.model=tk.StringVar(value='inkling:128k-chat')
        ttk.Label(p,text='Contractproef: JSON-output en herstel van toolparameters; geen volledige engineeringbenchmark.').pack(anchor='w')
        ttk.Entry(p,textvariable=self.model,width=50).pack(anchor='w',pady=8)
        ttk.Button(p,text='Voer twee contractproeven uit',command=self.benchmark).pack(anchor='w')
        ttk.Button(p,text='Historische resultaten',command=lambda:self.show('Benchmark Lab',store().list('benchmark'))).pack(anchor='w',pady=6)
        self.output('Benchmark Lab')
        p=self.pages['Experience']
        ttk.Label(p,text='Lokale waarnemingen veranderen geen modelgewichten. Dataset-export vereist menselijke goedkeuring.').pack(anchor='w')
        ttk.Button(p,text='Toon runtimewaarnemingen',command=lambda:self.show('Experience',store().list('audit'))).pack(anchor='w',pady=8)
        ttk.Button(p,text='Exporteer meetgegevens',command=self.export).pack(anchor='w')
        self.output('Experience')
        p=self.pages['Tijdlijn']
        ttk.Button(p,text='Vernieuw echte events',command=lambda:self.show('Tijdlijn',{'intelligence':store().replay(),'laatste_run':latest_run_events()})).pack(anchor='w')
        self.output('Tijdlijn')
        self.status=tk.StringVar(value='Gereed');ttk.Label(parent,textvariable=self.status).pack(anchor='w',pady=8)
        try:
            from nightshift_adaptive import ensure_config;ensure_config(store())
        except Exception:pass
        self.refresh_installed()
        parent.after(200,self.poll)
    def output(self,name):
        frame=ttk.Frame(self.pages[name]); frame.pack(fill='both',expand=True,pady=8)
        text=tk.Text(frame,bg='#0b111c',fg='#e6edf7',wrap='word',font=('Segoe UI',10),state='disabled')
        scroll=ttk.Scrollbar(frame,command=text.yview);text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');text.pack(fill='both',expand=True);self.outputs[name]=text
    def show_text(self,name,line):
        text=self.outputs[name];text.configure(state='normal');text.delete('1.0','end');text.insert('end',line+'\n');text.configure(state='disabled')
    def append(self,name,line):
        text=self.outputs[name];text.configure(state='normal');text.insert('end',line+'\n');text.see('end');text.configure(state='disabled')
    def convert_selected(self):
        """Selected .safetensors LoRA -> GGUF for the local base model: download (if needed), adapter_config, convert with checks, load test."""
        if self.busy: messagebox.showinfo('Omzetten','Er loopt al een actie; wacht tot de statusregel "Voltooid" toont.');return
        if not self.inspected: messagebox.showinfo('Omzetten','Klik eerst een repository aan; kies daarna het .safetensors-bestand van de adapter.');return
        meta=self.inspected;filename=self.file_labels.get(self.filename.get(),self.filename.get())
        entry=next((x for x in meta.get('siblings',[]) if x.get('rfilename')==filename),None)
        if not entry or not filename.endswith('.safetensors'):
            messagebox.showinfo('Omzetten','Kies bij "Bestand" een .safetensors-adapter (meestal adapter_model.safetensors). Een .gguf-LoRA kun je direct downloaden.');return
        if re.search(r'model-\d+-of-\d+',filename):
            messagebox.showerror('Omzetten','Dit is een deel van een volledig model, geen adapter. Kies adapter_model.safetensors.');return
        folder=str(Path(filename).parent).replace('\\','/');cfg_name=('' if folder in ('','.') else folder+'/')+'adapter_config.json'
        if not any(x.get('rfilename')==cfg_name for x in meta.get('siblings',[])):
            messagebox.showerror('Omzetten',f'{cfg_name} ontbreekt in deze repository: zonder r en lora_alpha is de sterkte van de adapter onbekend. Omzetten is niet veilig.');return
        lfs=entry.get('lfs') or {};size=entry.get('size') or lfs.get('size');sha=lfs.get('sha256')
        if not sha or not size: messagebox.showerror('Omzetten','Dit bestand heeft geen verifieerbare SHA-256/grootte in de Hub-metadata.');return
        if size>4*1024**3: messagebox.showerror('Omzetten',f'{size/1024**3:.1f} GiB is te groot voor een adapter.');return
        if not messagebox.askyesno('Omzetten naar GGUF',f'{meta["id"]}\n{filename}  ({size/1024**2:.1f} MiB)\nRevision {meta["sha"][:12]}\n\n'
            'Night Shift doet dan, en toont elke stap hieronder:\n0. vooraf alleen de header controleren: past hij niet, dan wordt er niets gedownload\n1. het bestand downloaden (SHA-256 gecontroleerd) en adapter_config.json ophalen\n'
            '2. controleren dat elk onderdeel precies op een laag van jouw basismodel past (namen, vormen, rang)\n3. omzetten naar F16-GGUF en teruglezen\n'
            '4. laadtest op het basismodel (±2 min, GPU)\n\nPast iets niet, dan stopt het zonder bestand te maken. Doorgaan?'):return
        from nightshift_intelligence_service import DATA
        import nightshift_lora_convert as lc
        self.cancel.clear();self.queue.put(('_report_start',f'OMZETTEN NAAR GGUF — {meta["id"]} @ {meta["sha"][:12]} · {filename}',None))
        def say(x):self.queue.put(('_report',x,None))
        def work():
            try:return steps()
            except Exception as e:say(f'✗ Gestopt: {e}');return {'status':'failed','keep_report':True}
        def steps():
            repo,rev=meta['id'],meta['sha'];target=(DATA/'downloads'/repo/rev/filename)
            acfg=store().get('settings','adaptive',{}) or {};base=acfg.get('model_path')
            if not base or not Path(base).is_file():say('✗ Basismodel (.gguf) voor LoRA niet gevonden; stel eerst de Runtime in.');return {'status':'failed','keep_report':True}
            say('Vooraf controleren (alleen header en adapter_config.json, nog niets groots downloaden)…')
            try:config=json.loads(Hub().small(repo,rev,cfg_name).decode('utf-8'))
            except (ValueError,OSError) as e:say(f'✗ adapter_config.json niet leesbaar: {e}');return {'status':'failed','keep_report':True}
            try:
                head=lc.parse_header(Hub().header(repo,rev,filename))
                _plan,lines=lc.plan(filename,config,lc.read_gguf_info(base),header=head)
                for x in lines:say('   '+x)
                say('✓ Voorcontrole geslaagd: deze adapter past op je basismodel.')
            except lc.ConvertError as e:
                say('✗ Voorcontrole: '+str(e));say(f'Niets gedownload ({size/1024**2:.0f} MiB bespaard) en niets geschreven.');return {'status':'failed','keep_report':True}
            except (ValueError,OSError) as e:say(f'Voorcontrole niet mogelijk ({e}); de volledige controle gebeurt na de download.')
            if target.is_file() and target.stat().st_size==size and hashlib.sha256(target.read_bytes()).hexdigest()==sha:
                say(f'0. Al gedownload en SHA-256 klopt: {target}')
            else:
                say(f'0. Downloaden: {filename} ({size/1024**2:.1f} MiB)…')
                got=Hub().download(repo,rev,filename,DATA/'downloads',sha,size,stop=self.cancel.is_set,
                    progress=lambda done,total:self.queue.put(('_progress',f'Downloaden: {done/total:.0%} van {total/1024**2:.0f} MiB',None)))
                if got['status']!='downloaded':say('Download gepauzeerd; klik later opnieuw op Omzetten om verder te gaan.');return {'status':got['status'],'keep_report':True}
                say(f'   SHA-256 klopt ({sha[:16]}…).')
            name=repo.split('/')[-1]+('-'+Path(filename).parent.name if folder not in ('','.') else '')+'-converted-lora-F16.gguf'
            out=DATA/'downloads'/repo/rev/'converted'/name
            try:res=lc.convert(target,config,base,out,name=repo.split('/')[-1],progress=say)
            except lc.ConvertError:return {'status':'failed','keep_report':True}  # the report (with the reason) is already on screen
            key=repo+'@'+rev+':'+filename+'#gguf';card=meta.get('cardData') or {}
            item={'status':'downloaded','path':res['out'],'sha256':res['sha256'],'size':res['size'],'repo':repo,'revision':rev,'name':name,
                  'base_model':card.get('base_model'),'license':card.get('license'),'format':'gguf','converted_from':filename,'source_sha256':sha,
                  'conversion':{'report':res['report'],'targets':res['targets'],'r':res['r'],'alpha':res['alpha']},
                  'tags':[t for t in (meta.get('tags') or []) if isinstance(t,str)][:30],'validation_status':'unverified','benchmark_status':'unverified','enabled':True}
            store().put('adapter',key,item);store().emit('ADAPTER_CONVERTED',adapter_id=key,sha256=res['sha256'],source_sha256=sha)
            say('7. Laadtest: basismodel + deze LoRA op de GPU laden (±2 min)…')
            from nightshift_adaptive import load_check
            check=load_check(store(),item,DATA/'load-checks')
            store().put('adapter',key,dict(store().get('adapter',key),**check,enabled=check['load_check']=='ok'))
            say(('✓ Laadtest geslaagd' if check['load_check']=='ok' else '✗ Laadtest mislukt')+f": {check.get('load_message') or check.get('load_check')}")
            say('Klaar. Zie de tab Geïnstalleerd; zet bij Taken waar deze LoRA goed in is.' if check['load_check']=='ok' else 'De LoRA staat uit; het verslag hierboven laat zien waar het misging.')
            return {'status':'downloaded' if check['load_check']=='ok' else 'failed','keep_report':True}
        self.job('LoRA Library',work)
    def show(self,name,result):
        if isinstance(result,dict) and result.get('keep_report'):return
        text=self.outputs[name];text.configure(state='normal');text.delete('1.0','end')
        text.insert('1.0',json.dumps(result,ensure_ascii=False,indent=2));text.configure(state='disabled')
    def config(self): return merge_config({'provider':self.runtime.get(),'endpoint':self.endpoint.get()})
    def save(self):
        try:
            from nightshift_inference import local_endpoint
            cfg=self.config();local_endpoint(cfg['endpoint']);store().put('settings','global',cfg)
            self.status.set('Instellingen opgeslagen voor Intelligence Center; actieve runs blijven ongewijzigd.')
        except Exception as e: messagebox.showerror('Instellingen',str(e))
    def detect(self):
        cfg=self.config();self.job('Runtime',lambda:audit(cfg))
    def download(self):
        if self.busy: messagebox.showinfo('Download','Er loopt al een actie; wacht tot de statusregel "Voltooid" toont.');return
        if not self.inspected:
            if self.listbox.curselection(): messagebox.showinfo('Download','De repository wordt nog geïnspecteerd. Kies daarna een bestand en klik opnieuw.');self.inspect()
            else: messagebox.showinfo('Download','Klik eerst een repository in de lijst aan; daarna verschijnen de bestanden.')
            return
        meta=self.inspected; filename=self.file_labels.get(self.filename.get(),self.filename.get())
        entry=next((x for x in meta.get('siblings',[]) if x.get('rfilename')==filename),None)
        if not entry: messagebox.showinfo('Download','Kies eerst een bestand in het keuzeveld "Bestand". Deze repository heeft mogelijk geen .gguf/.safetensors-bestanden.');return
        lfs=entry.get('lfs') or {}; size=entry.get('size') or lfs.get('size'); sha=lfs.get('sha256')
        if not sha or not size:
            messagebox.showerror('Download','Dit bestand heeft geen verifieerbare SHA-256/grootte in Hub-metadata.');return
        if is_projector(filename):
            messagebox.showerror('Download','Dit is een vision-projector (mmproj), geen LoRA. Night Shift gebruikt al de projector van je eigen basismodel.');return
        if size>4*1024**3:
            messagebox.showerror('Download',f'{size/1024**3:.1f} GiB: dit is een volledig model, geen LoRA. LoRA-adapters zijn meestal 10 MiB tot 1 GiB.');return
        if size>1024**3: note_big='\n\nLet op: groter dan 1 GiB, mogelijk een volledig model in plaats van een LoRA.'
        else: note_big=''
        note='' if filename.lower().endswith('.gguf') else '\n\nLet op: .safetensors kan llama-server niet direct gebruiken; eerst converteren naar GGUF.'
        if not messagebox.askyesno('Download',f'{meta["id"]}\n{filename}\n{size/1024**2:.1f} MiB\nRevision {meta["sha"][:12]}\n\nDownloaden? Daarna wordt hij automatisch ingeschakeld en op het basismodel getest.{note}{note_big}'): return
        from nightshift_intelligence_service import DATA
        self.cancel.clear()
        def work():
            result=Hub().download(meta['id'],meta['sha'],filename,DATA/'downloads',sha,size,
                stop=self.cancel.is_set,progress=lambda done,total:self.queue.put(('_progress',f'Downloaden: {done/total:.0%} van {total/1024**2:.0f} MiB',None)))
            key=meta['id']+'@'+meta['sha']+':'+filename
            if result['status']=='downloaded':
                result.update(name=filename,base_model=(meta.get('cardData') or {}).get('base_model'),
                              license=(meta.get('cardData') or {}).get('license'),format=Path(filename).suffix.lstrip('.'),
                              validation_status='unverified',benchmark_status='unverified')
                result['tags']=[t for t in (meta.get('tags') or []) if isinstance(t,str)][:30]
                result['enabled']=result['format']=='gguf'
                for other in store().list('adapter'):
                    if 'enabled' not in other:
                        oid=other.pop('id');cfg=store().get('settings','adaptive',{}) or {}
                        store().put('adapter',oid,dict(other,enabled=other.get('sha256')==cfg.get('adapter_sha256')))
                store().put('adapter',key,result);store().emit('ADAPTER_DOWNLOADED',adapter_id=key,sha256=sha)
                if result['enabled']:
                    self.queue.put(('_progress','Gedownload. Laadtest op het basismodel loopt (±2 min)…',None))
                    from nightshift_adaptive import load_check
                    from nightshift_intelligence_service import DATA as D
                    check=load_check(store(),result,D/'load-checks')
                    item=store().get('adapter',key);store().put('adapter',key,dict(item,**check,enabled=check['load_check']=='ok'))
                    result.update(check)
                result['volgende_stap']='Zie tab Geïnstalleerd. Night Shift kiest hem automatisch bij passende taken.'
            return result
        self.job('LoRA Library',work)
    def refresh_installed(self):
        from nightshift_adaptive import describe,enabled_adapters
        cfg=store().get('settings','adaptive',{}) or {}
        items=store().list('adapter');flagged=any('enabled' in a for a in items)
        self.installed.delete(*self.installed.get_children());self.installed_rows={}
        seen=set()
        for item in items:
            path=Path(item.get('path',''));sha=item.get('sha256','')
            if not sha or sha in seen:continue
            seen.add(sha)
            on=item.get('enabled') if flagged else sha==cfg.get('adapter_sha256')
            fmt=(item.get('format') or path.suffix.lstrip('.')).lower()
            check=item.get('load_check')
            if not path.is_file():status='Bestand ontbreekt'
            elif fmt!='gguf':status='Converteren naar GGUF nodig'
            elif check=='failed':status='✗ Laadtest mislukt: '+str(item.get('load_message',''))[:60]
            elif check=='ok':status=f'✓ Laadtest geslaagd ({item.get("load_seconds","?")} s laden)'
            else:status='Nog niet getest (klik Laadtest)'
            name=item.get('name') or (item.get('repo','').split('/')[-1]+' (.gguf)' if item.get('repo') else path.name)
            iid=self.installed.insert('','end',values=('✔' if on else '—',name,item.get('repo',''),f'{(item.get("size") or 0)/1024**2:.0f} MiB',describe(item),status))
            self.installed_rows[iid]=dict(item,on=bool(on),format=fmt)
        self.lora_mode.set(cfg.get('mode')=='automatic')
        active=enabled_adapters(store(),cfg)
        if cfg.get('mode')!='automatic':self.active_info.set('LoRA-gebruik staat UIT: Night Shift gebruikt alleen het hoofdmodel.')
        elif active:self.active_info.set(f'{len(active)} LoRA(s) ingeschakeld: '+', '.join(a['label'] for a in active)+' · Night Shift kiest automatisch per taak.')
        else:self.active_info.set('Geen LoRA ingeschakeld: Night Shift gebruikt alleen het hoofdmodel.')
    def selected_installed(self):
        sel=self.installed.selection()
        if not sel: messagebox.showinfo('LoRA','Selecteer eerst een LoRA in de lijst.');return None
        return self.installed_rows.get(sel[0])
    def save_item(self,row,**changes):
        flag_all=not any('enabled' in a for a in store().list('adapter'))
        if flag_all:
            cfg=store().get('settings','adaptive',{}) or {}
            for other in store().list('adapter'):
                oid=other.pop('id');store().put('adapter',oid,dict(other,enabled=other.get('sha256')==cfg.get('adapter_sha256')))
        key=row['id'];item=store().get('adapter',key) or {}
        store().put('adapter',key,dict(item,**changes))
    def toggle(self):
        row=self.selected_installed()
        if not row:return
        if not row['on'] and row['format']!='gguf':messagebox.showerror('LoRA','Alleen .gguf-LoRA\'s kunnen worden ingeschakeld.');return
        self.save_item(row,enabled=not row['on']);self.refresh_installed()
        if not row['on'] and not row.get('load_check'):self.test_load(row)
    def edit_tasks(self):
        row=self.selected_installed()
        if not row:return
        from tkinter import simpledialog
        from nightshift_adaptive import describe
        value=simpledialog.askstring('Taken',f'Waar is {row.get("repo") or row.get("name")} goed in?\nCategorieën: code, security, writing, agent — plus eigen woorden, komma-gescheiden.\nLeeg = uit de naam raden (nu: {describe(dict(row,tasks=""))}).',initialvalue=row.get('tasks',''),parent=self.parent)
        if value is None:return
        self.save_item(row,tasks=value.strip());self.refresh_installed()
    def test_load(self,row=None):
        row=row or self.selected_installed()
        if not row:return
        def work():
            from nightshift_intelligence_service import require_idle,DATA
            from nightshift_adaptive import load_check
            require_idle()
            self.queue.put(('_progress','Laadtest: basismodel + LoRA laden op de GPU (±2 min)…',None))
            check=load_check(store(),row,DATA/'load-checks')
            self.save_item(row,**check);return check
        self.job('Geïnstalleerd',work)
    def set_mode(self):
        from nightshift_adaptive import ensure_config
        cfg=ensure_config(store());cfg['mode']='automatic' if self.lora_mode.get() else 'manual'
        store().put('settings','adaptive',cfg);self.refresh_installed()
    def open_folder(self):
        import os
        from nightshift_intelligence_service import DATA
        row=self.installed_rows.get((self.installed.selection() or [''])[0])
        folder=Path(row['path']).parent if row else DATA
        folder.mkdir(parents=True,exist_ok=True);os.startfile(folder)
    def job(self,page,fn):
        if self.busy: return
        self.busy=True; self.status.set('Bezig…')
        def work():
            try: self.queue.put((page,fn(),None))
            except Exception as e: self.queue.put((page,None,str(e)))
        threading.Thread(target=work,daemon=True).start()
    def search(self):
        query=self.query.get().strip();self.job('LoRA Library',lambda:Hub().search(query))
    def inspect(self):
        sel=self.listbox.curselection()
        if not sel: messagebox.showinfo('Inspecteren','Klik eerst een repository in de lijst aan.');return
        if self.busy:return
        self.inspected=None;self.files['values']=[];self.filename.set('')
        repo=self.results[sel[0]]['id'];self.status.set(f'Bestanden van {repo} ophalen…');self.job('LoRA Library',lambda:Hub().inspect(repo))
    def benchmark(self):
        cfg=self.config();model=self.model.get().strip()
        self.job('Benchmark Lab',lambda:smoke_benchmark(cfg,model))
    def export(self):
        name=filedialog.asksaveasfilename(defaultextension='.json',initialfile='intelligence-metingen.json')
        if name:
            Path(name).write_text(json.dumps({'audits':store().list('audit'),'benchmarks':store().list('benchmark')},indent=2),encoding='utf-8')
            self.status.set('Meetgegevens geëxporteerd')
    def poll(self):
        if not self.parent.winfo_exists(): return
        try:
            while True:
                page,result,error=self.queue.get_nowait()
                if page=='_progress':self.status.set(result);continue
                if page=='_report':self.append('LoRA Library',result);continue
                if page=='_report_start':self.show_text('LoRA Library',result);continue
                self.busy=False
                self.status.set(error or ('Omzetten gestopt — zie het verslag' if isinstance(result,dict) and result.get('keep_report') and result.get('status')!='downloaded' else 'Voltooid'))
                self.show(page,{'status':'failed','error':error} if error else result)
                if page=='Geïnstalleerd' or (page=='LoRA Library' and isinstance(result,dict) and (result.get('status')=='downloaded' or result.get('keep_report'))):self.refresh_installed()
                if page=='LoRA Library' and isinstance(result,list):
                    self.results=result;self.listbox.delete(0,'end')
                    for row in result:self.listbox.insert('end',row['id']+('   ← waarschijnlijk LoRA/adapter' if any(k in row['id'].lower() for k in ('lora','adapter','adapted')) else ''))
                    self.status.set(f'{len(result)} repositories gevonden · klik er één aan om de bestanden te zien')
                elif page=='LoRA Library' and isinstance(result,dict) and result.get('sha') and result.get('siblings'):
                    self.inspected=result;self.file_labels={}
                    rows=[]
                    for x in result['siblings']:
                        name=x['rfilename']
                        if Path(name).suffix not in ('.gguf','.safetensors'):continue
                        size=x.get('size') or (x.get('lfs') or {}).get('size') or 0
                        kind=classify_file(name,size)
                        label=f'{name}  ·  {size/1024**2:,.0f} MiB  ·  {kind}';self.file_labels[label]=name;rows.append((0 if 'bruikbaar' in kind else 1,size,label))
                    labels=[r[2] for r in sorted(rows)]
                    self.files['values']=labels;self.filename.set(labels[0] if labels else '')
                    card=result.get('cardData') or {}
                    self.show(page,{'repository':result['id'],'revisie':result['sha'][:12],'basismodel':card.get('base_model'),'licentie':card.get('license'),
'bestanden':labels or ['Geen .gguf/.safetensors-bestanden'],
                                    'uitleg':'Kies hierboven een bestand met "LoRA (.gguf) bruikbaar" en klik Download.'})
                    self.status.set(f'{len(labels)} modelbestand(en) gevonden' if labels else 'Geen bruikbare bestanden in deze repository')
        except queue.Empty: pass
        self.parent.after(200,self.poll)
