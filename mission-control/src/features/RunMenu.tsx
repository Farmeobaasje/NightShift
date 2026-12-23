import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { post } from '../lib/api';
import type { Landing, RunLibrary } from '../lib/runLibrary';
import { Modal } from './form';

export interface MenuTarget { all?:boolean; x:number; y:number; folder?:string; title:string; ids:string[]; archive:boolean }
export function RunMenu({target,library,active,close,deleted}:{
  target:MenuTarget;library:RunLibrary;active:string|null;close:()=>void;deleted:(ids:string[])=>void
}) {
  const menu=useRef<HTMLDivElement>(null);
  const [confirming,confirm]=useState(!!target.all);
  const [error,setError]=useState('');
  const [doneIds,setDoneIds]=useState<string[]>([]);
  const [busy,setBusy]=useState(false);
  const {folder,title,ids,archive}=target;
  const [settings,edit]=useState(false);
  const [name,setName]=useState(library.options[folder || '']?.name || '');
  const [tab,setTab]=useState<Landing>(library.options[folder || '']?.tab || 'overview');
  const pinKey=folder?'projects':'pins';
  const id=folder || ids[0];
  const pinned=library[pinKey].includes(id);
  const locked=!!active && ids.includes(active);
  const label=folder?'Project':'Run';
  useLayoutEffect(()=>{
    const node=menu.current;
    if(!node)return;
    node.style.left=Math.max(6,Math.min(target.x,innerWidth-node.offsetWidth-8))+'px';
    node.style.top=Math.max(6,Math.min(target.y,innerHeight-node.offsetHeight-8))+'px';
    node.querySelector('button')?.focus({preventScroll:true});
  },[target]);
  useEffect(()=>{
    const outside=(e:Event)=>{if(!settings && !confirming && !menu.current?.contains(e.target as Node))close();};
    const key=(e:KeyboardEvent)=>{if(e.key==='Escape' && !busy)close();};
    document.addEventListener('pointerdown',outside,true);
    document.addEventListener('keydown',key);
    window.addEventListener('resize',outside);
    return ()=>{
      document.removeEventListener('pointerdown',outside,true);
      document.removeEventListener('keydown',key);
      window.removeEventListener('resize',outside);
    };
  },[close,confirming,busy,settings]);
  async function remove() {
    if(locked || busy)return;
    setBusy(true);
    const done:string[]=[];
    setError('');
    const failed:string[]=[];
    for(const run of ids.filter(v=>!doneIds.includes(v))) {
      try {
        await post('/v2/runs/'+encodeURIComponent(run)+'/delete',{});
        done.push(run);
        setDoneIds(prev=>prev.concat(run));
      } catch(e) {failed.push(run+' · '+(e instanceof Error?e.message:String(e)));}
    }
    if(done.length)deleted(done);
    setBusy(false);
    if(failed.length)setError(failed.length+' niet verwijderd. '+failed.slice(0,3).join(' · '));
    else close();
  }
  if(settings && folder)return createPortal(<Modal title="Projectinstellingen" onClose={close}>
    <div className="muted" style={{overflowWrap:'anywhere'}}>{title}</div>
    <label className="stack">Weergavenaam<input autoFocus value={name} maxLength={90} placeholder="Mapnaam gebruiken" onChange={e=>setName(e.target.value)}/></label>
    <label className="stack">Open dit project op<select value={tab} onChange={e=>setTab(e.target.value as Landing)}>
      <option value="overview">Overzicht</option><option value="manage">Sessies & beheer</option><option value="quality">Resultaten</option>
    </select></label>
    <small className="muted">Deze voorkeuren gelden lokaal voor alle runs in deze map. De map op schijf blijft ongewijzigd.</small>
    <div className="row-in wrap"><button className="btn ghost" onClick={()=>{setName('');setTab('overview');}}>Standaardwaarden</button>
      <span className="spacer"/><button className="btn" onClick={close}>Annuleren</button>
      <button className="btn primary" onClick={()=>{if(library.configure(folder,{name:name.trim(),tab}))close();}}>Opslaan</button></div>
  </Modal>,document.body);
  return createPortal(confirming ?
    <Modal title="Verwijderen bevestigen" onClose={()=>{if(!busy)close();}}>
      <strong>{title}</strong>
      {target.all && <div className="banner warn">Alle projecten, ook buiten de huidige filters en het zichtbare overzicht. Inclusief vastgezette en gearchiveerde runs. De actieve run en wachtrij blijven behouden.</div>}
      <div>De volgende {ids.length===1?'run verhuist':'runs verhuizen'} naar DeletedRuns, inclusief eventuele werkkopieën. De externe projectmap blijft behouden.</div>
      {error && <div role="alert" className="banner warn">{error}</div>}
      <ul className="rb-delete-list">{ids.filter(v=>!doneIds.includes(v)).map(run=><li key={run}>{run}</li>)}</ul>
      {locked && <div role="alert">Stop eerst de actieve run.</div>}
      <div className="row-in wrap"><span className="spacer"/>
        <button autoFocus className="btn" disabled={busy} onClick={close}>Annuleren</button>
        <button className="btn danger" disabled={busy || locked} onClick={remove}>{busy?'Verplaatst · '+doneIds.length+'/'+ids.length:error?'Opnieuw proberen':ids.length===1?'Run verwijderen':ids.length+' runs verwijderen'}</button>
      </div>
    </Modal> :
    <div className="rb-menu" role="group" aria-label="Runacties" ref={menu} onContextMenu={e=>e.preventDefault()}>
      <strong>{title}</strong>
      {folder && <small>{ids.length} {archive?'gearchiveerde':'zichtbare'} {ids.length===1?'run':'runs'}</small>}
      {folder && <button onClick={()=>edit(true)}>Projectinstellingen…</button>}
      <button onClick={()=>{library.change(pinKey,[id],!pinned);close();}}>{label} {pinned?'losmaken':'vastzetten'}</button>
      <button disabled={locked} onClick={()=>{library.change('archive',ids,!archive);close();}}>
        {folder?'Zichtbare runs':'Run'} {archive?'terugzetten':'archiveren'}
      </button>
      <button className="remove" disabled={locked} onClick={()=>confirm(true)}>{folder?'Zichtbare runs':'Run'} verwijderen…</button>
      {locked && <small>Stop de actieve run om te archiveren of verwijderen.</small>}
    </div>,document.body);
}
