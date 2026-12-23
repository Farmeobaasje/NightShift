"""NightShift V2 operations: everything the V1.1 Night Shift panel can do, without tkinter.
The draft of the next run is the same file V1.1 uses (<home>/nightshift-ui.json), so both interfaces show the same settings.
Run creation, queue, sessions and approvals go through nightshift_control.Control (one code path for GUI, API and V2)."""
from __future__ import annotations
import json, os, string, threading, time, urllib.request, uuid
from pathlib import Path

import nightshift_profiles as pr
import nightshift_sessions as sess
import nightshift_control as ncontrol
import nightshift_bootguide as guide
from nightshift import inspect_project, atomic_json, json_read, parse_packages, project_workdir, routes_list, find_codex, GOAL_LIMIT, MAX_HOURS, MAX_CYCLES, MAX_ACTIONS

BOOTSTRAPS = Path(__file__).with_name('bootstraps')
OLLAMA = os.environ.get('OLLAMA_HOST_URL', 'http://127.0.0.1:11434')
DEFAULT_MODEL = 'inkling:128k-chat'
DRAFT_KEYS = ('direct_work', 'compact_output', 'mcp', 'goal', 'bootstrap', 'sessions', 'model', 'num_ctx', 'actions', 'packages', 'allow_model_packages', 'auto_compact',
              'allow_commands', 'command_network', 'allow_fetch', 'hours', 'cycles', 'project', 'routes', 'preset', 'profile_overrides', 'models', 'codex', 'perf', 'plugins',
              'api_enabled', 'api_port', 'auto_resume', 'think', 'visual_review', 'park_cycles', 'quick_check', 'night_hours')
DEFAULTS = {'direct_work': False, 'compact_output': False, 'mcp': {}, 'goal': '', 'bootstrap': None, 'sessions': [], 'model': DEFAULT_MODEL, 'num_ctx': 65536, 'actions': 30,
            'packages': '', 'allow_model_packages': True, 'auto_compact': 65, 'allow_commands': True, 'command_network': True, 'allow_fetch': True, 'hours': 3, 'night_hours': 8, 'cycles': 0,
            'project': '', 'routes': '/', 'preset': 'static-site', 'profile_overrides': {}, 'plugins': False, 'api_enabled': False, 'api_port': 8765, 'auto_resume': True,
            'models': {'reviewer': '', 'escalation': '', 'escalation_after': 3, 'escalation_cycles': 50, 'vision': ''},
            'codex': {'enabled': False, 'max_runs': 3, 'timeout_min': 20, 'proactive': False, 'workorder': False, 'workorder_max': 30, 'command': '', 'repair': 'advies', 'writer': 'lokaal', 'helpers': ['codex'], 'workorder_reuse': True},
            'perf': {'auto_ctx': False}, 'think': False, 'visual_review': False, 'park_cycles': 3, 'quick_check': True}
LIMITS = {'goal': GOAL_LIMIT, 'hours': MAX_HOURS, 'cycles': MAX_CYCLES, 'actions': MAX_ACTIONS}


# ---------------------------------------------------------------- draft (= V1.1 prefs)
def prefs_path(home): return Path(home) / 'nightshift-ui.json'

def draft(home):
    try: d = json_read(prefs_path(home)); d = d if isinstance(d, dict) else {}
    except (OSError, ValueError): d = {}
    out = json.loads(json.dumps(DEFAULTS))
    for k in DRAFT_KEYS:
        if k in d and d[k] is not None: out[k] = d[k]
    out['models'] = dict(DEFAULTS['models'], **(d.get('models') or {})); out['codex'] = dict(DEFAULTS['codex'], **(d.get('codex') or {}))
    return out

def save_draft(home, d):
    """Merge the V2 form onto the saved prefs (unknown keys are ignored, V1.1-only keys are kept)."""
    try: cur = json_read(prefs_path(home)); cur = cur if isinstance(cur, dict) else {}
    except (OSError, ValueError): cur = {}
    for k in DRAFT_KEYS:
        if k in d: cur[k] = d[k]
    Path(home).mkdir(parents=True, exist_ok=True); atomic_json(prefs_path(home), cur); return draft(home)

def _num(v, kind=int, default=0):
    try: return kind(str(v).replace(',', '.')) if v is not None and str(v).strip() != '' else default
    except ValueError: raise ValueError(f'ongeldig getal: {v}')

def new_workspace(d):
    return (d.get('new_workspace') is True and not d.get('direct_work')
            and not str(d.get('project') or '').strip() and not d.get('bootstrap'))


NIE_LEVELS = {'uit': None, 'meekijken': {'telemetry': True, 'store': True},   # meekijken never steers the model
              'helpen': {'telemetry': True, 'store': True, 'context': True, 'memory': True}}   # owner 16-12: code + memory per cycle; routing stays off

def nie_level(home):
    """The NIE level for NEW runs started from Mission Control ('uit' when missing or unreadable)."""
    try: s = json_read(Path(home) / 'nie.json')
    except (OSError, ValueError, TypeError): return 'uit'
    return next((k for k, v in NIE_LEVELS.items() if v == s), 'uit')

def with_nie(home, cfg):
    flags = NIE_LEVELS.get(nie_level(home))
    if flags: cfg['intelligence'] = dict(cfg.get('intelligence') or {}, nie=dict(flags))
    return cfg

def build_config(d):
    """Draft -> run config. Mirrors NightShiftPanel.build_config so a V2 run equals a V1.1 run with the same settings."""
    routes_text = d.get('routes') if isinstance(d.get('routes'), str) else ', '.join(d.get('routes') or [])
    routes = routes_list(routes_text) if routes_text.strip() else []
    over = pr.deep_merge(d.get('profile_overrides') or {}, {'qa': {'routes': routes}})
    prof = pr.resolve_profile(d.get('preset') or 'static-site', over); kind = (prof.get('deps') or {}).get('kind') or 'none'
    check_structure = bool((new_workspace(d) or d.get('new_project') is True) and not d.get('bootstrap')
                           and not prof.get('scaffold') and pr.starter_files(prof['preset']))
    if new_workspace(d) and not prof.get('scaffold'):
        command = pr.starter_command(d.get('preset') or 'static-site')
        if command:
            prof = dict(prof, scaffold={'command':command, 'when':'empty'})
    pk = d.get('packages') if isinstance(d.get('packages'), str) else ', '.join(d.get('packages') or [])
    packages = parse_packages(pk, kind) if pk.strip() else []
    m = dict(DEFAULTS['models'], **(d.get('models') or {})); main = str(d.get('model') or '').strip()
    reserve = str(m.get('escalation') or '').strip(); reserve = '' if reserve == main else reserve
    after = max(1, min(50, _num(m.get('escalation_after'), int, 3)))
    cx = dict(DEFAULTS['codex'], **(d.get('codex') or {}))
    codex = {'enabled': bool(cx.get('enabled')) and reserve == 'codex', 'max_runs': max(1, min(10, _num(cx.get('max_runs'), int, 3))), 'timeout_min': 20,
             'proactive': bool(cx.get('proactive')), 'workorder': bool(cx.get('workorder')), 'workorder_max': max(1, min(200, _num(cx.get('workorder_max'), int, 30))),
             'repair': cx.get('repair') if cx.get('repair') in ('advies', 'projectmap', 'volledig') else 'advies', 'writer': 'hulp' if cx.get('writer') == 'hulp' else 'lokaal', 'workorder_reuse': cx.get('workorder_reuse', True) is not False}
    import nightshift_helpers as hp
    codex['helpers'] = hp.ladder(cx) or ['codex']; codex['accounts'] = hp.custom_accounts(cx)
    if str(cx.get('command') or '').strip(): codex['command'] = str(cx['command']).strip()
    boot = d.get('bootstrap') if isinstance(d.get('bootstrap'), dict) else {}
    night = d.get('night_mode') is True
    park = max(0, min(50, _num(d.get('park_cycles'), int, 3)))
    codex['per_session'] = bool(d.get('sessions'))
    return {'check_structure': check_structure, 'night_mode': night, 'final_check': True, 'quick_check': d.get('quick_check', True) is not False,
            'direct_work': bool(d.get('direct_work')), 'compact_output': bool(d.get('compact_output')), 'mcp': d.get('mcp') or {},
            'project': str(Path(d['project']).resolve()) if str(d.get('project') or '').strip() else '', 'preset': d.get('preset') or 'static-site', 'profile': prof,
            'model': main, 'num_ctx': _num(d.get('num_ctx'), int, 65536), 'hours': _num(d.get('night_hours'), float, 8) if night else _num(d.get('hours'), float, 3), 'cycles': 0 if night else _num(d.get('cycles'), int, 0),
            'actions': _num(d.get('actions'), int, 30), 'goal': str(d.get('goal') or '').strip(), 'routes': routes, 'visual_review': bool(d.get('visual_review')),
            'think': bool(d.get('think')), 'sessions': [{k: v for k, v in s.items() if k != 'model'} for s in d.get('sessions') or []], 'packages': packages,
            'allow_model_packages': bool(d.get('allow_model_packages')), 'auto_compact': _num(d.get('auto_compact'), int, 0), 'allow_commands': bool(d.get('allow_commands')),
            'command_network': bool(d.get('command_network')), 'allow_fetch': bool(d.get('allow_fetch')),
            'models': {'reviewer': '', 'escalation': reserve, 'escalation_after': after, 'escalation_cycles': 50,
                       'vision': '' if str((d.get('models') or {}).get('vision') or '').strip() in ('', main) else str(d['models']['vision']).strip()},
            'perf': {'auto_ctx': bool((d.get('perf') or {}).get('auto_ctx'))}, 'plugins': bool(d.get('plugins')), 'codex': codex, 'intelligence': {'park_cycles': (park or 3) if night else park, 'auto_rollback': True, 'auto_park': True},
            'bootstrap': boot.get('name'), 'bootstrap_path': boot.get('path')}

_CAPS = {}
def _caps(name, digest, timeout):
    """Ollama's capability list per model, cached by digest (one /api/show per model version)."""
    key = (name, digest)
    if key not in _CAPS:
        try:
            req = urllib.request.Request(OLLAMA + '/api/show', json.dumps({'model': name}).encode(), {'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=timeout) as r: _CAPS[key] = list(json.load(r).get('capabilities') or [])
        except (OSError, ValueError): return []
    return _CAPS[key]

def ollama_models(timeout=4):
    try:
        with urllib.request.urlopen(OLLAMA + '/api/tags', timeout=timeout) as r: tags = json.load(r).get('models') or []
        return {'ok': True, 'models': sorted([{'name': t.get('name'), 'digest': t.get('digest'), 'details': t.get('details'), 'size': t.get('size'), 'family': (t.get('details') or {}).get('family'),
                                               'parameters': (t.get('details') or {}).get('parameter_size'), 'vision': 'vision' in _caps(t['name'], t.get('digest'), timeout)}
                                              for t in tags if t.get('name')], key=lambda x: x['name'])}
    except (OSError, ValueError) as e:
        return {'ok': False, 'models': [], 'error': f'Ollama niet bereikbaar ({type(e).__name__}). Start Ollama en vernieuw.'}

def check(control, d):
    """Everything Start would refuse, plus the plain-language plan the V1.1 start dialog shows."""
    errs = []
    try: cfg = with_nie(control.home, build_config(d)); errs += ncontrol.validate_run_config(cfg)
    except ValueError as e: return {'ok': False, 'errors': [str(e)], 'plan': []}
    structure = None
    if cfg.get('check_structure') and not errs:
        try:
            structure = inspect_project(Path(cfg['project']) if cfg['project'] else None, cfg['profile'])
        except (ValueError, OSError) as exc:
            errs.append('Projectstructuur: ' + str(exc))
    models = ollama_models()
    names = {m['name'] for m in models['models']}
    if models['ok'] and cfg['model'] not in names: errs.append(f'Model {cfg["model"]} staat niet in de lijst van lokale Ollama-modellen.')
    r = cfg['models'].get('escalation')
    if r and r != 'codex' and models['ok'] and r not in names: errs.append(f'reservemodel {r} is niet lokaal aanwezig.')
    prof = cfg['profile']
    ver = [x for x in ('build' if prof.get('build') else '', 'tests' if prof.get('tests') else '', 'server' if prof.get('server') else '',
                       'browser' if (prof.get('qa') or {}).get('mode') in ('static', 'server') and cfg['routes'] else '') if x]
    from nightshift_intelligence_service import store
    from nightshift_adaptive import enabled_adapters
    a_cfg = store().get('settings', 'adaptive', {}) or {}; loras = enabled_adapters(store(), a_cfg)
    summary = 'uit (alleen hoofdmodel)'
    if a_cfg.get('mode') == 'automatic' and loras:
        from nightshift_compat import select_for_model
        row, selected = select_for_model(loras, models['models'], cfg['model'])
        summary = ('geen passende LoRA voor dit hoofdmodel' if row else 'compatibiliteit onbekend') + ' · zonder LoRA'
        if selected:
            summary = f'automatisch kiezen uit {len(selected)}: ' + ', '.join(a['label'] for a in selected)
    reserve = (f'Codex (op deze pc, max {cfg["codex"]["max_runs"]}× per sessie, na {cfg["models"]["escalation_after"]} cycli vast)' if r == 'codex' else
               f'{r} (na {cfg["models"]["escalation_after"]} cycli vast)' if r else 'geen reserve')
    location = 'Project: nieuwe werkmap in deze run' if new_workspace(d) else None
    plan = [location or f'Project: {cfg["project"] or "nieuw (scaffold)"}' + (' · direct in de projectmap' if cfg['direct_work'] else ' · in een aparte kopie'),
            f'Profiel: {prof.get("label")} · verificatie: {", ".join(ver) or "alleen sessiecriteria"}',
            f'Hoofdmodel: {cfg["model"]} · context {cfg["num_ctx"]:,}'.replace(',', '.') + (' (automatisch verlagen)' if cfg['perf']['auto_ctx'] else ''),
            'LoRA: ' + summary,
            'MCP-tools: ' + (', '.join(f'{k} ({len(v)})' for k, v in (cfg['mcp'] or {}).items()) or 'geen'),
            f'Hulp bij vastlopen: {reserve}' + (' · Codex-werkorder per cyclus' if cfg['codex'].get('workorder') and r == 'codex' else '')
            + (' · het lokale model schrijft de code, de hulp geeft een werkbrief' if cfg['codex'].get('writer') != 'hulp' else {'projectmap': ' · de hulp repareert zelf in de projectmap', 'volledig': ' · de hulp repareert zelf met VOLLEDIGE toegang op deze pc'}.get(cfg['codex'].get('repair'), ' · de hulp geeft alleen advies') if r == 'codex' else '')
            + (' · volgorde: ' + ' → '.join(__import__('nightshift_helpers').label(h, cfg['codex']) for h in cfg['codex'].get('helpers') or ['codex']) if r == 'codex' else ''),
            (f'Nachtmodus · {cfg["hours"]:g} uur automatische sessiegoedkeuring vanaf start · ' if cfg['night_mode'] else '') + f'Looptijd: max. {cfg["hours"]:g} uur' + (f', {cfg["cycles"]} cycli' if cfg['cycles'] else '') + f' · {cfg["actions"]} acties per cyclus · {len(cfg["sessions"])} sessie(s)',
            'NIE: ' + {'meekijken': 'alleen meekijken (telemetrie en opslag; stuurt het model niet)', 'helpen': 'meekijken en helpen (relevante code en geheugen per cyclus)'}.get(next((k for k, v in NIE_LEVELS.items() if v and v == (cfg.get('intelligence') or {}).get('nie')), ''), 'uit'),
            'Elke wijziging wordt getest in Docker plus browsercontrole; alleen geslaagde stappen tellen.']
    return {'ok': not errs, 'errors': errs, 'plan': plan, 'structure': structure, 'active': control.active(), 'ollama': models}

def start(control, d, downloads_ok=False, queue_if_busy=False):
    if not downloads_ok: raise ValueError('Bevestig de Docker/dependency-downloads. Er worden geen AI-modellen gedownload.')
    c = check(control, d)
    if c['errors']: raise ValueError('\n'.join('• ' + e for e in c['errors'][:12]))
    save_draft(control.home, d)
    if control.active() and not queue_if_busy: raise ValueError('Er is al een actieve Night Shift. Zet deze run in de wachtrij.')
    rid, started, pos = control.start(with_nie(control.home, build_config(d)), label=(d.get('bootstrap') or {}).get('name') if isinstance(d.get('bootstrap'), dict) else None, queue_if_busy=True)
    return {'run': rid, 'started': started, 'queue_position': pos}

def continue_draft(control, rid):
    """Draft for 'Vervolg op deze kandidaat' (mirrors NightShiftPanel.continue_run)."""
    import nightshift_data as nd
    run = control.run_dir(rid); s = control.state(rid)
    if s.get('status') not in ncontrol.TERMINAL or not project_workdir(run).is_dir(): raise ValueError('Kies een afgeronde run met kandidaat.')
    cfg = json_read(run / 'config.json'); d = draft(control.home)
    prof = cfg.get('profile') or {}
    d.update(project=str(project_workdir(run)), routes=', '.join(cfg.get('routes') or []), direct_work=bool(cfg.get('direct_work')))  # direct run: continue in the same folder; copy run: copy its candidate
    if prof.get('preset') in pr.all_presets():
        base = pr.all_presets()[prof['preset']]; d['preset'] = prof['preset']
        d['profile_overrides'] = {k: v for k, v in prof.items() if k not in ('preset', 'label', 'description', 'runtime') and base.get(k) != v}
    for k in ('model', 'num_ctx', 'auto_compact', 'allow_commands', 'command_network', 'allow_fetch', 'actions', 'think', 'mcp', 'compact_output'):
        if k in cfg: d[k] = cfg[k]
    view = nd.session_view(run)
    if view: d['sessions'] = [{'id': sess.new_id(), 'name': v['name'], 'goal': v['goal'], 'criteria': v['criteria']} for v in view if v['status'] != 'done']
    d['goal'] = (cfg.get('goal') or '') + '\n\nVervolg vorige kandidaat; beoordeel de eerdere beperkingen opnieuw.'
    return d


# ---------------------------------------------------------------- project helpers
FS_TEXT = ('.json', '.md', '.txt')
def fs_text(path):
    """Content of one chosen template or plan (18-12, explorer instead of the browser's own file button)."""
    p = Path(str(path or '')).expanduser().resolve()
    if not p.is_file() or p.suffix.lower() not in FS_TEXT or p.name.lower() == 'api-token.txt': raise ValueError('Kies een bestaand JSON-, MD- of TXT-bestand.')
    if p.stat().st_size > 1_000_000: raise ValueError('Het bestand is groter dan 1 MB.')
    try: return {'path': str(p), 'text': p.read_text(encoding='utf-8-sig')}
    except UnicodeDecodeError: raise ValueError('Dit bestand is geen leesbare tekst (UTF-8).') from None

def fs_list(path='', files=''):
    """Folders (for the project picker), plus files matching `files` ('bootstrap': *.json) for the bootstrap import. Empty path: the drives."""
    if not str(path or '').strip():
        return {'path': '', 'parent': None, 'dirs': [f'{x}:\\' for x in string.ascii_uppercase if Path(f'{x}:\\').exists()]}
    p = Path(path).expanduser().resolve()
    if not p.is_dir(): raise ValueError(f'map bestaat niet: {path}')
    dirs = []
    try:
        for x in sorted(p.iterdir(), key=lambda y: y.name.lower()):
            try:
                if x.is_dir() and not x.name.startswith(('.', '$')) and x.name not in ('node_modules', '__pycache__', 'System Volume Information'): dirs.append(str(x))
            except OSError: pass
    except PermissionError: raise ValueError(f'geen toegang tot {p}')
    marks = [m for m in ('package.json', 'index.html', 'pyproject.toml', 'requirements.txt', 'go.mod', 'Cargo.toml', '.git') if (p / m).exists()]
    found = []
    if files == 'bootstrap':
        try: found = [str(x) for x in sorted(p.glob('*.json'), key=lambda y: y.name.lower()) if x.is_file()][:500]
        except OSError: found = []
    elif files == 'package':  # Project starten → Applicatiepakket: REA reads the file in place
        try: found = [str(x) for x in sorted(p.iterdir(), key=lambda y: y.name.lower()) if x.is_file() and x.suffix.lower() in ('.apk', '.aab', '.ipa', '.exe', '.dll', '.msix', '.appx', '.msi', '.jar', '.asar')][:500]
        except OSError: found = []
    elif files == 'text':  # templates and pasted plans: read with fs_text
        try: found = [str(x) for x in sorted(p.iterdir(), key=lambda y: y.name.lower()) if x.is_file() and x.suffix.lower() in FS_TEXT][:500]
        except OSError: found = []
    return {'path': str(p), 'parent': str(p.parent) if p.parent != p else '', 'dirs': dirs[:500], 'project_marks': marks, 'files': found,
            'entries': fs_entries(dirs[:500], found)}

def fs_entries(dirs, files):
    """16-12, explorer view: name, size and modification time per row (dirs and files stay as before for older screens)."""
    out = []
    for kind, items in (('dir', dirs), ('file', files)):
        for s in items:
            x = Path(s)
            try: st = x.stat(); size, mtime = (None if kind == 'dir' else st.st_size), int(st.st_mtime)
            except OSError: size = mtime = None
            out.append({'path': s, 'name': x.name or s, 'kind': kind, 'size': size, 'mtime': mtime})
    return out

def fs_places():
    """Quick access for the explorer: the Windows known folders that exist, and the drives."""
    home = Path.home(); out = []
    for label, p in (('Bureaublad', home / 'Desktop'), ('Documenten', home / 'Documents'), ('Downloads', home / 'Downloads'), ('Gebruikersmap', home)):
        try:
            if p.is_dir(): out.append({'label': label, 'path': str(p), 'kind': 'place'})
        except OSError: pass
    for x in string.ascii_uppercase:
        try:
            if Path(f'{x}:\\').exists(): out.append({'label': f'Station ({x}:)', 'path': f'{x}:\\', 'kind': 'drive'})
        except OSError: pass
    return out

def new_project_folder(parent, name):
    """'Project aanmaken': an empty folder under parent (never overwrites)."""
    name = str(name or '').strip()
    if not name or any(ch in name for ch in '<>:"/\\|?*') or name in ('.', '..'): raise ValueError('ongeldige mapnaam')
    p = Path(parent).resolve() / name
    if p.exists(): raise ValueError(f'{p} bestaat al')
    p.mkdir(parents=False); return str(p)

def detect(path):
    name, why = pr.detect_preset(path); return {'preset': name, 'why': why}

def presets():
    return [{'name': k, 'label': v.get('label') or k, 'description': v.get('description') or '', 'scaffold': bool(v.get('scaffold')),
             'routes': (v.get('qa') or {}).get('routes') or []} for k, v in pr.all_presets().items()]

def recent_projects(control, limit=12):
    seen, out = set(), []
    for r in control.list_runs(200) or []:
        rid = r['id'] if isinstance(r, dict) else r
        try: p = (control.config(rid) or {}).get('project')
        except Exception: p = None
        if p and p not in seen and Path(p).is_dir() and 'Runs' not in Path(p).parts: seen.add(p); out.append(p)
        if len(out) >= limit: break
    return out

def _imported_file(home): return Path(home) / 'bootstraps-imported.json'
def user_bootstraps_dir(home): return Path(home) / 'bootstraps'

def _imported(home):
    try: return [x for x in json.loads(_imported_file(home).read_text(encoding='utf-8')) if isinstance(x, str)]
    except (OSError, ValueError): return []

def bootstraps(home=None):
    """Bootstraps of this release, of the data folder (<home>/bootstraps: pasted or saved) and the ones imported from elsewhere."""
    out = []; seen = set()
    sources = []
    if home:  # newest import first, then the user's own, then what ships with the release
        sources += [('geïmporteerd', Path(x)) for x in reversed(_imported(home))]
        sources += [('eigen', f) for f in sorted(user_bootstraps_dir(home).glob('*.json'))]
    sources += [('release', f) for f in sorted(BOOTSTRAPS.glob('*.json'))]
    for origin, f in sources:
        key = str(Path(f).resolve()).lower()
        if key in seen: continue
        seen.add(key)
        if not Path(f).is_file(): continue
        try: b = pr.load_bootstrap(f)
        except (ValueError, OSError) as e: out.append({'path': str(f), 'name': Path(f).name, 'error': str(e)[:200], 'origin': origin}); continue
        out.append({'path': str(f), 'name': b.get('name') or Path(f).stem, 'variants': [lbl for lbl, _ in pr.variants(b)], 'sessions': len(b.get('sessions') or []),
                    'description': str(b.get('description') or b.get('goal') or '')[:600], 'origin': origin, 'integration': b.get('integration'), 'fresh': not (b.get('project') or {}).get('source'),
                    'group': 'eigen' if origin != 'release' else 'project' if (b.get('project') or {}).get('source') else 'voorbeeld', 'added': Path(f).stat().st_mtime, **{k: v for k, v in guide.summary(b).items() if k != 'variants'}})
    return out

def import_bootstrap(home, path='', text='', name=''):
    """'Bootstrap importeren…': a file stays where it is (relative goal_file/source keep working) and is remembered;
    pasted JSON is validated and saved as <home>/bootstraps/<name>.nsboot.json (never overwrites)."""
    import re as _r
    if path:
        p = Path(str(path)).expanduser().resolve()
        if not p.is_file(): raise FileNotFoundError(str(p))
        b = pr.load_bootstrap(p)
        lst = [x for x in _imported(home) if Path(x).resolve() != p][-49:] + [str(p)]
        Path(home).mkdir(parents=True, exist_ok=True); atomic_json(_imported_file(home), lst)
        return {'path': str(p), 'name': b.get('name') or p.stem, 'saved': False}
    res = guide.check(text, home)
    if not res['ok']: raise ValueError('Bootstrap ongeldig:\n- ' + '\n- '.join(res['errors'][:20]))
    data, _ = guide.read_text(text)
    for f in user_bootstraps_dir(home).glob('*.nsboot.json'):  # pasting the same text twice gives one item, not a copy
        try:
            if json.loads(f.read_text(encoding='utf-8')) == data: return {'path': str(f), 'name': data['name'], 'saved': False}
        except (OSError, ValueError): pass
    slug = _r.sub(r'[^a-z0-9]+', '-', str(name or data.get('name') or 'bootstrap').lower()).strip('-')[:60] or 'bootstrap'
    folder = user_bootstraps_dir(home); folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'{slug}.nsboot.json'; n = 2
    while target.exists(): target = folder / f'{slug}-{n}.nsboot.json'; n += 1
    tmp = folder / f'.{target.name}.check'
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    try: b = pr.load_bootstrap(tmp)
    except ValueError: tmp.unlink(missing_ok=True); raise
    tmp.replace(target)
    return {'path': str(target), 'name': b.get('name') or slug, 'saved': True}

def forget_bootstrap(home, path):
    """Remove a bootstrap from the list. An imported file stays where it is; a pasted one moves to bootstraps/verwijderd."""
    f = Path(str(path)).resolve(); own = user_bootstraps_dir(home).resolve()
    if f.parent == own and f.is_file():
        (own / 'verwijderd').mkdir(exist_ok=True); f.replace(own / 'verwijderd' / f'{int(time.time())}-{f.name}'); return {'ok': True}
    p = str(f); lst = [x for x in _imported(home) if str(Path(x).resolve()) != p]
    Path(home).mkdir(parents=True, exist_ok=True); atomic_json(_imported_file(home), lst); return {'ok': True}

def apply_bootstrap(home, path, variant=None, keep_project=True):
    """Bootstrap (variant) -> draft fields (mirrors NightShiftPanel.apply_bootstrap)."""
    boot = pr.load_bootstrap(path); v = dict(pr.variants(boot)).get(variant or 'Basis', boot)
    proj = v.get('project') or {}; agent = pr.deep_merge(pr.AGENT_DEFAULTS, v.get('agent') or {}); prof = dict(v.get('profile') or {})
    d = draft(home)
    if not (keep_project and d.get('project')): d['project'] = proj.get('source') or ''
    if not d['project']: d['direct_work'] = False  # from scratch: there is no folder to work in directly
    d['preset'] = proj.get('preset') or 'static-site'; d.update({k: v[k] for k in ('mcp', 'compact_output') if k in v})  # not mentioned: what the owner chose stays
    qa = dict(prof.get('qa') or {}); routes = qa.pop('routes', None)
    if routes is None: routes = (pr.all_presets()[d['preset']].get('qa') or {}).get('routes') or []
    if qa: prof['qa'] = qa
    deps = dict(prof.get('deps') or {}); pre = deps.pop('preinstall', [])
    if deps: prof['deps'] = deps
    else: prof.pop('deps', None)
    al = agent.get('allow') or {}; m = agent.get('models') or {}
    d.update(profile_overrides=prof, routes=', '.join(routes), packages=', '.join(pre), num_ctx=agent['num_ctx'], actions=agent['actions'], auto_compact=agent['auto_compact'],
             hours=agent['hours'], night_hours=agent['hours'], cycles=agent['cycles'], think=bool(agent.get('think')), allow_commands=al.get('commands', True), command_network=al.get('network', True),
             allow_model_packages=al.get('packages', True), allow_fetch=al.get('fetch', True), plugins=al.get('plugins', False), goal=v.get('goal') or '',
             sessions=[{k: x for k, x in dict(s, id=s.get('id') or sess.new_id()).items() if k != 'model'} for s in v.get('sessions') or []],
             bootstrap={'name': boot['name'], 'path': str(path), 'integration': boot.get('integration')}, perf={'auto_ctx': bool((agent.get('perf') or {}).get('auto_ctx'))})
    if agent.get('model'): d['model'] = agent['model']
    asked = (v.get('agent') or {}).get('models') or {}
    if 'escalation' in asked: d['models'] = dict(d['models'], escalation=m.get('escalation') or '', escalation_after=m.get('escalation_after', 3))
    # A bootstrap that says nothing about help keeps the owner's choice (12 December: loading one silently switched Codex off).
    d['codex'] = dict(d['codex'], **pr.codex_settings(agent)); d['park_cycles'] = agent.get('park_cycles', 3)  # permission for Codex stays what the owner set here
    return d

def enqueue_variants(control, path, labels, d):
    """'Ideeën → wachtrij': each chosen variant becomes its own run; model/context/hours/actions from the current draft."""
    boot = pr.load_bootstrap(path)
    over = {'model': d.get('model'), 'num_ctx': _num(d.get('num_ctx'), int, 65536), 'hours': _num(d.get('hours'), float, 3), 'actions': _num(d.get('actions'), int, 30)}
    reserve = str((d.get('models') or {}).get('escalation') or '')
    if reserve and not ((boot.get('agent') or {}).get('models') or {}).get('escalation'): over['models'] = {'escalation': reserve, 'escalation_after': max(1, min(50, _num(d['models'].get('escalation_after'), int, 3)))}
    cx = dict(d.get('codex') or {}); mine = build_config(dict(d, models=dict(d.get('models') or {}, escalation='codex')))['codex'] if cx.get('enabled') else {}
    if not cx.get('enabled') and any(((v.get('agent') or {}).get('models') or {}).get('escalation') == 'codex' for l, v in pr.variants(boot) if l in labels):
        raise ValueError('Deze bootstrap gebruikt Codex. Geef eerst in het formulier toestemming onder "Hulp bij vastlopen" (Codex mag bijspringen).')
    return {'queued': control.enqueue_bootstrap(boot, which=list(labels), overrides=over, codex=mine), 'queue': control.queue()}

def new_session(name='', goal='', criteria=None):
    s = {'id': sess.new_id(), 'name': name or 'Nieuwe sessie', 'goal': goal, 'criteria': criteria or []}
    return s

def validate_sessions(items):
    return {str(i): e for i, s in enumerate(items or []) for e in [sess.validate_session(s)] if e}


# ---------------------------------------------------------------- run management
def log_tail(control, rid, offset=-1, first=2_000_000):
    """16-12 owner: the log viewer reads nightshift.log in pieces. offset<0: the last `first` bytes (from a whole line);
    else everything after offset. A log that became shorter (new run, rotated) starts again from the top."""
    p = control.run_dir(rid) / 'nightshift.log'
    if not p.is_file(): return {'text': '', 'offset': 0, 'size': 0, 'reset': offset != 0}
    size = p.stat().st_size; reset = False
    if offset < 0 or offset > size: start = max(0, size - first); reset = True
    else: start = offset
    with p.open('rb') as f:
        f.seek(start); data = f.read(min(size - start, 8_000_000))
    if reset and start > 0:
        cut = data.find(b'\n'); data = data[cut + 1:] if cut >= 0 else b''
    end = data.rfind(b'\n') + 1          # only whole lines; the rest comes with the next call
    text = data[:end].decode('utf-8', errors='replace')
    return {'text': text, 'offset': size - len(data) + end if reset and start > 0 else start + end, 'size': size, 'reset': reset, 'truncated': reset and start > 0}

def run_texts(control, rid, which):
    run = control.run_dir(rid)
    files = {'report': 'MORNING-REPORT.md', 'handoff': 'HANDOFF.md', 'log': 'nightshift.log'}
    if which not in files: raise ValueError('onbekend document')
    p = run / files[which]
    if not p.is_file(): return {'text': '', 'exists': False}
    data = p.read_bytes()
    if which == 'log' and len(data) > 400_000: data = data[-400_000:]
    return {'text': data.decode('utf-8', errors='replace'), 'exists': True, 'path': str(p)}

def sessions_view(control, rid):
    import nightshift_data as nd
    run = control.run_dir(rid)
    sessions = nd.session_view(run)
    for s in sessions:
        if s['status'] != 'awaiting_approval': continue
        try: decision = json_read(run / 'approvals' / (s['id'] + '.json'))
        except (OSError,ValueError): continue
        if isinstance(decision,dict) and decision.get('decision') in ('approve','reject'):
            s['decision'] = {'action':decision['decision'], 'time':decision.get('t')}
    return {'sessions': sessions, 'defs': control.session_defs(rid), 'active_run': control.active(),
            'auto_approval': control.approval_policy(rid)}

def lock_status(control):
    info = control.lock_info()
    return {'lock': info, 'stale': bool(info and info.get('alive') is False)}


# ---------------------------------------------------------------- LoRA / adaptive engine
def _store():
    from nightshift_intelligence_service import store
    return store()

def lora_fits(st, items):
    """{adapter id: models on this PC it really fits}; None when Ollama does not answer."""
    import nightshift_compat as compat, nightshift_models as nsm
    tags, err = nsm._tags()
    if err: return None
    rows = compat.profiles(tags); return {i['id']: compat.fits(i, rows) for i in items}

def lora_model(item_id):
    """Which model an installed LoRA needs, and what to download when it is not here."""
    import nightshift_compat as compat, nightshift_models as nsm
    from nightshift_hub import Hub
    st = _store(); item = st.get('adapter', str(item_id or ''))
    if not item: raise FileNotFoundError(item_id)
    tags = nsm._tags()[0]; meta = {'id': item.get('repo') or '', 'cardData': {'base_model': compat.lora_bases(item)}}; have = compat.fits(item, compat.profiles(tags))
    return dict(nsm._net(lambda: compat.needs(meta, Hub(), [], nsm.hardware(tags))), installed=have)

def loras(home=None):
    from nightshift_adaptive import describe, enabled_adapters
    import nightshift_hubinfo as info, nightshift_perf as perf
    try: stats = perf.run_stats(Path(home) / 'Runs') if home else {}
    except OSError: stats = {}
    st = _store(); cfg = st.get('settings', 'adaptive', {}) or {}
    items = st.list('adapter'); flagged = any('enabled' in a for a in items); seen = set(); out = []
    for item in items:
        path = Path(item.get('path', '')); sha = item.get('sha256', '')
        if not sha or sha in seen: continue
        seen.add(sha); on = item.get('enabled') if flagged else sha == cfg.get('adapter_sha256')
        fmt = (item.get('format') or path.suffix.lstrip('.')).lower(); chk = item.get('load_check')
        status = ('Bestand ontbreekt' if not path.is_file() else 'Converteren naar GGUF nodig' if fmt != 'gguf' else
                  'Laadtest mislukt: ' + str(item.get('load_message', ''))[:120] if chk == 'failed' else
                  f'Laadtest geslaagd ({item.get("load_seconds", "?")} s laden)' if chk == 'ok' else 'Nog niet getest')
        out.append({'id': item['id'], 'name': item.get('name') or (item.get('repo', '').split('/')[-1] if item.get('repo') else path.name), 'repo': item.get('repo', ''),
                    'path': str(path), 'size_mib': round((item.get('size') or 0) / 1024 ** 2), 'enabled': bool(on), 'format': fmt, 'tasks': item.get('tasks', ''),
                    'describe': describe(item), 'profile': item.get('profile'), 'specialisms': info.chips([item['profile']['category']] if (item.get('profile') or {}).get('category') else info.specialisms(str(item.get('repo', '')) + ' ' + str(item.get('tasks') or ''), item.get('tags') or [])), 'license': item.get('license'),
                    'used': (lambda s: {k: s.get(k) for k in ('runs', 'requests', 'gen_tps', 'invalid_rate')} if s.get('requests') else None)(stats.get('lora:' + (item.get('repo', '').split('/')[-1] or path.stem)) or {}), 'load_check': chk, 'status': status, 'ok': path.is_file() and fmt == 'gguf' and chk != 'failed'})
    fit = lora_fits(st, items)
    for row in out: row['fits'] = fit.get(row['id'], []) if fit is not None else None
    active = enabled_adapters(st, cfg)
    runtime = {k: cfg.get(k) for k in ('executable', 'model_path', 'adapter_path', 'context', 'mode')}
    decisions = [{'run': r.get('run_id', ''), 'at': r.get('at', ''), 'reason': r.get('reason', ''), 'adapter': r.get('adapter')} for r in st.list('routing_decision')[:40]]
    return {'items': out, 'mode': cfg.get('mode', 'manual'), 'active': [a['label'] for a in active], 'runtime': runtime, 'decisions': decisions}

def lora_update(item_id, enabled=None, tasks=None):
    st = _store()
    items = st.list('adapter')
    if not any('enabled' in a for a in items):  # first explicit choice: freeze the implicit state of all adapters
        cfg = st.get('settings', 'adaptive', {}) or {}
        for other in items:
            oid = other.pop('id'); st.put('adapter', oid, dict(other, enabled=other.get('sha256') == cfg.get('adapter_sha256')))
    item = st.get('adapter', item_id)
    if not item: raise FileNotFoundError(item_id)
    ch = {}
    if enabled is not None:
        fmt = (item.get('format') or Path(item.get('path', '')).suffix.lstrip('.')).lower()
        if enabled and fmt != 'gguf': raise ValueError("Alleen .gguf-LoRA's kunnen worden ingeschakeld.")
        ch['enabled'] = bool(enabled)
    if tasks is not None: ch['tasks'] = str(tasks).strip()[:500]
    st.put('adapter', item_id, dict(item, **ch)); return loras()

def runtime_save(cfg_in):
    """Adaptive engine settings for the next runs (mirrors AdaptivePanel.save): checked, never while a run is active."""
    from nightshift_intelligence_service import require_idle
    from nightshift_adaptive import validate_files
    from nightshift_intelligence import file_hash
    st = _store(); cur = st.get('settings', 'adaptive', {}) or {}
    cfg = {k: str(cfg_in.get(k, cur.get(k, '')) or '').strip() for k in ('executable', 'model_path', 'adapter_path')}
    mode = cfg_in.get('mode', cur.get('mode', 'manual'))
    if mode not in ('manual', 'automatic'): raise ValueError('modus moet manual of automatic zijn')
    ctx = int(cfg_in.get('context', cur.get('context', 65536)))
    if ctx not in (16384, 32768, 65536, 98304, 131072): raise ValueError('context: 16384, 32768, 65536, 98304 of 131072')
    cfg.update(mode=mode, context=ctx, scale=1.0, output_tokens=768)
    require_idle(); validate_files(cfg)
    if cfg.get('adapter_path') and Path(cfg['adapter_path']).is_file(): cfg['adapter_sha256'] = file_hash(cfg['adapter_path'])
    st.put('settings', 'adaptive', dict(cur, **cfg)); return loras()


class Jobs:
    """Long background tasks (LoRA install, MCP install, load test): one at a time, progress polled by the UI.
    A cancellable job gets fn(progress, stop); progress(text, True) also keeps the line in the job's report."""
    def __init__(self): self.lock = threading.Lock(); self.jobs = {}; self.stops = {}
    def start(self, kind, fn, cancellable=False, label=''):
        with self.lock:
            if any(j['state'] == 'running' for j in self.jobs.values()): raise ValueError('Er loopt al een achtergrondtaak.')
            jid = uuid.uuid4().hex[:10]; job = {'id': jid, 'kind': kind, 'state': 'running', 'started': time.time(), 'progress': '', 'result': None, 'error': None, 'label': label, 'cancellable': cancellable, 'log': []}
            self.jobs[jid] = job; stop = self.stops[jid] = threading.Event()
        def progress(s, keep=False):
            job['progress'] = str(s)[:300]
            if keep: job['log'] = (job['log'] + [str(s)[:500]])[-80:]
        def work():
            try: job['result'] = fn(progress, stop.is_set) if cancellable else fn(progress); job['state'] = 'done'
            except Exception as e: job['error'] = f'{type(e).__name__}: {e}'[:500]; job['state'] = 'failed'
        threading.Thread(target=work, daemon=True).start(); return job
    def cancel(self, jid):
        job = self.jobs.get(jid)
        if not job: raise FileNotFoundError(jid)
        if not job['cancellable']: raise ValueError('Deze taak kan niet worden onderbroken.')
        self.stops[jid].set(); return job
    def get(self, jid=None):
        return self.jobs.get(jid) if jid else sorted(self.jobs.values(), key=lambda j: -j['started'])[:10]

def lora_load_check(item_id, progress, model=None):
    from nightshift_intelligence_service import require_idle, DATA
    from nightshift_adaptive import load_check
    require_idle(); st = _store(); row = st.get('adapter', item_id)
    if not row: raise FileNotFoundError(item_id)
    row = dict(row, id=item_id)
    if model:
        import nightshift_compat as compat, nightshift_models as nsm
        hit = next((p for p in compat.profiles([t for t in nsm._tags()[0] if t.get('name') == model])), None)
        if not hit: raise ValueError('Dit model staat niet op je pc.')
        ok, why = compat.shape_fit(row.get('path'), hit['path'])
        if not ok: raise ValueError(f'Deze LoRA past niet op {model}: {why}.')
        progress(f'Laadtest: {model} met deze LoRA laden en één actie laten geven…')
        chk = load_check(st, row, DATA / 'load-checks', hit['path'], model); good = chk['load_check'] == 'ok'
        compat.record(st, item_id, model, good, (f'laadtest geslaagd, {chk.get("load_seconds")} s laden' if good else chk.get('load_message'))); return chk
    progress('Laadtest: basismodel + LoRA laden op de GPU (±2 min)…')
    chk = load_check(st, row, DATA / 'load-checks')
    st.put('adapter', item_id, dict(st.get('adapter', item_id), **chk)); return chk


# ---------------------------------------------------------------- settings
def settings(home):
    import nightshift_health as nh
    import nightshift_codex_models as cm
    d = draft(home); th = dict(nh.DEFAULTS)
    try: th.update(json_read(Path(home) / 'health-thresholds.json') or {})
    except (OSError, ValueError): pass
    codex_cmd = (d.get('codex') or {}).get('command') or ''
    try: found = find_codex(codex_cmd or None)
    except Exception: found = None
    return {'auto_resume': bool(d.get('auto_resume')), 'quick_check': d.get('quick_check', True) is not False, 'api_enabled': bool(d.get('api_enabled')), 'api_port': d.get('api_port'),
            'codex_models': cm.settings(home), 'codex_choices': cm.choices(), 'taal': __import__('nightshift_lang').settings(home),
            'codex': dict(d.get('codex') or {}, found=str(found) if found else None),
            'helpers': __import__('nightshift_helpers').status(d.get('codex') or {}, codex_exe=found), 'health_thresholds': th, 'health_defaults': nh.DEFAULTS, 'home': str(home), 'nie': nie_level(home)}

def save_settings(home, body):
    import nightshift_health as nh
    out = {}
    import nightshift_codex_models as cm
    policy = cm.validate(body['codex_models']) if 'codex_models' in body else None
    import nightshift_lang as lang
    if 'taal' in body: atomic_json(Path(home) / lang.FILE, lang.validate(body['taal'], home))
    if 'health_thresholds' in body:
        th = {}
        for k, v in (body['health_thresholds'] or {}).items():
            if k not in nh.DEFAULTS: raise ValueError(f'onbekende drempel {k}')
            v = float(v)
            if v < 0 or v > 100000: raise ValueError(f'drempel {k} buiten bereik')
            if v != nh.DEFAULTS[k]: th[k] = int(v) if float(v).is_integer() else v
        atomic_json(Path(home) / 'health-thresholds.json', th); out['health_thresholds'] = th
    d = {}
    if 'auto_resume' in body: d['auto_resume'] = bool(body['auto_resume'])
    if 'quick_check' in body: d['quick_check'] = bool(body['quick_check'])
    if 'api_enabled' in body: d['api_enabled'] = bool(body['api_enabled'])
    if 'api_port' in body:
        p = int(body['api_port'])
        if not 1024 <= p <= 65535: raise ValueError('API-poort 1024–65535')
        d['api_port'] = p
    if 'codex' in body:
        cur = draft(home)['codex']; cx = body['codex'] or {}
        d['codex'] = dict(cur, **{k: cx[k] for k in ('enabled', 'max_runs', 'proactive', 'workorder', 'workorder_max', 'command', 'repair', 'writer') if k in cx})
        if 'workorder_reuse' in cx: d['codex']['workorder_reuse'] = bool(cx['workorder_reuse'])
        if 'helpers' in cx: d['codex']['helpers'] = __import__('nightshift_helpers').clean(cx['helpers'], d['codex'])
    if 'nie' in body:
        level = body['nie']
        if level not in NIE_LEVELS: raise ValueError('NIE: kies uit, meekijken of helpen')
        f = Path(home) / 'nie.json'
        if NIE_LEVELS[level]: atomic_json(f, NIE_LEVELS[level])
        else: f.unlink(missing_ok=True)
    if policy: atomic_json(Path(home) / cm.FILE, policy)
    if d: save_draft(home, d)
    return settings(home)

def _helper_ctx(home):
    d = draft(home); cx = d.get('codex') or {}; cmd = cx.get('command') or ''
    try: exe = find_codex(cmd or None)
    except Exception: exe = None
    return cx, (str(exe) if exe else None)

def helpers_view(home, refresh=False):
    """Fresh status of every account (for the Vernieuwen button and the check after signing in)."""
    import nightshift_helpers as hp
    cx, exe = _helper_ctx(home)
    rows = hp.status(cx, codex_exe=exe, refresh=refresh)
    try:   # 16-12 owner: the side panel shows every account and which Codex login Night Shift uses now
        import nightshift_codex_models as cm
        now, _env, _notes = cm.pick_account(home, cx); floor = max(cm.SWITCH_AT, cm.settings(home).get('reserve') or 0)
    except Exception: now, floor = None, None
    return {'helpers': rows, 'codex_now': now, 'switch_at': floor}

def helper_add(home, kind, name, extra=None, key=None):
    """Add a ChatGPT, Claude or OpenAI-compatible account (own folder). It starts switched off until the owner switches it on."""
    import nightshift_helpers as hp
    cx, _ = _helper_ctx(home)
    accts, entry = hp.add_account(cx, str(kind or ''), str(name or ''), extra, key)
    save_draft(home, {'codex': dict(cx, accounts=accts)})
    if entry['kind'] == 'api':
        return dict(helpers_view(home), ok=True, added=entry['id'], message=f'API "{entry["label"]}" toegevoegd ({entry["model"]}). Klik op Testen en vink hem dan aan.')
    if entry['kind'] == 'claude': hp.install_statusline(hp.account_dir(entry))  # its own folder: limits become visible once used
    return dict(helpers_view(home), ok=True, added=entry['id'], message=f'Account "{entry["label"]}" toegevoegd. Klik op Inloggen om het te koppelen.')

def helper_remove(home, helper):
    import nightshift_helpers as hp
    cx, _ = _helper_ctx(home)
    name = hp.label(helper, cx); accts = hp.remove_account(cx, str(helper or ''))
    save_draft(home, {'codex': dict(cx, accounts=accts, helpers=[h for h in (cx.get('helpers') or []) if h != helper])})
    return dict(helpers_view(home), ok=True, message=f'Account "{name}" en zijn login op deze pc zijn verwijderd.')

def helper_api_update(home, helper, extra=None, key=None):
    import nightshift_helpers as hp
    cx, _ = _helper_ctx(home)
    save_draft(home, {'codex': dict(cx, accounts=hp.update_api(cx, str(helper or ''), extra or {}, key))})
    return dict(helpers_view(home), ok=True, message='API-instellingen opgeslagen.')

def helper_api_models(home, helper=None, base_url=None, key=None):
    """Model ids the service offers: with the stored key of an account, or with a URL and key typed in the add form (not stored)."""
    import nightshift_helpers as hp, nightshift_openai as api
    cx, _ = _helper_ctx(home)
    if helper:
        acc = hp.resolve(str(helper), cx)
        if not acc or acc['kind'] != 'api': raise ValueError('Onbekend API-account.')
        base_url, key = acc['base_url'], api.read_key(hp.account_dir(acc))
    if not key: raise ValueError('Vul eerst de API-sleutel in.')
    try: return {'ok': True, 'models': api.list_models(base_url, key)[:500]}
    except api.ApiError as e: raise ValueError(f'Modellen ophalen mislukt: {e}') from None

def helper_api_test(home, helper):
    """One tiny request (counts against the budget): proves URL, key and model."""
    import nightshift_helpers as hp, nightshift_openai as api
    cx, _ = _helper_ctx(home); acc = hp.resolve(str(helper or ''), cx)
    if not acc or acc['kind'] != 'api': raise ValueError('Onbekend API-account.')
    folder = hp.account_dir(acc); key = api.read_key(folder)
    if not key: raise ValueError('Er is geen sleutel opgeslagen.')
    try: reply, tin, tout = api.test(acc['base_url'], key, acc['model'])
    except api.ApiError as e: return {'ok': False, 'message': f'{acc["label"]} werkt niet: {e}'}
    api.record(folder, acc, 'test', tin, tout)
    return {'ok': True, 'message': f'{acc["label"]} werkt: {acc["model"]} antwoordde "{reply}" ({tin + tout} tokens).'}

def helper_logout(home, helper):
    import nightshift_helpers as hp
    cx, exe = _helper_ctx(home)
    if not hp.resolve(helper, cx): raise ValueError('onbekend account')
    msg = hp.logout(helper, exe, cx)
    return dict(helpers_view(home, refresh=True), ok=True, message=msg)

def helper_login(home, helper):
    """Open a terminal where the owner signs in to one account themselves."""
    import nightshift_helpers as hp
    cx, exe = _helper_ctx(home)
    if not hp.resolve(helper, cx): raise ValueError('onbekend account')
    if hp.kind(helper, cx) == 'api': raise ValueError('Een API heeft geen inlogvenster: vul de sleutel in bij Wijzigen.')
    hp.open_login(helper, exe, cx)
    if hp.kind(helper, cx) == 'codex':
        return {'ok': True, 'message': f'Er is een venster geopend voor {hp.label(helper, cx)} met een link en een code. Open de link in een privévenster (Ctrl+Shift+N), '
                'log in met het mailadres dat bij dit account hoort en vul de code in. Dit scherm ziet het daarna vanzelf.'}
    return {'ok': True, 'message': f'Er is een venster geopend om in te loggen bij {hp.label(helper, cx)}. Log in met het juiste account; dit scherm ziet het daarna vanzelf.'}

def codex_test(command=''):
    """Is Codex reachable? (version only; never logs in or installs)."""
    import subprocess
    exe = find_codex(command or None)
    if not exe: return {'ok': False, 'message': 'Codex niet gevonden. Vul het pad naar codex(.cmd) in.'}
    try:
        r = subprocess.run([str(exe), '--version'], capture_output=True, text=True, timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return {'ok': r.returncode == 0, 'path': str(exe), 'message': (r.stdout or r.stderr).strip()[:300]}
    except (OSError, subprocess.SubprocessError) as e: return {'ok': False, 'path': str(exe), 'message': str(e)[:300]}


# ---------------------------------------------------------------- Quality Center / Screenshot Studio
import re as _re
_TEST_LINE = _re.compile(r'^\s*[ℹ#]\s*(tests|pass|fail|skipped|todo|cancelled)\s+(\d+)', _re.M)

def _tail(p, n=6000):
    try: data = Path(p).read_bytes()
    except OSError: return ''
    return data[-n:].decode('utf-8', errors='replace')

def _int_file(p):
    try: return int(Path(p).read_text(encoding='utf-8').strip())
    except (OSError, ValueError): return None

def _float_file(p):
    try: return round(float(Path(p).read_text(encoding='utf-8').strip()), 1)
    except (OSError, ValueError): return None

def quality(control, rid):
    """Per cycle: build, tests (counts from the node test reporter), browser QA per route/viewport, criteria and review.
    Read from qa-runs/NNN and events; nothing is re-run."""
    import nightshift_health as nh
    run = control.run_dir(rid); events = nh.read_events(run)
    crit = {}; review = {}
    for e in events or []:
        n = e.get('cycle')
        if e.get('type') == 'criteria' and n is not None: crit[n] = {k: e.get(k) for k in ('passed', 'total', 'failing', 'results') if k in e}
        if e.get('type') in ('review', 'visual_review') and n is not None:
            review.setdefault(n, []).append({k: e.get(k) for k in ('accepted', 'remaining', 'summary', 'reasoning', 'model', 'confirm', 'error') if k in e})
    out = []
    for d in sorted((run / 'qa-runs').glob('[0-9][0-9][0-9]')):
        n = int(d.name); b = d / 'build'; row = {'cycle': n, 'steps': {}}
        for step in ('build', 'typecheck', 'test'):
            if (b / f'{step}.rc').exists() or (b / f'{step}.log').exists():
                log = _tail(b / f'{step}.log')
                counts = {k: int(v) for k, v in _TEST_LINE.findall(log)} if step == 'test' else {}
                row['steps'][step] = {'rc': _int_file(b / f'{step}.rc'), 'seconds': _float_file(b / f'{step}.sec'), 'log_tail': log[-2500:], 'counts': counts}
        qa = _json_safe(d / 'output' / 'qa.json')
        if qa:
            row['qa'] = {'ok': qa.get('ok'), 'mode': qa.get('mode'), 'errors': (qa.get('errors') or [])[:60], 'warnings': (qa.get('warnings') or [])[:60],
                         'duration_ms': qa.get('durationMs'), 'http': qa.get('http'),
                         'routes': [{k: r.get(k) for k in ('route', 'viewport', 'status', 'title', 'h1', 'overflow', 'missingAlt', 'textLength', 'bytes', 'loadMs', 'consoleErrors', 'canvas', 'webgl', 'screenshot', 'visible')}
                                    for r in qa.get('routes') or []]}
        row['criteria'] = crit.get(n); row['review'] = review.get(n)
        out.append(row)
    return {'run': rid, 'cycles': out}

def _json_safe(p):
    try: return json.loads(Path(p).read_text(encoding='utf-8'))
    except (OSError, ValueError): return None

_SHOT = _re.compile(r'^(\d+)-+(.*?)-*(desktop|mobile|tablet|ultrawide|[a-z]+)\.png$')
def screenshots(control, rid):
    """Every browser-QA screenshot by cycle, grouped by page and viewport so the studio can compare cycles."""
    run = control.run_dir(rid); shots = []
    for d in sorted((run / 'qa-runs').glob('[0-9][0-9][0-9]')):
        folder = d / 'output' / 'screenshots'
        if not folder.is_dir(): continue
        for p in sorted(folder.glob('*.png')):
            m = _SHOT.match(p.name)
            page = (m.group(2).strip('-').replace('--', '/') if m else p.stem) or '/'
            shots.append({'cycle': int(d.name), 'file': p.relative_to(run).as_posix(), 'name': p.name, 'page': '/' + page.strip('/') + ('/' if page.strip('/') else ''),
                          'viewport': m.group(3) if m else '', 'bytes': p.stat().st_size})
    return {'run': rid, 'shots': shots, 'pages': sorted({s['page'] for s in shots}), 'viewports': sorted({s['viewport'] for s in shots}), 'cycles': sorted({s['cycle'] for s in shots})}


# ---------------------------------------------------------------- Codex: decisions and what was sent (read-only)
_CODEX_DIRS = ('codex', 'feedback/chat-codex')
def _rel(run, p):
    p = Path(p)
    try: return (p if p.is_absolute() else run / p).resolve().relative_to(run.resolve()).as_posix()
    except (ValueError, OSError): return None

def _exists(run, rel):
    return rel if rel and (run / rel).is_file() else None

def _codex_steps(jsonl, limit=60):
    """Commands and messages from a `codex exec --json` stream: what Codex looked at and said."""
    out = []
    try: lines = Path(jsonl).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError: return out
    for ln in lines:
        try: e = json.loads(ln)
        except ValueError: continue
        it = e.get('item') or {}
        if e.get('type') != 'item.completed': continue
        if it.get('type') == 'command_execution':
            out.append({'kind': 'commando', 'text': str(it.get('command') or '')[:600], 'rc': it.get('exit_code')})
        elif it.get('type') == 'agent_message':
            out.append({'kind': 'bericht', 'text': str(it.get('text') or '')[:1500]})
        elif it.get('type') in ('reasoning', 'file_change', 'web_search', 'mcp_tool_call'):
            out.append({'kind': it.get('type'), 'text': str(it.get('text') or it.get('query') or it.get('changes') or '')[:600]})
    return out[-limit:]

def microtask_view(control, rid):
    """17-12 owner: microtask telemetry for Mission Control: plans per cycle, each task's status and attempts, Diff Guard and reviewer
    catches, overrides, sandbox preflight, unproven acceptance tests, the run measures (tx-metrics.json) and the engine identity."""
    import nightshift_health as nh
    run = control.run_dir(rid); events = nh.read_events(run) or []
    cycles = {}; engine = None; preflight = None; gate = []
    def cyc(n): return cycles.setdefault(n, {'cycle': n, 'source': None, 'tasks': [], 'plan_problems': [], 'rollbacks': [], 'reviews': [], 'overrides': [], 'tests': [], 'summary': None})
    for e in events:
        k = e.get('type'); n = e.get('cycle')
        if k == 'engine': engine = {x: e.get(x) for x in ('t', 'commit', 'verified', 'files_checked', 'mismatch', 'missing', 'last_deploy', 'versions', 'config')}
        elif k == 'sandbox_preflight': preflight = {'t': e.get('t'), 'tools': e.get('tools'), 'raw': e.get('raw')}
        elif k == 'gate_unproven': gate.append({'t': e.get('t'), 'cycle': n, 'session': e.get('session'), 'unproven': e.get('unproven')})
        elif k == 'microtask_plan':
            c = cyc(n); c['source'] = e.get('source')
            if e.get('ok'): c['tasks'] = [{'task_id': x.get('task_id'), 'objective': x.get('objective'), 'files': x.get('allowed_files'), 'tests': x.get('acceptance_tests'),
                                           'dependencies': x.get('dependencies'), 'max_attempts': x.get('max_attempts'), 'status': 'PENDING', 'attempts': 0, 'failures': []} for x in e.get('tasks') or []]
            else: c['plan_problems'] = e.get('problems') or []
        elif k == 'architect': cyc(n)['architect'] = {'ok': e.get('ok'), 'seconds': e.get('seconds'), 'problems': e.get('problems')}
    current = None; running = None; own = ('microtask', 'microtask_test', 'micro_review', 'microtask_override', 'microtask_split', 'tx', 'tx_override')
    for e in events:   # task outcomes follow their plan in the event stream
        k = e.get('type')
        if k == 'cycle_start': current, running = None, e.get('cycle')   # 18-12: work of a cycle without a plan was shown under the plan before it
        if k == 'microtask_plan' and e.get('ok'): current = cycles.get(e.get('cycle'))
        if current is None and running is not None and k in own and (k != 'tx' or e.get('outcome') == 'rolled_back'): current = cyc(running)
        if current is None: continue
        if k == 'microtask_split':
            old = next((n for n, x in enumerate(current['tasks']) if x['task_id'] == e.get('task')), None)
            if old is not None:
                current['tasks'][old]['status'] = 'SPLIT'
                current['tasks'][old + 1:old + 1] = [{'task_id': x.get('task_id'), 'objective': x.get('objective'), 'files': x.get('allowed_files'), 'tests': x.get('acceptance_tests'), 'dependencies': x.get('dependencies'), 'max_attempts': x.get('max_attempts'), 'status': 'PENDING', 'attempts': 0, 'failures': []} for x in e.get('into') or []]
        task = next((x for x in current['tasks'] if x['task_id'] == e.get('task')), None)
        if k == 'microtask' and task:
            o = e.get('outcome')
            if o == 'failed': task['attempts'] = e.get('attempt') or task['attempts'] + 1; task['failures'].append(f"{e.get('failure')}: {'; '.join(map(str, e.get('details') or []))[:300]}")
            else:
                task['status'] = {'parked': 'FAILED'}.get(o, o); task['attempts'] = e.get('attempts') or task['attempts']
                task.update({x: e.get(x) for x in ('why', 'seconds', 'tokens', 'overridden', 'escalate') if e.get(x) is not None})
                if o == 'parked': task['failures'].append(str(e.get('failure') or e.get('why') or ''))
        elif k == 'microtask_test': current['tests'].append({'task': e.get('task'), 'test': e.get('test'), 'status': e.get('status') or ('PASSED' if e.get('ok') else 'FAILED'), 'detail': e.get('detail')})
        elif k == 'micro_review': current['reviews'].append({'task': e.get('task'), 'path': e.get('path'), 'ok': e.get('ok'), 'verdict': e.get('verdict'), 'problems': e.get('problems') or ([e['reason']] if e.get('reason') else [])})
        elif k == 'microtask_override': current['overrides'].append({'task': e.get('task'), 'what': e.get('what')})
        elif k == 'tx' and e.get('outcome') == 'rolled_back': current['rollbacks'].append({'step': e.get('step'), 'kinds': e.get('kinds'), 'findings': e.get('findings')})
        elif k == 'tx_override': current['overrides'].append({'what': '+'.join(e.get('kinds') or []), 'step': e.get('step')})
    for k in ('tx_cycle',):
        for e in events:
            if e.get('type') == k and e.get('cycle') in cycles: cycles[e['cycle']]['summary'] = {x: e.get(x) for x in ('total', 'accepted', 'rolled_back', 'guard', 'targeted_runs', 'regressions')}
    return {'metrics': _json_safe(run / 'tx-metrics.json'), 'strategies': _json_safe(run / 'nie-strategies.json'), 'preflight': preflight or _json_safe(run / 'sandbox-preflight.json'),
            'engine': engine, 'gate': gate[-20:], 'cycles': [cycles[k] for k in sorted(cycles, key=lambda x: (x is None, x or 0))][-40:]}


def codex_view(control, rid):
    """Every Codex decision in a run, as V1.1 showed them in its Codex tab, plus the exact files: what was sent to Codex,
    what Codex answered, and the prompt Night Shift built from it for the local model."""
    import nightshift_health as nh
    run = control.run_dir(rid); events = nh.read_events(run) or []
    cfg = _json_safe(run / 'config.json') or {}; cx = cfg.get('codex') or {}
    items = []; used = set()
    def files(**kw):
        out = {k: _exists(run, v) for k, v in kw.items()}
        used.update(v for v in out.values() if v)
        return {k: v for k, v in out.items() if v}
    verified = {}
    for e in events:
        if e.get('type') == 'codex_advice' and e.get('status') != 'pending': verified[e.get('cycle')] = {'status': e.get('status'), 'verification': e.get('verification')}
    role = next(({'model': e.get('model'), 'ok': e.get('ok'), 'version': e.get('version'), 'error': e.get('error')} for e in events if e.get('type') == 'model_role' and e.get('role') == 'escalation' and e.get('model') == 'codex'), None)
    for e in events:
        k = e.get('type'); n = e.get('cycle')
        if k == 'workorder' and e.get('what') != 'start':
            base = f'codex/workorder-cycle-{int(n or 0):03d}'
            items.append({'kind': 'werkorder', 't': e.get('t'), 'cycle': n, 'session': e.get('session'), 'ok': e.get('ok'), 'seconds': e.get('seconds'),
                          'summary': e.get('summary') or e.get('error') or '', 'error': e.get('error'), 'steps': e.get('step_list') or [], 'ranges': e.get('ranges') or {},
                          'chars': e.get('chars'), 'model': e.get('model'), 'model_why': e.get('model_why'), 'models': e.get('models') or [], 'mcp': e.get('mcp'), 'adapter': e.get('adapter'), 'adapter_why': e.get('adapter_why'), 'adapters': e.get('adapters') or [],
                          'files': files(sent=base + '.sent.md', answer=base + '.md', local_prompt=_rel(run, e['prompt']) if e.get('prompt') else base + '.prompt.md')})
        elif k == 'codex' and e.get('what') != 'start':
            base = f'codex/cycle-{int(n or 0):03d}'
            f = files(sent=base + '-brief.md', answer=base + '-summary.md', stream=base + '.jsonl', stderr=base + '.stderr.log')
            items.append({'kind': 'herstel', 't': e.get('t'), 'cycle': n, 'session': e.get('session'), 'ok': e.get('ok'), 'seconds': e.get('seconds'), 'rc': e.get('rc'),
                          'summary': e.get('summary') or e.get('failure') or '', 'error': e.get('failure') or None, 'changed': e.get('files') or [], 'reverted': e.get('reverted') or [],
                          'placeholders': e.get('placeholders') or [], 'usage': e.get('usage') or {}, 'run_no': e.get('run'), 'verified': verified.get(n),
                          'codex_steps': _codex_steps(run / f['stream']) if f.get('stream') else [], 'files': f})
        elif k == 'design_brief':
            items.append({'kind': 'ontwerpbrief', 't': e.get('t'), 'cycle': n, 'session': e.get('session'), 'ok': True, 'summary': f"Ontwerpbrief geschreven: {e.get('path')}", 'target': e.get('path'), 'files': {}})
    folder = run / 'codex'
    for p in sorted(folder.glob('docs-*.md')) if folder.is_dir() else []:
        if p.name.endswith('.sent.md'): continue
        m = _re.match(r'docs-(.+)-(\d{6})\.md$', p.name)
        kind = m.group(1) if m else 'docs'
        try: text = p.read_text(encoding='utf-8', errors='replace')
        except OSError: text = ''
        written = _re.findall(r'^=== FILE: (.+?) ===', text, _re.M)
        items.append({'kind': 'documentatie', 't': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(p.stat().st_mtime)), 'cycle': None, 'session': None, 'ok': bool(text.strip()),
                      'doc_kind': kind, 'summary': ('Codex schreef: ' + ', '.join(written)) if written else text[:400], 'written': written,
                      'files': files(sent=p.with_name(p.stem + '.sent.md').relative_to(run).as_posix(), answer=p.relative_to(run).as_posix())})
    chat = run / 'feedback' / 'chat-codex'
    for p in sorted(x for k in ('antwoord', 'sessie', 'resultaat') for x in chat.glob(k + '-*.md')) if chat.is_dir() else []:
        if p.name.endswith(('.sent.md', '.prompt.md')): continue
        try: text = p.read_text(encoding='utf-8', errors='replace')
        except OSError: text = ''
        items.append({'kind': 'vraag', 't': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(p.stat().st_mtime)), 'cycle': None, 'session': None, 'ok': bool(text.strip()),
                      'summary': text[:600], 'files': files(sent=p.with_name(p.stem + '.sent.md').relative_to(run).as_posix(), answer=p.relative_to(run).as_posix(),
                                                            stderr=p.with_suffix('.log').relative_to(run).as_posix())})
    items.sort(key=lambda x: str(x.get('t') or ''))
    allfiles = []
    for d in _CODEX_DIRS:
        base = run / d
        for p in sorted(base.rglob('*')) if base.is_dir() else []:
            if p.is_file(): allfiles.append({'path': p.relative_to(run).as_posix(), 'bytes': p.stat().st_size, 'linked': p.relative_to(run).as_posix() in used})
    st = _json_safe(run / 'state.json') or {}
    sid = (st.get('session') or {}).get('id')
    scoped = bool(cx.get('per_session') and sid)
    usage = (st.get('session_budgets') or {}).get(sid,{}) if scoped else st
    return {'run': rid, 'role': role, 'items': items, 'files': allfiles,
            'config': {'enabled': bool(cx.get('enabled')), 'workorder': cx.get('workorder', True) is not False, 'proactive': bool(cx.get('proactive')), 'docs': cx.get('docs', True) is not False,
                       'per_session': scoped, 'repair': cx.get('repair') or 'advies', 'max_runs': cx.get('max_runs'), 'workorder_max': cx.get('workorder_max') or 30, 'docs_max': cx.get('docs_max') or 40},
            'used': {'herstel': usage.get('codex_runs'), 'werkorder': usage.get('codex_workorders'), 'documentatie': st.get('codex_docs')},
            'note': 'Wat naar Codex ging wordt sinds 11-12-2026 bewaard (*.sent.md); oudere werkorders en documentatie hebben alleen het antwoord. Hersteladvies had altijd al de brief.'}

def codex_file(control, rid, rel):
    run = control.run_dir(rid)
    rel = str(rel or '').replace('\\', '/')
    p = (run / rel).resolve()
    if not any(p.is_relative_to((run / d).resolve()) for d in _CODEX_DIRS) or not p.is_file(): raise FileNotFoundError('bestand niet gevonden')
    data = p.read_bytes(); cut = len(data) > 600_000
    return {'path': p.relative_to(run.resolve()).as_posix(), 'bytes': len(data), 'truncated': cut, 'text': data[:600_000].decode('utf-8', errors='replace')}


# ---------------------------------------------------------------- result to the target folder (adopt / restore / copy)
def _not_running(control, rid):
    act = control.active()
    if act and Path(str(act)).name == Path(control.run_dir(rid)).name: raise RuntimeError('Deze run loopt nog. Stop hem eerst (of wacht tot hij klaar is).')

def adopt_plan(control, rid):
    """What "Overnemen in doelmap" would do (nightshift_adopt.plan), without changing anything. A run that started
    without a source folder (scaffold) cannot be adopted: then copying the candidate to a new folder is offered."""
    import nightshift_adopt as ad
    run = control.run_dir(rid); cfg = _json_safe(run / 'config.json') or {}
    act = control.active(); running = bool(act and Path(str(act)).name == run.name)
    base = {'run': rid, 'running': running, 'workdir': str(Path(cfg['project']) if cfg.get('direct_work') and cfg.get('project') else run / 'candidate'),
            'direct_work': bool(cfg.get('direct_work')), 'adopted': _json_safe(run / 'ADOPTED.json')}
    if cfg.get('direct_work'):
        return dict(base, origin=cfg.get('project'), steps=[], errors=['Deze run schreef direct in de projectmap; overnemen is niet nodig.'], warnings=[], ready=False,
                    can_copy=bool(cfg.get('project')) and Path(cfg['project']).is_dir())
    try: info = ad.plan(control, rid)
    except ad.AdoptError as e:
        return dict(base, origin=cfg.get('project') or '', steps=[], errors=[str(e)], warnings=[], ready=False, can_copy=(run / 'candidate').is_dir())
    if running: info['errors'] = ['Deze run loopt nog. Stop hem eerst; daarna kun je overnemen.'] + info['errors']; info['ready'] = False
    return dict(base, **info, can_copy=(run / 'candidate').is_dir())

def adopt_run(control, rid, force, progress):
    import nightshift_adopt as ad
    _not_running(control, rid)
    try: return ad.adopt(control, rid, force=force, log=progress)
    except ad.AdoptError as e: raise RuntimeError(str(e))

def restore_run(control, rid, progress):
    import nightshift_adopt as ad
    _not_running(control, rid)
    try: return ad.restore(control, rid, log=progress)
    except ad.AdoptError as e: raise RuntimeError(str(e))

def copy_candidate(control, rid, target, progress):
    """Copy the work folder (candidate, or the project folder for a direct-work run) to a NEW (or empty) folder; never overwrites.
    Leaves out .git and regenerable folders."""
    import shutil, nightshift_adopt as ad
    _not_running(control, rid)
    run = control.run_dir(rid); cfg = _json_safe(run / 'config.json') or {}
    src = Path(cfg['project']) if cfg.get('direct_work') and cfg.get('project') else run / 'candidate'
    if not src.is_dir(): raise FileNotFoundError(str(src))
    dest = Path(str(target or '').strip())
    if not dest.is_absolute(): raise ValueError('Kies een volledige doelmap.')
    dest = dest.resolve(); runs = Path(control.runs).resolve()
    if dest == runs or runs in dest.parents: raise ValueError('De doelmap mag niet in de Runs-map liggen.')
    if dest == src.resolve() or src.resolve() in dest.parents: raise ValueError('De doelmap mag niet in de werkmap zelf liggen.')
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())): raise ValueError(f'{dest} bestaat al en is niet leeg; kies een nieuwe map.')
    progress(f'Kopiëren naar {dest} (zonder .git, node_modules en dist)…')
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns('.git', '.nightshift-no-hooks', *ad.HEAVY), dirs_exist_ok=True)
    n = sum(1 for p in dest.rglob('*') if p.is_file())
    progress(f'Klaar: {n} bestanden.')
    return {'target': str(dest), 'files': n}

def open_folder(control, rid, which='work'):
    """Open the work folder, the target folder or the run folder in Explorer (local machine only)."""
    run = control.run_dir(rid); cfg = _json_safe(run / 'config.json') or {}
    p = {'work': Path(cfg['project']) if cfg.get('direct_work') and cfg.get('project') else run / 'candidate',
         'target': Path(cfg.get('project') or ''), 'run': run}.get(which)
    if p is None or not str(p) or not p.is_dir(): raise FileNotFoundError(str(p or which))
    if hasattr(os, 'startfile'): os.startfile(str(p))  # noqa: S606 - local folder, chosen from run config
    return {'opened': str(p)}


# ---------------------------------------------------------------- live preview of the built site (as V1.1 "Open live website")
def preview_source(control, rid):
    """The last build that passed QA, else the last build that succeeded (with QA errors). Must lie inside the run folder."""
    run = control.run_dir(rid); st = _json_safe(run / 'state.json') or {}
    good, last = st.get('last_good_dist'), st.get('last_build_dist')
    for raw, which in ((good, 'good'), (last, 'build')):
        if raw and Path(raw).is_dir():
            p = Path(raw).resolve()
            if p.is_relative_to(run.resolve()): return p, which
    return None, None

def local_client(addr):
    import ipaddress
    try: a = ipaddress.ip_address(str(addr).split('%')[0])
    except ValueError: return False
    if getattr(a, 'ipv4_mapped', None): a = a.ipv4_mapped
    return a.is_loopback or a.is_private or a.is_link_local

def lan_ip():
    """This pc's address on the home network (the one a phone uses), or None. A UDP connect sends no packet; it only asks
    Windows which interface would be used."""
    import socket, ipaddress
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 9)); ip = s.getsockname()[0]   # default-route interface; UDP connect sends nothing
    except OSError: return None
    finally: s.close()
    try: a = ipaddress.ip_address(ip)
    except ValueError: return None
    return ip if a.is_private and not a.is_loopback else None

class Preview:
    """One static server per run (random port), no directory listings, nothing outside the build folder.
    16-12 owner: also reachable from a phone on the home network ("ik woon alleen": no key, no time limit). It answers only
    loopback and private-network addresses (10/8, 172.16/12, 192.168/16, link-local), never a public address."""
    TYPES = {'.glb': 'model/gltf-binary', '.gltf': 'model/gltf+json', '.wasm': 'application/wasm', '.webp': 'image/webp', '.avif': 'image/avif', '.mjs': 'text/javascript'}
    def __init__(self): self.lock = threading.Lock(); self.servers = {}
    def info(self, control, rid):
        p, which = preview_source(control, rid); srv = self.servers.get(rid)
        return {'available': bool(p), 'which': which, 'dir': str(p) if p else None,
                'label': {'good': 'laatste build die de controle volledig haalde', 'build': 'laatste geslaagde build (nog met QA-fouten)'}.get(which),
                'url': f'http://127.0.0.1:{srv[0].server_port}/' if srv and srv[1] == str(p) else None,
                'lan_url': f'http://{lan_ip()}:{srv[0].server_port}/' if srv and srv[1] == str(p) and lan_ip() else None}
    def start(self, control, rid):
        import functools, http.server
        p, which = preview_source(control, rid)
        if not p: raise FileNotFoundError('Nog geen geslaagde build beschikbaar.')
        with self.lock:
            old = self.servers.get(rid)
            if old and old[1] == str(p): return self.info(control, rid)
            if old: old[0].shutdown(); old[0].server_close()
            root = p
            class Handler(http.server.SimpleHTTPRequestHandler):
                extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, **Preview.TYPES}
                def log_message(self, *a): pass
                def list_directory(self, path): self.send_error(403); return None
                def send_head(self):
                    if not local_client(self.client_address[0]): self.send_error(403); return None
                    f = Path(self.translate_path(self.path))
                    if not f.resolve().is_relative_to(root): self.send_error(403); return None
                    return super().send_head()
                def end_headers(self):
                    self.send_header('Cache-Control', 'no-store'); super().end_headers()
            srv = http.server.ThreadingHTTPServer(('0.0.0.0', 0), functools.partial(Handler, directory=str(p)))
            threading.Thread(target=srv.serve_forever, daemon=True, name=f'preview-{rid}').start()
            self.servers[rid] = (srv, str(p))
        return self.info(control, rid)
    def stop_all(self):
        with self.lock:
            for srv, _ in self.servers.values():
                try: srv.shutdown(); srv.server_close()
                except OSError: pass
            self.servers.clear()


# ---------- 16-12 owner: changed files per cycle, like Explorer ----------
_STATUS = {'A': 'nieuw', 'M': 'gewijzigd', 'D': 'verwijderd', 'R': 'hernoemd', 'C': 'gekopieerd', 'T': 'type gewijzigd', '?': 'nieuw'}


def _cycle_range(control, rid, n):
    """(workdir, base, head, live) for cycle n, measured like the worker's own diff_stat: from the commit of the
    previous cycle (or the run's start commit) to this cycle's commit. The running cycle (no record yet): from the
    last cycle commit to the working tree, so you see what is changing now."""
    run = control.run_dir(rid); cfg = control.config(rid); st = control.state(rid)
    work = project_workdir(run, cfg)
    if not (work / '.git').is_dir(): raise ValueError('De projectmap met Git ontbreekt.')
    def rec(k):
        f = run / f'cycle-{k:03d}.json'
        try: return json_read(f) if f.is_file() else None
        except (OSError, ValueError): return None
    prev = None
    for k in range(n - 1, -1, -1):
        r = rec(k)
        if r and r.get('commit'): prev = r['commit']; break
    prev = prev or st.get('start_commit') or st.get('baseline')
    own = rec(n)
    if own is None:
        return work, (st.get('last_commit') or prev or 'HEAD'), None, True
    head = own.get('commit')
    if not head: return work, None, None, False
    return work, prev or '4b825dc642cb6eb9a060e54bf8d69288fbee4904', head, False   # no start known: the empty tree


def cycle_files(control, rid, n):
    from nightshift import git, Halt
    work, base, head, live = _cycle_range(control, rid, int(n))
    if base is None: return {'cycle': int(n), 'live': False, 'commit': None, 'files': []}
    rng = [base] + ([head] if head else [])
    try:
        num = git(work, '-c', 'core.quotepath=false', 'diff', '--numstat', '-M', '-z', *rng)
        names = git(work, '-c', 'core.quotepath=false', 'diff', '--name-status', '-M', '-z', *rng)
        untracked = git(work, 'ls-files', '--others', '--exclude-standard', '-z') if live else ''
        when = git(work, 'show', '-s', '--format=%cI', head) if head else ''
    except Halt as e:
        raise ValueError(str(e)[:300])
    # name-status -z: STATUS\0path\0 (renames: STATUS\0old\0new\0)
    stat = {}; parts = names.split('\0'); i = 0
    while i < len(parts):
        code = parts[i]
        if not code: i += 1; continue
        if code[0] in 'RC' and i + 2 < len(parts): stat[parts[i + 2]] = (code[0], parts[i + 1]); i += 3
        elif i + 1 < len(parts): stat[parts[i + 1]] = (code[0], None); i += 2
        else: break
    counts = {}; parts = num.split('\0'); i = 0
    while i < len(parts):
        row = parts[i]
        if not row: i += 1; continue
        cols = row.split('\t')
        if len(cols) == 3 and cols[2]: counts[cols[2]] = (cols[0], cols[1]); i += 1
        elif len(cols) == 3 and i + 2 < len(parts): counts[parts[i + 2]] = (cols[0], cols[1]); i += 3   # rename: a\tb\t\0old\0new
        else: i += 1
    for path in [x for x in untracked.split('\0') if x]:
        stat.setdefault(path, ('?', None))
    files = []
    for path, (code, old) in sorted(stat.items()):
        add, rem = counts.get(path, ('', ''))
        if live and code == 'M' and add == '0' and rem == '0': continue   # stat-only (line endings, touched): nothing really changed
        binary = add == '-'
        if code == '?' and not add:
            try: add = str(sum(1 for _ in (work / path).open('rb'))) if (work / path).stat().st_size < 4_000_000 else ''
            except OSError: add = ''
        disk = work / path
        try: st = disk.stat(); size, mtime = st.st_size, time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(st.st_mtime))
        except OSError: size, mtime = None, None
        folder, _, name = path.rpartition('/')
        files.append({'path': path, 'name': name, 'folder': folder, 'status': _STATUS.get(code, code), 'code': code, 'old': old,
                      'added': None if binary or add == '' else int(add), 'deleted': None if binary or rem in ('', '-') else int(rem),
                      'binary': binary, 'size': size, 'modified': mtime})
    return {'cycle': int(n), 'live': live, 'commit': head, 'committed': when or None, 'files': files}


def cycle_file_diff(control, rid, n, path, limit=400_000):
    from nightshift import git, Halt
    if not isinstance(path, str) or not path or path.startswith(('/', '\\')) or '..' in path.replace('\\', '/').split('/'):
        raise ValueError('Ongeldig pad.')
    work, base, head, live = _cycle_range(control, rid, int(n))
    if base is None: return {'path': path, 'diff': ''}
    try:
        text = git(work, 'diff', '-M', '--no-ext-diff', '--no-textconv', base, *([head] if head else []), '--', path)
        if not text and live and (work / path).is_file():   # untracked new file: show it as all added
            body = (work / path).read_bytes()[:limit]
            text = '' if b'\0' in body[:8000] else 'nieuw bestand\n' + '\n'.join('+' + l for l in body.decode('utf-8', 'replace').splitlines())
    except Halt as e:
        raise ValueError(str(e)[:300])
    return {'path': path, 'diff': text[:limit], 'truncated': len(text) > limit}
