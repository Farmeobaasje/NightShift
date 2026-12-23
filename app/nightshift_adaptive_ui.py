"""Night Shift settings: configure, measure, activate, inspect decisions."""
import json
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from nightshift_intelligence import file_hash
from nightshift_intelligence_service import store,DATA,require_idle
from nightshift_adaptive import choose,validate_files

def open_settings(parent):
    win=tk.Toplevel(parent);win.title('Night Shift — Adaptive engine');win.geometry('1040x760');win.minsize(800,600)
    AdaptivePanel(win)
    return win

class AdaptivePanel:
    def __init__(self,parent):
        self.parent=parent;self.queue=queue.Queue();self.cancel=threading.Event();self.busy=False
        self.config=store().get('settings','adaptive',{});self.vars={}
        top=ttk.Frame(parent,padding=16);top.pack(fill='both',expand=True)
        ttk.Label(top,text='Adaptive engine',font=('Segoe UI',22,'bold')).pack(anchor='w')
        ttk.Label(top,text='Instellen → programmeren en testen → automatische keuze → controleerbaar besluit').pack(anchor='w',pady=(4,12))
        tabs=ttk.Notebook(top);tabs.pack(fill='both',expand=True)
        setup=ttk.Frame(tabs,padding=14);measure=ttk.Frame(tabs,padding=14);decisions=ttk.Frame(tabs,padding=14)
        for title,frame in [('Instellingen',setup),('Programmeerbenchmarks',measure),('Keuzes en bewijs',decisions)]:tabs.add(frame,text=title)
        for key,label in [('executable','llama-server programma'),('model_path','Bestaand basismodel (.gguf)'),('adapter_path','Extra LoRA-adapter (optioneel, .gguf)')]:
            ttk.Label(setup,text=label).pack(anchor='w',pady=(8,2));row=ttk.Frame(setup);row.pack(fill='x')
            var=tk.StringVar(value=self.config.get(key,''));self.vars[key]=var
            ttk.Entry(row,textvariable=var).pack(side='left',fill='x',expand=True)
            ttk.Button(row,text='Bladeren',command=lambda v=var:self.browse(v)).pack(side='left',padx=6)
        self.mode=tk.StringVar(value=self.config.get('mode','manual'));self.context=tk.StringVar(value=str(self.config.get('context',65536)))
        ttk.Label(setup,text='Selectiemodus').pack(anchor='w',pady=(14,4))
        ttk.Radiobutton(setup,text='Uit — alleen het hoofdmodel (Ollama)',variable=self.mode,value='manual').pack(anchor='w')
        ttk.Radiobutton(setup,text='Automatisch — Night Shift kiest per taak de passende LoRA (Intelligence → Geïnstalleerd)',variable=self.mode,value='automatic').pack(anchor='w')
        ttk.Label(setup,text='Context voor de LoRA-server (Night Shift-prompts zijn ±30–50k tokens)').pack(anchor='w',pady=(14,4))
        ttk.Combobox(setup,textvariable=self.context,values=['16384','32768','65536','98304','131072'],state='readonly',width=12).pack(anchor='w')
        ttk.Label(setup,text='LoRA-paden staan in Intelligence → Geïnstalleerd; daar zet je LoRA\'s aan of uit. Het LoRA-veld hierboven is optioneel. Programmeerbenchmarks zijn optioneel en geen voorwaarde meer.',wraplength=900).pack(anchor='w',pady=14)
        ttk.Button(setup,text='Controleren en opslaan voor volgende runs',command=self.save).pack(anchor='w')
        ttk.Label(measure,text='Echte broncode, onafhankelijke assertions, twee herhalingen per taak en kandidaat. Uitvoering in Docker zonder netwerk, met geheugen- en tijdslimieten.',wraplength=900).pack(anchor='w')
        bar=ttk.Frame(measure);bar.pack(fill='x',pady=12)
        self.domain=tk.StringVar(value='python')
        domain_box=ttk.Combobox(bar,textvariable=self.domain,values=['python','javascript'],state='readonly',width=12);domain_box.pack(side='left',padx=(0,8));domain_box.bind('<<ComboboxSelected>>',lambda e:self.refresh())
        self.bench_start=ttk.Button(bar,text='Start programmeerbenchmark',command=self.benchmark);self.bench_start.pack(side='left')
        self.bench_stop=ttk.Button(bar,text='Stop benchmark',command=self.cancel.set);self.bench_stop.pack(side='left',padx=8);self.bench_stop.state(['disabled'])
        ttk.Button(bar,text='Resultaten vernieuwen',command=self.refresh).pack(side='left')
        self.history=tk.StringVar();self.history_box=ttk.Combobox(measure,textvariable=self.history,state='readonly');self.history_box.pack(fill='x');self.history_box.bind('<<ComboboxSelected>>',lambda e:self.refresh())
        self.bench_summary=tk.StringVar(value='Nog geen metingen')
        ttk.Label(measure,textvariable=self.bench_summary,font=('Segoe UI',12,'bold'),wraplength=900).pack(anchor='w',pady=8)
        table=ttk.Frame(measure);table.pack(fill='both',expand=True)
        self.results=ttk.Treeview(table,columns=('task','candidate','repeat','result','duration'),show='headings',height=8)
        for key,label,width in [('task','Programmeertaak',240),('candidate','Kandidaat',130),('repeat','Herhaling',90),('result','Testresultaat',130),('duration','Duur',100)]:
            self.results.heading(key,text=label);self.results.column(key,width=width)
        self.results.pack(side='left',fill='both',expand=True);self.results.bind('<<TreeviewSelect>>',self.show_case)
        scrollbar=ttk.Scrollbar(table,orient='vertical',command=self.results.yview);scrollbar.pack(side='right',fill='y');self.results.configure(yscrollcommand=scrollbar.set)
        ttk.Label(measure,text='Selecteer een proef voor testuitvoer en gegenereerde code.').pack(anchor='w',pady=(8,0))
        self.case_detail=tk.Text(measure,wrap='word',height=5,bg='#0b111c',fg='#e6edf7');self.case_detail.pack(fill='x',pady=8)
        ttk.Button(decisions,text='Vernieuw keuzes en bewijs',command=self.refresh).pack(anchor='w')
        self.evidence=tk.Text(decisions,wrap='word',bg='#0b111c',fg='#e6edf7');self.evidence.pack(fill='both',expand=True,pady=8)
        self.status=tk.StringVar(value='Gereed');ttk.Label(top,textvariable=self.status,wraplength=940).pack(anchor='w',pady=8)
        self.refresh();parent.after(150,self.poll)
        parent.winfo_toplevel().protocol('WM_DELETE_WINDOW',self.close)
    def close(self):
        if self.busy:
            self.cancel.set();self.status.set('Stop aangevraagd; wacht op afronding voordat je dit venster sluit.');return
        self.parent.destroy()
    def browse(self,var):
        path=filedialog.askopenfilename(parent=self.parent)
        if path:var.set(path)
    def start_job(self,fn):
        if self.busy:return
        self.busy=True;self.cancel.clear();self.status.set('Bezig…')
        self.bench_start.state(['disabled']);self.bench_stop.state(['!disabled'])
        def work():
            try:self.queue.put(('done',fn()))
            except Exception as e:self.queue.put(('error',str(e)))
        threading.Thread(target=work,daemon=True).start()
    def save(self):
        cfg={k:v.get().strip() for k,v in self.vars.items()};cfg.update(mode=self.mode.get(),context=int(self.context.get()),scale=1.0,output_tokens=768)
        def work():
            require_idle()
            validate_files(cfg)
            if cfg.get('adapter_path') and Path(cfg['adapter_path']).is_file():cfg['adapter_sha256']=file_hash(cfg['adapter_path'])
            merged=dict(store().get('settings','adaptive',{}) or {},**cfg)
            store().put('settings','adaptive',merged);self.config=merged
            return 'Opgeslagen. Actieve runs wijzigen niet; volgende runs lezen deze instellingen.'
        self.start_job(work)
    def benchmark(self):
        if self.busy:return
        self.follow_new_benchmark=True
        cfg=store().get('settings','adaptive',{})
        domain=self.domain.get()
        def work():
            from nightshift_programming_bench import run
            result=run(cfg,store(),DATA/'programming-benchmarks',stop=self.cancel.is_set,
                       progress=lambda s:self.queue.put(('progress',s)),domain=domain)
            return 'Benchmark afgerond. '+self.winner_label(result.get('winner'))
        self.start_job(work)
    def refresh(self):
        reports=store().list('programming_benchmark');cfg=store().get('settings','adaptive',{})
        from nightshift_adaptive import SUITES
        matching=[r for r in reports if r.get('suite')==SUITES[self.domain.get()]]
        choices={f'{r["at"][:19]} · {r["id"][:10]}':r for r in matching}
        self.history_box['values']=list(choices)
        if self.history.get() not in choices:self.history.set(next(iter(choices),''))
        selection=self.results.selection()
        for item in self.results.get_children():self.results.delete(item)
        self.case_rows={}
        latest=choices.get(self.history.get(),{});cases=latest.get('cases',[])
        for n,c in enumerate(cases):
            key=str(n);self.case_rows[key]=c
            self.results.insert('','end',iid=key,values=(c['task'],'LoRA-adapter' if c['candidate']=='adapter' else 'Basismodel',c['repetition']+1,'Geslaagd' if c['passed'] else 'Mislukt',f'{c["seconds"]:.1f} s'))
        if selection and selection[0] in self.case_rows:self.results.selection_set(selection)
        self.bench_summary.set(f'{sum(c["passed"] for c in cases)}/{len(cases)} proeven geslaagd · '+('Afgerond · '+self.winner_label(latest.get('winner')) if latest.get('complete') else 'Nog niet afgerond') if latest else 'Nog geen programmeerbenchmark voor deze taal uitgevoerd')
        decision=choose(cfg,reports);recent=store().list('routing_decision')[:30]
        js=choose(cfg,reports,task='javascript')
        text=f'VOLGENDE PYTHON-VERZOEK\n{decision["reason"]}\nRuntime: {decision["provider"]} · adapter: {decision.get("adapter") or "geen"}\n\nVOLGENDE JAVASCRIPT-VERZOEK\n{js["reason"]}\nRuntime: {js["provider"]} · adapter: {js.get("adapter") or "geen"}\n\nRECENTE RUNS\n'
        for row in recent:text+=f'{row.get("run_id","")} · {row.get("at","")}\n{row.get("reason","")}\n\n'
        if not recent:text+='Nog geen run met de nieuwe engine gestart.\n'
        self.evidence.configure(state='normal');self.evidence.delete('1.0','end');self.evidence.insert('1.0',text);self.evidence.configure(state='disabled')
    @staticmethod
    def winner_label(winner):
        return {'base':'Geen bewezen adaptervoordeel','adapter':'Adapter scoort beter'}.get(winner,'Geen kandidaat voldoet')
    def show_case(self,event=None):
        selected=self.results.selection()
        if not selected:return
        c=self.case_rows[selected[0]]
        self.case_detail.configure(state='normal');self.case_detail.delete('1.0','end')
        self.case_detail.insert('1.0',(c.get('error') or c.get('output') or 'Geen testuitvoer')+'\n\nGegenereerde code:\n'+(c.get('source') or c.get('response') or 'Geen uitvoerbare code'))
        self.case_detail.configure(state='disabled')
    def poll(self):
        if not self.parent.winfo_exists():return
        try:
            while True:
                kind,text=self.queue.get_nowait();self.status.set(text)
                if kind=='progress' and getattr(self,'follow_new_benchmark',False):
                    self.history.set('');self.follow_new_benchmark=False;self.refresh()
                if kind!='progress':
                    self.busy=False;self.bench_start.state(['!disabled']);self.bench_stop.state(['disabled']);self.refresh()
        except queue.Empty:pass
        if time.monotonic()-getattr(self,'last_refresh',0)>3:
            self.last_refresh=time.monotonic();self.refresh()
        self.parent.after(150,self.poll)

if __name__=='__main__':
    root=tk.Tk();root.title('Night Shift — Adaptive engine');root.geometry('1040x760');root.minsize(800,600)
    AdaptivePanel(root);root.mainloop()
