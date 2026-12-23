import { useEffect, useState } from 'react';
import { get } from './api';
import type { RunSummary } from './types';

export const projectKey = (r:RunSummary) =>
  (r.project || r.workdir || '').replace(/[\\/]+/g,'/').replace(/\/$/,'').toLowerCase() || 'unknown:'+r.id;

export function projectLabel(r:RunSummary, full=false) {
  if (r.project) return full ? r.project : r.project.split(/[\\/]/).filter(Boolean).pop() || r.project;
  return r.source_host || r.idea || r.first_session || r.session?.name || 'Project zonder map';
}

// Services already running during a desktop update may only expose the session definitions.
export function useProjectLabels(runs:RunSummary[]) {
  const [labels,setLabels]=useState<Record<string,Partial<RunSummary>>>({});
  const missing=runs.filter(r=>!r.project && r.first_session===undefined && !labels[r.id]).map(r=>r.id).join(',');
  useEffect(()=>{
    if(!missing)return;
    let current=true;
    async function resolve() {
      const result:Record<string,Partial<RunSummary>>={};
      for(const id of missing.split(',')) {
        if(!current)return;
        try {
          const {defs}=await get<{defs:{name:string;goal?:string;criteria?:string[]}[]}>('/v2/runs/'+id+'/sessions');
          const first=defs[0];
          const text=[first?.goal,...(first?.criteria ?? [])].join(' ');
          const url=text.match(/https:\/\/\S+/i)?.[0];
          result[id]={first_session:first?.name};
          if(url && /websiteanalyse\.md|openbare (?:start)?pagina/i.test(text+' '+first?.name))
            result[id].source_host=new URL(url).hostname.replace(/\.$/,'');
        } catch { result[id] ??= {}; }
      }
      if(current)setLabels(old=>({...old,...result}));
    }
    void resolve();
    return ()=>{current=false;};
  },[missing]);
  return runs.map(r=>r.first_session===undefined && labels[r.id] ? {...r,...labels[r.id]} : r);
}

export type Landing = 'overview'|'manage'|'quality';
interface ProjectOptions {name:string;tab:Landing}
const optionsKey='nightshift.projectOptions.v1';
const storageKey='nightshift.runLibrary.v1';
export function useRunLibrary(active?:string|null) {
  const [options,setOptions]=useState<Record<string,ProjectOptions>>(()=>{
    try{return JSON.parse(localStorage.getItem(optionsKey) || '{}') || {};}catch{return {};}
  });
  function configure(key:string,value:ProjectOptions) {
    const next={...options,[key]:value};
    try{localStorage.setItem(optionsKey,JSON.stringify(next));}
    catch{alert('De projectinstellingen konden niet worden bewaard.');return false;}
    setOptions(next);return true;
  }
  const [prefs,setPrefs]=useState(()=>{
    const read=(key:string):string[]=>{
      try {
        const ids=JSON.parse(localStorage.getItem(storageKey) || '{}')[key];
        if(Array.isArray(ids)) return ids.filter(id=>typeof id==='string');
      } catch { /* local storage unavailable */ }
      return [];
    };
    return {projects:read('projects'),pins:read('pins'),archive:read('archive')};
  });
  const archived=(r:RunSummary)=>r.id!==active && prefs.archive.includes(r.id);
  function change(key:keyof typeof prefs, ids:string[], enable:boolean) {
    const next={...prefs,[key]:enable?[...new Set([...prefs[key],...ids])]:prefs[key].filter(id=>!ids.includes(id))};
    try { localStorage.setItem(storageKey,JSON.stringify(next)); }
    catch { alert('Deze keuze kan niet lokaal worden bewaard.');return; }
    setPrefs(next);
  }
  return {...prefs,archived,change,options,configure};
}
export type RunLibrary = ReturnType<typeof useRunLibrary>;
