"""Owner feedback inbox. UI writes requests, worker writes separate receipts."""
import base64, json, os, re, shutil, uuid
from datetime import datetime
from pathlib import Path

def read(path, default=None):
    try: return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError): return default

def save(path, data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,path)

def items(run):
    if not run:return []
    result=[]
    for p in sorted((Path(run)/'feedback'/'inbox').glob('*.json')):
        d=read(p,{})
        if d.get('id')!=p.stem:continue
        d['closed']=bool(read(Path(run)/'feedback'/'closed'/p.name,False))
        d['receipt']=read(Path(run)/'feedback'/'receipts'/p.name,{})
        result.append(d)
    used={int(d['nr']) for d in result if str(d.get('nr') or '').isdigit()};n=0
    for d in result:  # older feedback has no number yet: give it the first free one, in order of arrival
        if not str(d.get('nr') or '').isdigit():
            n+=1
            while n in used:n+=1
            d['nr']=n;used.add(n)
    return result

MAX_IMAGE_BYTES=10*1024*1024
MAX_OPEN_IMAGE_FEEDBACK=4

def _image_type(path):
    suffix=Path(path).suffix.lower()
    return suffix in ('.png','.jpg','.jpeg')

def _valid_image(path):
    path=Path(path)
    if not _image_type(path):return False
    try:
        if path.stat().st_size>MAX_IMAGE_BYTES:return False
        data=path.read_bytes()
    except OSError:return False
    return (data.startswith(b'\x89PNG\r\n\x1a\n') or
            data.startswith(b'\xff\xd8\xff'))

PRIORITIES=('kritiek','normaal','info')  # kritiek: cycle stops after the current action; normaal: next step; info: next cycle, never interrupts

def priority_of(d):
    return d.get('priority') if d.get('priority') in PRIORITIES else 'normaal'

def submit(run, text, image=None, priority='normaal', by=None):
    if priority not in PRIORITIES:raise ValueError('Kies kritiek, normaal of info.')
    text=text.strip()
    if not text and not image:raise ValueError('Schrijf feedback of voeg een afbeelding toe.')
    if text and not 3<=len(text)<=4000:raise ValueError('Gebruik 3 tot 4000 tekens per bericht.')
    if len([x for x in items(run) if not x['closed']])>=20:raise ValueError('Er staan 20 berichten open. Rond eerst afgehandelde feedback af.')
    if image:
        image=Path(image).expanduser().resolve()
        if not image.is_file():raise ValueError('De gekozen afbeelding bestaat niet meer.')
        if not _image_type(image):raise ValueError('Gebruik een PNG- of JPEG-afbeelding.')
        if image.stat().st_size>MAX_IMAGE_BYTES:raise ValueError('Een afbeelding mag maximaal 10 MiB zijn.')
        if not _valid_image(image):raise ValueError('Dit bestand is geen geldige PNG- of JPEG-afbeelding.')
        if sum(bool(x.get('images')) for x in pending(run))>=MAX_OPEN_IMAGE_FEEDBACK:
            raise ValueError('Er kunnen maximaal vier feedbackafbeeldingen tegelijk openstaan. Los eerst een bericht op.')
    key=datetime.now().strftime('%Y%m%d%H%M%S%f')+'-'+uuid.uuid4().hex[:8]
    row={'id':key,'nr':next_number(run),'created':datetime.now().astimezone().isoformat(),'text':text,'priority':priority}
    if by:row['by']=by  # written by NightShift itself, not by the owner
    if image:
        relative=Path('feedback')/'images'/(key+image.suffix.lower())
        destination=Path(run)/relative;destination.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(image,destination)
        row['images']=[{'path':relative.as_posix(),'name':image.name}]
    save(Path(run)/'feedback'/'inbox'/(key+'.json'),row)
    return key

# ---------- feedback as memory: F-numbers, status, closing ----------
def next_number(run):
    rows=items(run);return max([int(x.get('nr') or 0) for x in rows]+[len(rows)])+1

def label(d):
    return 'F'+str(d.get('nr') or '?')

def status_of(d):
    if d.get('closed'):return 'klaar'
    return (d.get('receipt') or {}).get('state') or ('aangeboden' if d.get('receipt') else 'nieuw')

def find(run, ref):
    ref=str(ref or '').strip().upper().lstrip('#')
    for d in items(run):
        if d['id'].upper()==ref or label(d).upper()==ref or label(d)[1:]==ref:return d
    return None

def close(run, ref, by, note=''):
    d=find(run,ref)
    if not d:raise ValueError(f'Feedback {ref} bestaat niet.')
    save(Path(run)/'feedback'/'closed'/(d['id']+'.json'),{'confirmed_by':by,'note':str(note)[:2000],'t':datetime.now().astimezone().isoformat()})
    return d

def reopen(run, ref, note=''):
    d=find(run,ref)
    if not d:raise ValueError(f'Feedback {ref} bestaat niet.')
    try:(Path(run)/'feedback'/'closed'/(d['id']+'.json')).unlink()
    except FileNotFoundError:pass
    p=Path(run)/'feedback'/'receipts'/(d['id']+'.json');r=read(p,{});r['state']='heropend';r['reopen_note']=str(note)[:2000];r.pop('reoffered',None);save(p,r)
    return d

def model_update(run, ref, state, note, cycle=None, step=None):
    """The model reports progress on one feedback item: working (bezig) or done (klaar -> removed from memory)."""
    d=find(run,ref)
    if not d:raise ValueError(f'Onbekende feedback "{ref}". Open punten: '+(', '.join(label(x) for x in pending(run)) or 'geen'))
    if d['closed']:return f'{label(d)} is al afgerond.'
    note=' '.join(str(note or '').split())[:1500]
    if state in ('done','klaar'):
        if len(note)<10:raise ValueError('feedback done verwacht in "note" wat je veranderd en gecontroleerd hebt')
        close(run,d['id'],'model',note)
        chat_add(run,'nightshift',f'{label(d)} afgerond: {note}\n(Niet tevreden? Typ /heropen {label(d)} met wat er nog mist.)')
        return f'{label(d)} gemarkeerd als klaar en uit het feedbackgeheugen gehaald.'
    p=Path(run)/'feedback'/'receipts'/(d['id']+'.json');r=read(p,{})
    first=r.get('state')!='bezig';r.update(state='bezig',progress=note,progress_cycle=cycle,progress_step=step);save(p,r)
    if first or note:chat_add(run,'nightshift',f'Bezig met {label(d)}: {note or d["text"][:200]}')
    return f'{label(d)} staat op bezig.'

def session_closed(run, name):
    """A session closed. NightShift's own explanations belong to it and are closed; open owner wishes stay, marked as given during
    that session, so the model checks whether they still apply instead of redoing finished work (15 December: seven old items in every prompt)."""
    closed=[]
    for d in pending(run):
        if d.get('by'):
            close(run,d['id'],'nightshift','sessie afgerond: '+name);closed.append(label(d));continue
        receipt=d['receipt'] or {}
        if not receipt.get('during_session'):
            receipt['during_session']=name;save(Path(run)/'feedback'/'receipts'/(d['id']+'.json'),receipt)
    return closed

EXPLAINED_RE=re.compile(r'^- Test "(.+?)":',re.M)

def explained_tests(d):
    """Test names in an explanation NightShift wrote itself (testgap.stuck_feedback); empty for real owner wishes."""
    return set(EXPLAINED_RE.findall(str(d.get('text') or ''))) if d.get('by') else set()

def memory_text(run, parked=()):
    """Open owner wishes as persistent memory (shown each cycle until done, not re-sent every step).
    parked: test names of parked sessions. NightShift's own explanations that cover any of those tests stay out until that session's
    second attempt (15 December: the share-code explanation of parked session 3 kept steering session 5)."""
    parked=set(parked or ())
    rows=[d for d in pending(run) if not (parked and explained_tests(d)&parked)]  # a test that still fails gets a fresh explanation in this session
    if not rows:return ''
    out=['OWNER FEEDBACK MEMORY — open wishes from the owner. They stay here until you finish them; finished ones disappear.',
         'Work on them alongside the session. Report with {"action":"feedback","id":"F2","status":"working","note":"what you are doing"} and, once changed AND verified, {"action":"feedback","id":"F2","status":"done","note":"what changed + evidence"}.']
    out[-1]+=(' If a wish cannot be carried out without breaking a criterion of this session or a locked test, change nothing for it: report it once with status "working" and a note that starts with "Botst met" and names that criterion, then continue with the session.')
    rows=sorted(rows,key=lambda d:PRIORITIES.index(priority_of(d)))  # critical first
    for d in rows:
        extra=(' [afbeelding: view feedback:'+label(d)+']' if d.get('images') else '')
        prog=(d.get('receipt') or {}).get('progress')
        tag={'kritiek':' [CRITICAL — do this first]','info':' [for information; act only if relevant]'}.get(priority_of(d),'')
        if d.get('by'):tag+=f' [explanation by {d["by"]}, not a new wish]'
        if (d.get('receipt') or {}).get('during_session'):tag+=f' [given during the finished session "{d["receipt"]["during_session"]}": check whether it still applies; if it is done, report it done]'
        out.append(f'- {label(d)}{tag} ({status_of(d)}): {d["text"][:1200]}{extra}'+(f'\n    your last progress note: {prog[:300]}' if prog else '')+
                   ((f'\n    owner reopened: {d["receipt"].get("reopen_note","")[:300]}') if (d.get('receipt') or {}).get('state')=='heropend' else ''))
    return '\n'.join(out)

# ---------- chat log ----------
def chat_path(run):return Path(run)/'feedback'/'chat.jsonl'

def chat_add(run, role, text, **extra):
    p=chat_path(run);p.parent.mkdir(parents=True,exist_ok=True)
    row={'t':datetime.now().astimezone().isoformat(timespec='seconds'),'role':role,'text':str(text)[:6000],**extra}
    with p.open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n')
    return row

def chat(run, limit=300):
    try:lines=chat_path(run).read_text(encoding='utf-8').splitlines()[-limit:]
    except OSError:return []
    out=[]
    for line in lines:
        try:out.append(json.loads(line))
        except ValueError:pass
    return out

def pending(run):return [x for x in items(run) if not x['closed']]

def deliver(run, cycle, step):
    """New (never offered) feedback for this step. Older open items live in the feedback memory of the cycle prompt."""
    rows=[d for d in pending(run) if not (d['receipt'] or {}).get('first_offered') or (d['receipt'] or {}).get('state')=='heropend' and not (d['receipt'] or {}).get('reoffered')]
    if step>1:rows=[d for d in rows if priority_of(d)!='info']  # info never interrupts a cycle: it is offered at the next cycle start
    for d in rows:
        receipt=d['receipt']
        receipt.setdefault('first_offered',datetime.now().astimezone().isoformat())
        receipt.update(cycle=cycle,step=step,status='Aangeboden aan model — nog niet bevestigd opgelost')
        if not receipt.get('chat_received'):
            receipt['chat_received']=True;chat_add(run,'nightshift',f'{label(d)} ontvangen in cyclus {cycle}, stap {step}. Hij staat in mijn feedbackgeheugen tot hij af is.')
        if receipt.get('state')=='heropend':receipt['reoffered']=True
        elif not receipt.get('state'):receipt['state']='aangeboden'
        save(Path(run)/'feedback'/'receipts'/(d['id']+'.json'),receipt)
    text='\n'.join(label(d)+(' (CRITICAL)' if priority_of(d)=='kritiek' else '')+': '+d['text'] for d in rows)
    return [d['id'] for d in rows],text

def critical_waiting(run):
    """Critical feedback that arrived during this cycle and was never offered: the cycle should end after the current action.
    Marked once (cycle_break) so one message ends at most one cycle."""
    out=[]
    for d in pending(run):
        r=d['receipt'] or {}
        if priority_of(d)=='kritiek' and not r.get('first_offered') and not r.get('cycle_break'):
            r['cycle_break']=datetime.now().astimezone().isoformat();save(Path(run)/'feedback'/'receipts'/(d['id']+'.json'),r);out.append(label(d))
    return out

def image_payloads(run, ids):
    """Return validated base64 attachments for open feedback, plus readable status notes."""
    root=Path(run).resolve();payloads=[];notes=[]
    for key in ids:
        row=read(root/'feedback'/'inbox'/(key+'.json'),{})
        for item in row.get('images') or []:
            path=(root/str(item.get('path') or '')).resolve()
            if root not in path.parents or not path.is_file() or not _valid_image(path):
                notes.append(f'{item.get("name") or "Afbeelding"}: ontbreekt, ongeldig of groter dan 10 MiB; niet meegestuurd.')
                continue
            name=f'feedback:{label(row)}'  # the name it can be opened with again (`view feedback:F1`), not the name of the upload
            payloads.append({'name':name,'data':base64.b64encode(path.read_bytes()).decode('ascii')})
            notes.append(f'{name}: afbeelding bijgevoegd; later opnieuw te bekijken met view {name}.')
    return payloads,notes

def record(run, ids, cycle, step, action, result):
    for key in ids:
        p=Path(run)/'feedback'/'receipts'/(key+'.json');d=read(p,{})
        history=d.get('history',[])
        history.append({'cycle':cycle,'step':step,'action':action.get('action'),'path':action.get('path'),
                        'explanation':str(action.get('reasoning') or action.get('note') or '')[:2000],'result':str(result)[:2000]})
        d['history']=history[-30:];save(p,d)

def qa_record(run, cycle, qa):
    for row in pending(run):
        if not row['receipt']:continue
        d=row['receipt'];d['latest_check']={'cycle':cycle,'ok':qa.get('ok'),'errors':qa.get('errors'),
            'artifacts':qa.get('artifacts'),'screenshots':qa.get('screenshots')}
        save(Path(run)/'feedback'/'receipts'/(row['id']+'.json'),d)

class FeedbackTab:
    def __init__(self,parent,get_run):
        import tkinter as tk
        from tkinter import ttk,messagebox
        self.get_run=get_run;self.run=None;self.rows=[];self.last=None;self.image_path=None
        self.label=ttk.Label(parent,text='Selecteer een run in Night Shift.');self.label.pack(anchor='w',padx=12,pady=8)
        ttk.Label(parent,text='Beschrijf wat ontbreekt, waar je het ziet en wat behouden moet blijven. Een actieve opdracht wordt niet halverwege afgebroken.',wraplength=900).pack(anchor='w',padx=12)
        self.input=tk.Text(parent,height=4,wrap='word',bg='#19233a',fg='#f1f3fc',insertbackground='#f1f3fc',relief='flat',padx=10,pady=8);self.input.pack(fill='x',padx=12,pady=8)
        buttons=ttk.Frame(parent);buttons.pack(fill='x',padx=12)
        self.image_label=ttk.Label(buttons,text='Geen afbeelding gekozen')
        def choose_image():
            from tkinter import filedialog
            path=filedialog.askopenfilename(parent=parent,title='Kies een feedbackafbeelding',filetypes=[('Afbeeldingen','*.png *.jpg *.jpeg')])
            if path:
                self.image_path=path;self.image_label.configure(text=Path(path).name)
        def clear_image():
            self.image_path=None;self.image_label.configure(text='Geen afbeelding gekozen')
        ttk.Button(buttons,text='Afbeelding toevoegen…',command=choose_image).pack(side='left')
        ttk.Button(buttons,text='Verwijderen',command=clear_image).pack(side='left',padx=(4,8))
        self.image_label.pack(side='left',padx=4)
        def send():
            try:
                run=get_run()
                if not run:raise ValueError('Selecteer eerst de bedoelde run in Night Shift.')
                submit(run,self.input.get('1.0','end'),self.image_path);self.input.delete('1.0','end');clear_image();self.last=None
            except (OSError,ValueError) as e:messagebox.showerror('Feedback',str(e))
        ttk.Button(buttons,text='Feedback verzenden',command=send).pack(side='left')
        def resolve():
            selected=self.list.curselection()
            if selected and self.run:
                row=self.rows[selected[0]]
                try:save(Path(self.run)/'feedback'/'closed'/(row['id']+'.json'),{'confirmed_by':'owner'});self.last=None
                except OSError as e:messagebox.showerror('Feedback',str(e))
        ttk.Button(buttons,text='Zelf bevestigd: opgelost',command=resolve).pack(side='left',padx=8)
        self.list=tk.Listbox(parent,height=6,bg='#19233a',fg='#f1f3fc',selectbackground='#4055a1',relief='flat');self.list.pack(fill='x',padx=12,pady=8)
        self.detail=tk.Text(parent,height=14,wrap='word',state='disabled',bg='#101728',fg='#f1f3fc',relief='flat',padx=10,pady=8);self.detail.pack(fill='both',expand=True,padx=12,pady=8)
        self.list.bind('<<ListboxSelect>>',lambda e:self.show())
        self.parent=parent;self.refresh()
    def show(self):
        sel=self.list.curselection()
        if not sel:return
        d=self.rows[sel[0]]
        text=d['text']+'\n\n'+('Door jou bevestigd opgelost.' if d['closed'] else d['receipt'].get('status','Wacht op de volgende modelstap.'))
        if d.get('images'):text+='\n\nBijgevoegde afbeelding(en): '+', '.join(x.get('name') or Path(x.get('path','')).name for x in d['images'])
        receipt=d['receipt']
        text+='\n\nEerst aangeboden: '+str(receipt.get('first_offered','nog niet'))
        text+='\n\nActies na aanbieden (geen automatische bevestiging van een oplossing):\n'
        for action in receipt.get('history',[]):
            text+=f'\nRonde {action["cycle"]} · stap {action["step"]} · {action["action"]} {action.get("path") or ""}\n'
            text+='Toelichting model: '+action['explanation']+'\nResultaat: '+action['result']+'\n'
        check=receipt.get('latest_check')
        if check:
            text+='\nLaatste controle · ronde '+str(check['cycle'])+': '+('geslaagd' if check['ok'] else 'niet geslaagd')
            text+='\nBewijsmap: '+str(check.get('artifacts'))+'\nScreenshots: '+', '.join(check.get('screenshots') or [])
            text+='\n'+'\n'.join(check.get('errors') or [])
        self.detail.configure(state='normal');self.detail.delete('1.0','end');self.detail.insert('end',text);self.detail.configure(state='disabled')
    def refresh(self):
        if not self.parent.winfo_exists():return
        run=self.get_run();rows=items(run);signature=(str(run),json.dumps(rows,sort_keys=True))
        if signature!=self.last:
            selected=self.list.curselection();index=selected[0] if selected and run==self.run else 0
            self.run=run;self.rows=rows;self.last=signature
            self.label.configure(text='Feedback voor run: '+(str(run) if run else 'geen run geselecteerd'))
            self.list.delete(0,'end')
            for d in rows:self.list.insert('end',('Opgelost' if d['closed'] else 'Aangeboden' if d['receipt'] else 'Wachtend')+' · '+d['text'][:110])
            self.detail.configure(state='normal');self.detail.delete('1.0','end');self.detail.configure(state='disabled')
            if rows:self.list.selection_set(min(index,len(rows)-1));self.show()
        self.parent.after(2000,self.refresh)
