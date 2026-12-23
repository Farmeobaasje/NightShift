"""Run a Qt Quick probe in a separate, offline Docker sandbox. Never a guest receipt."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def entrypoint(session, profile):
    from nightshift_sessions import session_criteria
    options = (profile.get('qa') or {}).get('qml') or {}
    files = [c['path'] for c in session_criteria(session)
             if c['type']=='file' and c['path'].lower().endswith('.qml')]
    if not files and not options:
        return None
    entry = options.get('entry') or (files[0] if len(files)==1 else None)
    if not entry or not isinstance(entry, str) or not entry.lower().endswith('.qml'):
        raise ValueError('Kies één QML-hoofdbestand met qa.qml.entry.')
    targets = options.get('targets') or []
    if not isinstance(targets,list) or not all(isinstance(t,str) and 0<len(t)<=128 for t in targets):
        raise ValueError('Gebruik objectnamen voor qa.qml.targets.')
    return entry, targets


def fetch_image(downloads):
    recipe = (HERE/'qml-probe.Dockerfile').read_bytes().replace(b'\r\n',b'\n')
    image = 'nightshift-qml:' + digest(recipe)[:16]
    inspect = ['docker','image','inspect','--format','{{.Id}}',image]
    result = subprocess.run(inspect, capture_output=True, timeout=15)
    if result.returncode:
        if not downloads:
            raise ValueError('Qt-testomgeving ontbreekt en downloads staan uit.')
        subprocess.run(['docker','build','-t',image,'-'],input=recipe, capture_output=True, timeout=420,check=True)
        result = subprocess.run(inspect, capture_output=True, timeout=15,check=True)
    return result.stdout.decode().strip()


def validate(trace, images, entry_hash, targets):
    if (trace['sha256'] != entry_hash or trace['loaded'] is not True or trace['closed'] is not True
            or not trace['steps'] or targets and targets != [s['target'] for s in trace['steps']]):
        raise ValueError('Onvolledige laad-, bedienings- of afsluitcontrole.')
    for key, name in [('initial','before'),('final','after')]:
        data = images[name]
        if (not data.startswith(b'\x89PNG\r\n\x1a\n') or digest(data)!=trace[key]
                or int.from_bytes(data[16:20],'big') != trace['width']
                or int.from_bytes(data[20:24],'big') != trace['height']):
            raise ValueError('Beeld komt niet overeen met de Qt-meting.')
    last = trace['initial']
    changes = 0
    for step in trace['steps']:
        if (step['before'] != last or step['frames'][-1]['sha256'] != step['after']
                or not 0 <= step['x'] < trace['width'] or not 0 <= step['y'] < trace['height']):
            raise ValueError('Onderbroken meetreeks.')
        last = step['after']
        changed = last != step['before']
        if step['changed'] is not changed:
            raise ValueError('Ongeldige toestandswisseling.')
        changes += int(changed)
    if not changes or last != trace['final']:
        raise ValueError('Geen bevestigde schermwisseling.')


def run(worker, session, cycle):
    from nightshift import reparse
    choice = entrypoint(session,worker.profile)
    if not choice:
        return None
    entry, targets = choice
    root = worker.candidate.resolve()
    # Only declarative Qt sources and image assets are copied. No plugins or host paths.
    if any(c in entry for c in ':\\') or Path(entry).is_absolute() or '..' in Path(entry).parts:
        raise ValueError('Ongeldig QML-pad')
    src = root/entry
    if not src.is_file() or src.resolve()!=src or not src.is_relative_to(root):
        raise ValueError('QML-hoofdbestand ontbreekt of verwijst buiten de werkmap.')
    image = fetch_image(worker.cfg.get('allow_downloads') is True)
    name = 'nightshift-qt-'+uuid.uuid4().hex
    started = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp).resolve()
        total = 0
        for path in src.parent.rglob('*'):
            rel = path.relative_to(src.parent)
            if (any(p.startswith('.') or p in ('node_modules','evidence','bewijs') for p in rel.parts)
                    or path.suffix.lower() not in {'.qml','.js','.mjs','.png','.jpg','.jpeg','.svg','.webp','.gif'}
                    or not path.is_file() or reparse(path) or path.resolve()!=path):
                continue
            total += path.stat().st_size
            if total > 64*1024**2:
                raise ValueError('Qt-bronmap is groter dan 64 MiB')
            dest = temp/rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(path.read_bytes())
        definition = digest((temp/src.name).read_bytes())
        opts = json.dumps(dict(entry='/input/'+src.name, targets=targets))
        args = ['docker','run','--rm','--pull','never','--name',name,'--init','--network','none',
                '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges',
                '--memory','768m','--pids-limit','96','--cpus','2','--tmpfs','/tmp:rw,noexec,nosuid,size=96m',
                '--mount',f'type=bind,source={temp},target=/input,readonly',
                '--mount',f'type=bind,source={HERE/"qml_probe.py"},target=/probe.py,readonly',image,opts]
        try:
            result = subprocess.run(args,capture_output=True,timeout=40)
        finally:
            subprocess.run(['docker','rm','-f',name],capture_output=True,timeout=15)
        if result.returncode:
            raise ValueError(result.stderr.decode('utf8','replace')[-600:])
        trace = json.loads(result.stdout)
        images = {k:base64.b64decode(trace.pop(k),validate=True) for k in ('before','after')}
        validate(trace,images,definition,targets)
        if digest(src.read_bytes()) != definition:
            raise ValueError('Hoofdbestand gewijzigd tijdens de meting')
    trace.update(entry=entry, origin='qt-docker', cycle=cycle, started=started, image=image,
                 finished=datetime.now(timezone.utc).isoformat(), process_exit=result.returncode)
    return trace,images


def check(worker, session, cycle, stage):
    from nightshift import atomic_json
    try:
        if not entrypoint(session,worker.profile):
            return None
        worker.update(message='QML laden, bediening meten en Qt afsluiten in Docker')
        trace, images = run(worker,session,cycle)
        for key,data in images.items():
            (stage/('qt-'+key+'.png')).write_bytes(data)
        trace['ok'] = True
        worker.log(f"Qt {trace['qt']} in Docker: {len(trace['steps'])} klikken, "
                   f"{sum(x['changed'] for x in trace['steps'])} schermwisselingen, venster en proces afgesloten.")
    except (ValueError,TypeError,OSError,KeyError,IndexError,subprocess.SubprocessError) as error:
        trace = dict(ok=False,origin='qt-docker',cycle=cycle,error=str(error)[:600])
        worker.log('Qt-proef mislukt: '+trace['error'])
    atomic_json(stage/'qt-trace.json',trace)
    worker.event('qml_probe',cycle=cycle,ok=trace['ok'],origin=trace['origin'],
                 entry=trace.get('entry'),error=trace.get('error'))
    return trace


def view(run):
    run = Path(run).resolve()
    for path in sorted((run/'qa-runs').glob('*/qt-trace.json'),
                       key=lambda p:int(p.parent.name) if p.parent.name.isdigit() else -1, reverse=True):
        if not path.parent.name.isdigit() or path.resolve()!=path:
            continue
        data = json.loads(path.read_bytes())
        if data.get('ok'):
            for key, name in [('initial','before'),('final','after')]:
                img = path.parent/('qt-'+name+'.png')
                if img.resolve()!=img or not img.is_file() or img.stat().st_size>8*1024**2:
                    return {'ok':False,'error':'Opname ontbreekt of is te groot.'}
                content=img.read_bytes()
                if digest(content)!=data[key]:
                    return {'ok':False,'error':'Qt-opname gewijzigd.'}
                data[name] = base64.b64encode(content).decode()
        return data
    return {}
