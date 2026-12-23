"""Controller-owned visual evidence, preserved outside the editable project."""
import json, shutil
from pathlib import Path

def capture(run, name, qa):
    folder = Path(run) / 'visual-evidence' / name
    source = Path(qa.get('artifacts') or '') / 'screenshots'
    entries = []
    for e in qa.get('routes') or []:
        filename = e.get('screenshot', '')
        if not filename or Path(filename).name != filename: continue
        p = source / filename
        if not p.is_file() or p.is_symlink(): continue
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, folder / filename)
        entries.append({'route': e.get('route'), 'viewport': e.get('viewport'), 'file': filename})
    if entries:
        (folder / 'manifest.json').write_text(json.dumps(entries), encoding='utf-8')
    return entries

def reference(run, route, viewport, name='prototype'):
    folder = Path(run) / 'visual-evidence' / name
    try: entries = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError): return None
    for e in entries:
        if e['route'] == route and e['viewport'] == viewport and Path(e['file']).name == e['file']:
            p = folder / e['file']
            if p.is_file() and not p.is_symlink(): return p
    return None
