import type { RunEvent } from './types';

interface Activity {
  name?: string; start?: string; end?: RunEvent; paths: string[]; actions: RunEvent[]; calls: RunEvent[];
}

export function indexCycles(events: RunEvent[]) {
  const history = new Map<number,Activity>();
  let version = 0;
  for (const e of events) {
    if (e.cycle == null) continue;
    const item: Activity = history.get(e.cycle) ?? {paths:[],actions:[],calls:[]};
    if (e.type==='cycle_start') {
      item.name = String(e.session_name || '');
      item.start = e.t;
    } else if (e.type==='cycle') {
      item.end = e;
      const paths = (e.diff as {paths?:string[]})?.paths;
      item.paths = Array.isArray(paths) ? paths : [];
    } else if (e.type==='action') item.actions.push(e);
    else if (e.type==='mcp') item.calls.push(e);
    if (e.type!=='action' && e.type!=='mcp') version=e._line;
    history.set(e.cycle,item);
  }
  return {history,version};
}

export function activityText(n:number,item?:Activity) {
  if (n===0) return 'Nulmeting vóór de eerste wijziging';
  if (!item) return 'Geen activiteiten vastgelegd';
  if (item.paths.length) return item.paths[0]+(item.paths.length>1?' · +'+(item.paths.length-1)+' andere':'');
  if (item.end?.changed===false) return 'Geen bestanden gewijzigd';
  if (item.end?.changed===true) return 'Bestanden gewijzigd';
  const last = item.actions.at(-1);
  return last ? [last.action,last.path,last.ok===false?'mislukt':''].filter(Boolean).join(' ') : 'Geen wijzigingsgegevens';
}

