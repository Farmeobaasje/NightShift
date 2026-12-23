import { useEffect, useRef, useState } from 'react';
import { get, post } from '../lib/api';
import type { Job } from '../lib/ops';

/** Follow the service's background job. A job that was already running when the page opens is picked up again. */
export function useJob(kinds: string[], onDone: (j: Job) => void) {
  const [job, setJob] = useState<Job | null>(null);
  const done = useRef(onDone); done.current = onDone;
  const wanted = kinds.join(',');
  useEffect(() => { void get<{ jobs: Job[] }>('/v2/jobs').then((r) => setJob((cur) => cur ?? r.jobs.find((x) => x.state === 'running' && wanted.split(',').includes(x.kind)) ?? null)).catch(() => undefined); }, [wanted]);
  const id = job?.id; const running = job?.state === 'running';
  useEffect(() => {
    if (!id || !running) return;
    const t = setInterval(() => void get<{ jobs: Job[] }>('/v2/jobs').then((r) => {
      const j = r.jobs.find((x) => x.id === id);
      if (!j) return;
      setJob(j);
      if (j.state !== 'running') { clearInterval(t); done.current(j); }
    }).catch(() => undefined), 1000);
    return () => clearInterval(t);
  }, [id, running]);
  return { job, setJob, running };
}

export function JobBox({ job, title, onClose }: { job: Job; title: string; onClose: () => void }) {
  const [stopping, setStopping] = useState(false);
  const res = job.result as { message?: string; load_message?: string; load_check?: string; enabled?: boolean; status?: string; check?: { state: string; message: string } } | null | undefined;
  const text = job.state === 'running' ? job.progress || 'Bezig…' : job.state === 'failed' ? (job.error ?? 'Mislukt').replace(/^\w+(Error|Exception): /, '') : res?.message ?? res?.load_message ?? res?.check?.message ?? 'Klaar.';
  const tone = job.state === 'failed' ? 'critical' : job.state === 'running' ? 'info' : res?.enabled === false || res?.load_check === 'failed' || res?.status === 'paused' || (res?.check && res.check.state !== 'ok') ? 'warn' : 'ok';
  return (
    <div className={'banner jobbox ' + tone} role="status">
      <div className="grow"><b>{title}</b>{job.label && <span className="faint small"> {job.label}</span>}
        <div>{text}</div>
        {!!job.log?.length && <details open={job.state === 'failed'}><summary>Verslag ({job.log.length})</summary><pre className="joblog" data-tx>{job.log.join('\n')}</pre></details>}
      </div>
      {job.state === 'running' && job.cancellable && !job.progress.startsWith('Laadtest') && <button className="btn" disabled={stopping} onClick={() => { setStopping(true); void post('/v2/jobs/cancel', { id: job.id }).catch(() => setStopping(false)); }}>{stopping ? 'Pauzeren…' : 'Pauzeren'}</button>}
      {job.state !== 'running' && <button className="btn ghost" onClick={onClose}>Sluiten</button>}
    </div>
  );
}

export const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
