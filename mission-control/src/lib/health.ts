import { useMemo, useState } from 'react';
import type { Finding, Health, Severity } from './types';

const levels: Severity[] = ['ok','info','warn','critical'];
function worst(items: Finding[]) {
  return items.reduce<Severity>((s,f) => levels.indexOf(f.severity) > levels.indexOf(s) ? f.severity : s, 'ok');
}
export function findingKey(f: Finding) {
  const first = f.evidence[0];
  return JSON.stringify([f.rule, f.area, f.severity, first?.event_id || first?.line || f.title]);
}
export function latest(f: Finding) {
  return f.latest ?? f.evidence.slice().sort((a,b) => (b.line ?? 0) - (a.line ?? 0) || (b.t ?? '').localeCompare(a.t ?? ''))[0];
}
export function recentFirst(a: Finding,b: Finding) {
  const x = latest(a), y = latest(b);
  return (y?.line ?? 0) - (x?.line ?? 0) || (y?.t ?? '').localeCompare(x?.t ?? '');
}
function readKeys(key: string): string[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(key) || '[]');
    return Array.isArray(parsed) ? parsed.filter(x => typeof x === 'string') : [];
  } catch { return []; }
}
export function useHealthFilters(run: string | null, raw: Health | null) {
  const key = 'nightshift.health.muted.v1.' + run;
  const [saved, setSaved] = useState<{key:string; keys:string[]; failed:boolean}>();
  const keys = useMemo(() => saved?.key === key ? saved.keys : readKeys(key),[key,saved]);
  function save(next: string[]) {
    let failed = false;
    try {
      if (next.length) localStorage.setItem(key,JSON.stringify(next));
      else localStorage.removeItem(key);
    } catch { failed = true; }
    setSaved({key,keys:next,failed});
  }
  const muted = (f: Finding) => keys.includes(findingKey(f)) || keys.includes('rule:'+f.rule);
  const source = raw?.run === run ? raw : null;
  const findings = source?.findings.filter(f => !muted(f)) ?? [];
  const hidden = source?.findings.filter(muted) ?? [];
  const overall = worst(findings);
  const summary = {ok:'Alle meldingen voor deze run zijn gedempt.',info:'Er zijn opmerkingen.',warn:'Er zijn aandachtspunten.',critical:'Ingrijpen nodig.'};
  const health = !source || !hidden.length ? source : {
    ...source, findings, overall, summary: summary[overall],
    areas: Object.fromEntries(Object.entries(source.areas).map(([id,a]) => {
      const group = findings.filter(f => f.area === id);
      return [id,{...a,status:worst(group),findings:group.length}];
    })),
  };
  return {health, hidden, keys, failed: saved?.key === key && saved.failed,
    mute: (id:string) => save([...new Set([...keys,id])]),
    restore: (id:string) => save(keys.filter(k => k !== id)),
    clear: () => save([])};
}
export type HealthFilters = ReturnType<typeof useHealthFilters>;
