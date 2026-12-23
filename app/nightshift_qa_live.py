"""Bounded read-only view of QA activity. Never interpret progress as verification."""
import json
import re
from pathlib import Path


def _file(run, rel):
    p = run / rel
    try:
        if p.is_file() and p.resolve().is_relative_to(run):
            return p
    except (OSError, RuntimeError):
        pass
    return None


def _read(run, rel):
    try:
        f = _file(run, rel)
        if f and f.stat().st_size <= 2_000_000:
            data = json.loads(f.read_text('utf-8'))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _log(run):
    p = _file(run, 'nightshift.log')
    if not p:
        return []
    try:
        with p.open('rb') as f:
            start = max(0, f.seek(0, 2) - 48000)
            f.seek(start)
            lines = f.read(48000).decode('utf-8','replace').splitlines()[int(start>0):]
    except OSError:
        return []
    # Hide the entire line on possible credentials, including headers or URL parameters.
    secret = re.compile(r'authorization|bearer\s|cookie|github_pat_|gh[pousr]_|sk-[\w-]{12,}|(?:token|secret|password|api[_-]?key|wachtwoord)["\s]*[:=]|https?://\S*[?@]', re.I)
    return ['[Gevoelige regel verborgen]' if secret.search(line) else line[:1000] for line in lines[-250:]]


def snapshot(folder, include_log=False):
    run = Path(folder).resolve()
    state = _read(run, 'state.json')
    result = {'status':state.get('status'), 'phase':state.get('phase'), 'cycle':state.get('cycle')}
    if include_log:
        result['lines'] = _log(run)
    stage = state.get('qa_stage')
    cycle = state.get('cycle')
    if not stage and type(cycle) is int and cycle >= 0:
        stage = f'{cycle:03d}'
    if not isinstance(stage,str) or not re.fullmatch(r'(?:preview-)?\d{3,8}(?:-[a-f0-9]{8})?', stage):
        return result
    root = Path('qa-runs') / stage / 'output'
    raw = _read(run, root / 'qa-live.json')
    if not raw:
        if include_log:
            result.update(legacy_progress(run, root))
        return result
    if include_log and isinstance(raw.get('activities'),list):
        recent = []
        for e in raw['activities'][-40:]:
            if isinstance(e,dict) and all(isinstance(e.get(k),str) for k in ('at','step','size','route')):
                recent.append(f"[{e['at'][:24]}] {e['route'][:200]} · {e['size'][:32]} · {e['step'][:80]}")
        result['activities'] = recent
    info = {k:raw[k][:240] for k in ('started','at','step','route','size') if isinstance(raw.get(k),str)}
    for k in ('done','total','width','height','errors'):
        if type(raw.get(k)) is int and 0 <= raw[k] <= 100000:
            info[k] = raw[k]
    if 'route' in info: info['route'] = re.split(r'[?#]',info['route'])[0]
    info.update(level=state.get('qa_level'), crawl=raw.get('crawl') is True)
    shot = raw.get('shot')
    if isinstance(shot,str) and re.fullmatch(r'(?:scroll/)?[\w.-]+\.png', shot):
        rel = root / 'screenshots' / shot
        f = _file(run,rel)
        try:
            if f and 0 < (stat:=f.stat()).st_size <= 25*1024**2:
                info.update(shot=rel.as_posix(), shotAt=int(stat.st_mtime*1000))
        except OSError:
            pass
    result['qa'] = info
    result['checking'] = (state.get('status')=='RUNNING' and
        bool(re.fullmatch(r'Cycle \d+ (?:server|browser) QA', str(state.get('message'))))
        and not _file(run,root / 'qa.json'))
    return result


def legacy_progress(run, root):
    """Previous workers wrote a checkpoint after the last screen size of a page."""
    from datetime import datetime, timezone
    partial = root / 'qa-partial.json'
    report = _read(run,partial)
    rows = report.get('routes')
    spec = _read(run,root.parent / 'routes.json')
    sizes = spec.get('viewports')
    if not (isinstance(rows,list) and rows and isinstance(sizes,list) and sizes and report.get('started')):
        return {}
    try:
        paths = list(dict.fromkeys([*spec.get('routes',[]),*[r['route'] for r in rows]]))
        last = rows[-1]
        stamp = (run / partial).stat().st_mtime
        info = dict(approximate=True, step='Tussenstand', started=report['started'], route=last['route'],
                    size=last['viewport'], done=len(rows), total=max(len(rows),len(paths)*len(sizes)),
                    crawl=bool(spec.get('crawl')), errors=len(report.get('errors') or []))
        recent = []
        for sub in ('screenshots','screenshots/scroll'):
            directory = run/root/sub
            if not directory.resolve().is_relative_to(run): continue
            for i,f in enumerate(directory.glob('*.png')):
                if i>=600: break
                if _file(run,f.relative_to(run)) and re.fullmatch(r'[\w.-]+\.png',f.name) and 0<f.stat().st_size<=25*1024**2:
                    recent.append((f.stat().st_mtime,f))
        if recent:
            when,f=max(recent)
            info.update(shot=f.relative_to(run).as_posix(),shotAt=int(when*1000))
            if when>stamp:
                m=re.match(r'(\d+)-',f.name)
                view=next((v for v in sizes if re.search('-'+re.escape(v[2])+r'(?:-\d+)?\.png$',f.name)),None)
                if view and m:
                    n=int(m[1])
                    info.update(size=view[2],route=paths[n-1] if 1<=n<=len(paths) else f'Pagina {n}')
                    stamp=when
        info['at']=datetime.fromtimestamp(stamp,timezone.utc).isoformat()
        info['route']=re.split(r'[?#]',str(info['route']))[0][:240]
        for width,height,name in sizes:
            if name==info['size']: info.update(width=width,height=height)
        return {'qa':info,'checking':False}
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,RuntimeError):
        return {}
