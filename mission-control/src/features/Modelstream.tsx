import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react';
import type { Live, LiveMsg } from '../lib/types';
import { fmtSeconds, whoLine } from './ui';

export type LiveSink = (m: LiveMsg) => void;

/** Live model output. New tokens are appended as text nodes: earlier output, the scroll position and any selection stay as they are. */
export function ModelstreamView({ live, register }: { live: Live | null; register: Dispatch<SetStateAction<LiveSink | null>> }) {
  const thinkRef = useRef<HTMLSpanElement>(null);
  const answerRef = useRef<HTMLSpanElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const [follow, setFollow] = useState(true);
  const followRef = useRef(follow);
  followRef.current = follow;

  const fill = (l: Live | null) => {
    if (thinkRef.current) thinkRef.current.textContent = l?.thinking ?? '';
    if (answerRef.current) answerRef.current.textContent = l?.content ?? '';
  };

  useEffect(() => {
    fill(live);  // initial content once; after this only deltas
    const sink: LiveSink = (m) => {
      if (m.kind === 'reset') fill(m.live);
      else {
        if (m.thinking && thinkRef.current) thinkRef.current.appendChild(document.createTextNode(m.thinking));
        if (m.content && answerRef.current) answerRef.current.appendChild(document.createTextNode(m.content));
      }
      if (followRef.current && boxRef.current) boxRef.current.scrollTop = boxRef.current.scrollHeight;
    };
    register(() => sink);
    return () => register(null);
  }, []);

  return (
    <div className="stack" style={{ gap: 'var(--gap)', height: '100%' }}>
      <div className="card">
        <div className="row wrap">
          <span className={'chip ' + (live?.active ? 'info' : 'idle')}>{live?.active ? (live.waiting_for_first_token ? 'wacht op eerste token' : 'streamt') : 'geen verzoek actief'}</span>
          <b>{whoLine(live)}</b>
          {live?.adaptive?.context ? <span className="muted">context {live.adaptive.context.toLocaleString('nl-NL')}</span> : null}
          <span className="spacer" style={{ flex: 1 }} />
          <span className="muted">{live?.chunks ?? 0} tokens · {live?.tps ?? '—'} tok/s · {fmtSeconds(live?.elapsed)}</span>
          <label className="row muted"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> volgen</label>
        </div>
        {live?.purpose && <div className="muted" style={{ marginTop: 6 }}>{live.purpose}</div>}
        {live?.adaptive?.reason && <div className="faint">Waarom dit model: {live.adaptive.reason}</div>}
      </div>
      <div ref={boxRef} className="stream" style={{ flex: 1, minHeight: 360, maxHeight: 'calc(100vh - 300px)' }}>
        <div className="faint">── DENKEN ──</div>
        <span ref={thinkRef} className="think" />
        <div className="faint" style={{ marginTop: 12 }}>── ANTWOORD ──</div>
        <span ref={answerRef} className="answer" />
      </div>
    </div>
  );
}
