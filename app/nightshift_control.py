"""Night Shift V1.0 control layer: one set of operations used by the UI, the local HTTP API and the nsctl CLI.
Runs, sessions, approvals, resume, the ideas queue. No tkinter, unit-testable (home folder configurable)."""
from __future__ import annotations
import datetime, json, os, re, secrets, shutil, subprocess, sys, time, uuid
from pathlib import Path

import nightshift_mcp as mcp
import nightshift_profiles as pr
import nightshift_sessions as sess
from nightshift import (project_workdir, VERSION, GOAL_LIMIT, MAX_HOURS, MAX_CYCLES, MAX_ACTIONS, atomic_json, json_read, parse_packages, process_alive, routes_list)

TERMINAL = {'CANDIDATE_READY', 'BLOCKED', 'ERROR', 'STOPPED', 'LIMIT'}
LIVE = {'RUNNING', 'STARTING'}
RESUMABLE = {'STOPPED', 'ERROR'}  # ended before the work was finished; auto_resume never touches these, only the owner does
RUN_ID_RE = re.compile(r'[0-9]{8}-[0-9]{6}-[0-9a-f]{6}')
def default_home():
    import nightshift_paths
    return nightshift_paths.home()

import threading
from nightshift import inventory, scaffold_mode, supports_asset_start, standard_npm, empty_project_folder

_recovery_lock = threading.Lock()
_approval_lock = threading.RLock()


def can_recover_start(st, cfg):
    snap = st.get('snapshot') or {}
    prof = cfg.get('profile') or {}
    return bool(st.get('status') == 'BLOCKED' and st.get('cycle') == st.get('step') == 0
                and str(st.get('message')).startswith('Dit profiel verwacht een npm-project (package.json ontbreekt)')
                and cfg.get('project') and cfg.get('allow_downloads')
                and ((snap.get('files') == 0 and standard_npm(prof))
                     or (snap.get('files') and snap.get('assets') == snap['files']
                         and not cfg.get('direct_work') and supports_asset_start(prof))))


# 16-12 owner: on STOP Night Shift writes its own agent handoff into the project (.nightshift/HANDOFF.md/.json).
# Those files are not a change by someone else, so they must not block "Verdergaan met deze run".
OWN_FILES = ('.nightshift/HANDOFF.md', '.nightshift/HANDOFF.json')


def foreign_changes(porcelain):
    """git status --porcelain lines that are not Night Shift's own handoff files."""
    rows = []
    for line in (porcelain or '').splitlines():
        parts = line.strip().split(None, 1)          # status code, then the path (git output may have lost its leading space)
        path = (parts[1] if len(parts) == 2 else '').strip().strip('"').replace('\\', '/')
        if path not in OWN_FILES: rows.append(line)
    return rows


class ControlError(Exception): pass

def validate_run_config(cfg):
    """Everything a worker would refuse, checked before a run folder is created."""
    errs = mcp.selection_errors(cfg.get("mcp", {}))
    goal = cfg.get('goal')
    if not isinstance(goal, str) or not goal.strip() or len(goal) > GOAL_LIMIT: errs.append(f'doel ontbreekt of is langer dan {GOAL_LIMIT} tekens')
    try:
        if not 0.1 <= float(cfg.get('hours') or 0) <= MAX_HOURS: errs.append(f'uren: 0,1â€“{MAX_HOURS}')
        if not 0 <= int(cfg.get('cycles') or 0) <= MAX_CYCLES: errs.append(f'cycli: 0â€“{MAX_CYCLES}')
        if not 5 <= int(cfg.get('actions') or 0) <= MAX_ACTIONS: errs.append(f'acties per cyclus: 5â€“{MAX_ACTIONS}')
        if not 2048 <= int(cfg.get('num_ctx') or 0) <= 1048576: errs.append('context: 2048â€“1048576')
        ac = int(cfg.get('auto_compact') or 0)
        if ac and not 30 <= ac <= 95: errs.append('auto-compact: 0 of 30â€“95')
    except (TypeError, ValueError): errs.append('getallen (uren, cycli, acties, context) ongeldig')
    if not isinstance(cfg.get('model'), str) or not pr.MODEL_RE.fullmatch(cfg['model']): errs.append('kies een Ollama-model')
    for role in ('reviewer', 'escalation', 'vision'):
        m = (cfg.get('models') or {}).get(role)
        if m and not pr.MODEL_RE.fullmatch(str(m)): errs.append(f'{role}-model ongeldig')
    if (cfg.get('models') or {}).get('escalation') == 'codex' and not (cfg.get('codex') or {}).get('enabled'): errs.append('Codex als reserve vraagt jouw toestemming (vinkje "Codex mag bijspringen")')
    prof = cfg.get('profile')
    if not isinstance(prof, dict): errs.append('profiel ontbreekt')
    else:
        errs += pr.validate_profile(prof)
        try: parse_packages(','.join(cfg.get('packages') or []), (prof.get('deps') or {}).get('kind') or 'none')
        except ValueError as e: errs.append(str(e))
        routes = (prof.get('qa') or {}).get('routes') or []
        if routes:
            try: routes_list('\n'.join(routes))
            except ValueError as e: errs.append(str(e))
    if cfg.get('direct_work') and not cfg.get('project'): errs.append('Direct werken vereist een projectmap')
    proj = cfg.get('project') or ''
    if proj:
        p = Path(proj)
        if not p.is_dir(): errs.append(f'bronmap bestaat niet: {proj}')
    elif not (prof or {}).get('scaffold'): errs.append('kies een bronmap (of geef een scaffold-commando om vanaf nul te beginnen)')
    for d in cfg.get('sessions') or []:
        e = sess.validate_session(d)
        if e: errs.append(f'sessie "{str(d.get("name"))[:50]}": ' + '; '.join(e))
    return errs

class Control:
    def __init__(self, home=None):
        self.home = Path(home or default_home()); self.runs = self.home / 'Runs'; self.plugins = self.home / 'plugins'
        self.queue_file = self.home / 'queue.json'; self.token_file = self.home / 'api-token.txt'
        self.worker_script = Path(__file__).with_name('nightshift.py')
        self.children = {}
    # ---------- runs ----------
    def run_dir(self, run_id):
        rid = str(run_id or '')
        if not RUN_ID_RE.fullmatch(rid) and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', rid): raise ControlError('ongeldige run-id')
        p = (self.runs / rid).resolve()
        if p.parent != self.runs.resolve() or not (p / 'config.json').is_file(): raise ControlError(f'run niet gevonden: {rid}')
        return p
    def deletion_target(self, run_id):
        target = self.run_dir(run_id)
        if self.active() == target.name:
            raise ControlError('Stop deze run voordat je hem verwijdert.')
        configs = [(p.parent.name, json_read(p)) for p in self.runs.glob('*/config.json') if p.parent != target]
        configs += [(str(item.get('label') or 'wachtrij'), item.get('config') or {}) for item in self.queue()]
        for name, cfg in configs:
            source = cfg.get('project')
            if source and Path(source).resolve().is_relative_to(target):
                raise ControlError(f'Run {name} gebruikt bestanden van deze run. Verwijder eerst het vervolg of kies daarvoor een andere projectmap.')
        return target

    def delete_run(self, run_id):
        # Move the run as one unit. Project folders outside Runs are never traversed.
        target = self.deletion_target(run_id)
        trash = self.home / 'DeletedRuns'
        trash.mkdir(parents=True, exist_ok=True)
        destination = trash / (target.name + '-' + uuid.uuid4().hex[:8])
        for delay in (0, .15, .35, .7, 1.2):
            if delay:
                time.sleep(delay)
                target = self.deletion_target(run_id)
            try:
                target.rename(destination)
                return destination
            except PermissionError as exc:
                if getattr(exc, 'winerror', None) not in (5, 32, 33):
                    raise
        raise ControlError(f'Windows blokkeert run {run_id}. Sluit geopende bestanden, editors en terminals in {target} en probeer opnieuw. Controleer bij aanhoudende problemen de schrijfrechten op Runs en DeletedRuns. De run is behouden.')

    def state(self, run_id):
        try: return json_read(self.run_dir(run_id) / 'state.json')
        except (OSError, ValueError): return {}
    def config(self, run_id):
        return json_read(self.run_dir(run_id) / 'config.json')
    def lock_info(self):
        lock = self.runs / 'active.lock'
        try: data = json_read(lock)
        except (OSError, ValueError): return None
        pid = data.get('pid'); alive = process_alive(pid)
        for child in self.children.values():   # our own child: poll() also reaps it (a killed child is otherwise a zombie that looks alive)
            if child.pid == pid: alive = child.poll() is None
        return {'run': Path(str(data.get('run') or '')).name, 'pid': pid, 'alive': alive, 'path': str(lock)}
    def active(self):
        """Run id of the running worker (lock with a live or unknown process), else None."""
        info = self.lock_info()
        if info and info['alive'] is not False: return info['run']
        for rid, child in list(self.children.items()):
            if child.poll() is None: return rid
        return None
    def list_runs(self, limit=100):
        out = []
        if not self.runs.is_dir(): return out
        active = self.active()
        for p in sorted((x for x in self.runs.iterdir() if x.is_dir() and (x / 'config.json').is_file()), reverse=True)[:limit]:
            try: cfg = json_read(p / 'config.json')
            except (OSError, ValueError): cfg = {}
            try: s = json_read(p / 'state.json')
            except (OSError, ValueError): s = {}
            status = s.get('status') or ('STARTING' if p.name == active else 'NOT_STARTED')
            if status in LIVE and p.name != active: status = 'INTERRUPTED'
            if s.get('awaiting_approval') and p.name == active: status = 'AWAITING_APPROVAL'
            out.append({'id': p.name, 'status': status, 'message': s.get('message'), 'model': cfg.get('model'), 'preset': cfg.get('preset') or 'static-site', 'project': cfg.get('project'), 'bootstrap': cfg.get('bootstrap'), 'idea': cfg.get('idea'),
                        'started': s.get('started'), 'finished': s.get('finished'), 'cycle': s.get('cycle'), 'session': s.get('session'), 'awaiting_approval': s.get('awaiting_approval'), 'resumed': s.get('resumed')})
        return out
    def interrupted_runs(self):
        out = []
        for r in self.list_runs():
            if r['status'] != 'INTERRUPTED': continue
            try:
                if self.config(r['id']).get('schema_version'): out.append(r['id'])   # only V1.0 runs can be resumed
            except (OSError, ValueError, ControlError): pass
        return out
    def create_run(self, cfg):
        cfg = dict(cfg); cfg.setdefault('schema_version', pr.SCHEMA_VERSION); cfg['version'] = VERSION; cfg['allow_downloads'] = True
        from nightshift_intelligence_service import store as adaptive_store
        cfg.setdefault('adaptive',adaptive_store().get('settings','adaptive',{'mode':'manual'}))
        from nightshift_adaptive import enabled_adapters
        cfg.setdefault('adaptive_adapters',enabled_adapters(adaptive_store(),cfg['adaptive']))
        if not cfg.get('profile'): cfg['profile'] = pr.resolve_profile(cfg.get('preset') or 'static-site', routes=cfg.get('routes'))
        cfg['preset'] = cfg['profile'].get('preset') or cfg.get('preset'); cfg['routes'] = list((cfg['profile'].get('qa') or {}).get('routes') or [])
        cfg['sessions'] = [dict(s, id=s.get('id') or sess.new_id()) for s in cfg.get('sessions') or []]
        try:
            mcp.allowed(self.home, cfg.get("mcp", {}))
        except (ValueError, OSError) as exc:
            raise ControlError(str(exc)) from exc
        errs = validate_run_config(cfg)
        if errs: raise ControlError('Run niet aangemaakt:\n- ' + '\n- '.join(errs[:15]))
        self.runs.mkdir(parents=True, exist_ok=True)
        name = datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]; p = self.runs / name; p.mkdir()
        if cfg.get('plugins'):
            import nightshift_sdk
            cfg['plugin_files'] = nightshift_sdk.snapshot(self.plugins, p / 'plugins')
        for s in cfg['sessions']:
            kept = []
            for n, r in enumerate(s.get('references') or []):
                src = Path(r.get('source') or '')
                if r.get('path') or not src.is_file() or src.stat().st_size > sess.REFERENCE_MAX: continue
                stem = re.sub(r'[^\w.-]', '_', src.stem)[:40] or 'referentie'
                rel = Path('references') / s['id'] / f'{n + 1}-{stem}{src.suffix.lower()}'
                (p / rel).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(src, p / rel)
                kept.append({'path': rel.as_posix(), 'name': r.get('name') or src.name})
            if s.get('references') is not None:
                if kept: s['references'] = kept
                else: s.pop('references')
        atomic_json(p / 'config.json', cfg)
        if cfg['sessions']: atomic_json(p / 'sessions.json', cfg['sessions'])
        if cfg.get('night_mode') is True:
            start = datetime.datetime.now().astimezone()
            end = datetime.datetime.fromtimestamp(start.timestamp() + float(cfg.get('hours') or 8) * 3600).astimezone()  # auto-approval lasts as long as the night run
            atomic_json(p / 'auto-approval.json', dict(run=p.name, mode='night',
                changed=start.isoformat(timespec='seconds'), until=end.isoformat(timespec='seconds')))
        return p
    def python(self):
        exe = Path(sys.executable)
        if exe.name.lower() == 'pythonw.exe' and exe.with_name('python.exe').is_file(): exe = exe.with_name('python.exe')
        return str(exe)
    def start_worker(self, run_dir, resume=False):
        from nightshift_activity import require_no_benchmark
        require_no_benchmark()
        run_dir = Path(run_dir)
        log = run_dir / ('worker-resume.log' if resume else 'worker-bootstrap.log')
        with log.open('ab') as f:
            child = subprocess.Popen([self.python(), str(self.worker_script), '--run', str(run_dir)] + (['--resume'] if resume else []), cwd=str(run_dir), stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.children[run_dir.name] = child
        return child
    def start(self, cfg, label=None, queue_if_busy=True):
        """Create a run and start it, or put it in the queue when another run is active. Returns (run_id or None, started, queue_position)."""
        if self.active():
            if not queue_if_busy: raise ControlError('Er draait al een Night Shift.')
            errs = validate_run_config(dict(cfg, profile=cfg.get('profile') or pr.resolve_profile(cfg.get('preset') or 'static-site')))
            if errs: raise ControlError('Niet in de wachtrij gezet:\n- ' + '\n- '.join(errs[:15]))
            return None, False, self.enqueue(cfg, label)
        p = self.create_run(cfg); self.start_worker(p); return p.name, True, None
    def recover_start(self, run_id, confirm):
        if confirm is not True: raise ControlError('Bevestig eerst de nieuwe run.')
        with _recovery_lock:
            p = self.run_dir(run_id)
            marker = p / 'start-retry.json'
            if marker.exists(): return json_read(marker)['id']
            st, cfg = self.state(run_id), self.config(run_id)
            if not can_recover_start(st, cfg):
                raise ControlError('Deze blokkade kan niet automatisch worden opgeheven.')
            if self.active() or self.queue() or (self.runs / 'active.lock').exists():
                raise ControlError('Wacht tot de actieve run en de wachtrij klaar zijn.')
            src = Path(cfg['project'])
            files = inventory(src)
            if st['snapshot']['files'] == 0:
                if files or not empty_project_folder(src):
                    raise ControlError('De projectmap is niet meer leeg. Controleer de inhoud en kies Nieuwe run.')
                cfg['initialize_empty_npm'] = True
                cfg['sessions'] = self.session_defs(run_id)
            elif len(files) != st['snapshot']['files'] or scaffold_mode(cfg['profile'], files) != 'assets':
                raise ControlError('De projectmap is veranderd. Controleer de map en kies Nieuwe run.')
            for session in cfg.get('sessions') or []:
                for ref in session.get('references') or []:
                    src = (p / ref.get('path', '')).resolve()
                    if not src.is_relative_to(p.resolve() / 'references') or not src.is_file() or src.stat().st_size > sess.REFERENCE_MAX:
                        raise ControlError('Een referentiebestand ontbreekt of is ongeldig.')
                    ref.pop('path')
                    ref['source'] = str(src)
            cfg.update(direct_work=bool(cfg.get('direct_work')), retry_of=run_id)
            rid, _, _ = self.start(cfg, queue_if_busy=False)
            atomic_json(marker, {'id': rid})
            return rid

    def stop(self, run_id):
        (self.run_dir(run_id) / 'STOP').touch(); return True
    def resume_qa(self, run_id, confirm, retry_repair=False):
        from nightshift import qa_resume_seconds, git, Halt, repair_recheck, tree_snapshot
        if confirm is not True: raise ControlError('Bevestig het hervatten van de browsercontrole.')
        with _recovery_lock:
            p = self.run_dir(run_id)
            st, cfg = self.state(run_id), self.config(run_id)
            if not qa_resume_seconds(st, cfg, p): raise ControlError('Deze blokkade kan niet via de browsercontrole worden hervat.')
            if self.active() or self.queue() or (self.runs / 'active.lock').exists():
                raise ControlError('Wacht tot de actieve run en wachtrij klaar zijn.')
            sessions = json_read(p / 'sessions-state.json')
            sid = st['session']['id']
            if sessions.get('active') != sid or sessions.get('sessions', {}).get(sid, {}).get('status') != 'active':
                raise ControlError('De opgeslagen sessie is gewijzigd.')
            nums = [int(x.stem.split('-')[1]) for x in p.glob('cycle-[0-9][0-9][0-9].json')]
            repaired = repair_recheck(st)
            if max(nums, default=0) + (0 if repaired else 1) != st['cycle']:
                raise ControlError('De cyclusnummering is veranderd. Controleer de run.')
            work = project_workdir(p, cfg)
            if not (work / '.git').is_dir(): raise ControlError('De projectmap met Git ontbreekt.')
            try:
                if repaired:
                    snap = json_read(p / 'verification-snapshot.json')
                    if snap.get('cycle') != st['cycle'] or not isinstance(snap.get('files'), dict):
                        raise ControlError('Er ontbreekt een geldige vergelijking met de laatste controle.')
                    if cfg.get('cycles') and int(cfg['cycles']) <= st['cycle']:
                        raise ControlError('De cycluslimiet is bereikt. Kies Vervolg op deze kandidaat.')
                    if retry_repair is not True and tree_snapshot(work) == snap['files']:
                        raise ControlError('Geen wijzigingen sinds de laatste controle. Herstel eerst de open punten in de werkmap.')
                if git(work, 'rev-parse', 'HEAD') != st['final_commit'] or (not repaired and foreign_changes(git(work, '--no-optional-locks', 'status', '--porcelain', '--untracked-files=normal'))):
                    raise ControlError('Het project is sinds de blokkade gewijzigd. Controleer de wijzigingen en gebruik Vervolg op deze kandidaat.')
            except Halt as e:
                raise ControlError('De opgeslagen projectversie kon niet worden gecontroleerd.') from e
            return self.resume(run_id, _qa=True)

    def resume(self, run_id, _qa=False):
        p = self.run_dir(run_id); s = self.state(run_id)
        if self.active(): raise ControlError('Er draait al een Night Shift; hervatten kan pas daarna.')
        if not _qa and s.get('status') == 'STOPPED':
            from nightshift import qa_resume_seconds
            if qa_resume_seconds(s,self.config(run_id),p):
                raise ControlError('Bevestig de hercontrole via Verdergaan met deze run in het overzicht.')
        if not _qa and s.get('status') not in LIVE | RESUMABLE: raise ControlError(f'Deze run kan niet worden hervat (status {s.get("status") or "onbekend"}); gebruik Vervolg op deze kandidaat.')
        if str(s.get('message') or '').startswith('Maximale'): raise ControlError('De looptijd van deze run is op. Gebruik Vervolg op deze kandidaat en kies een nieuwe looptijd.')
        if _qa or s.get('status') in RESUMABLE:  # ended on purpose: other work may have happened in the same folder since then
            work = project_workdir(p).resolve()
            for x in self.runs.iterdir():
                if x.name > p.name and (x / 'config.json').is_file() and project_workdir(x).resolve() == work: raise ControlError(f'In deze projectmap is daarna al een andere run gestart ({x.name}). Gebruik Vervolg op deze kandidaat.')
        if not (project_workdir(p) / '.git').is_dir(): raise ControlError('Hervatten onmogelijk: kandidaat ontbreekt.')
        if not self.config(run_id).get('schema_version'): raise ControlError('Deze run is met een oudere versie gemaakt en kan niet worden hervat; gebruik Vervolg kandidaat.')
        (p / 'STOP').unlink(missing_ok=True)
        info = self.lock_info()
        if info and info['alive'] is False and info['run'] == p.name: (self.runs / 'active.lock').unlink(missing_ok=True)
        self.start_worker(p, resume=True); return True
    def auto_resume(self):
        """Resume the newest interrupted run (after a reboot, crash or power cut). Returns its id or None."""
        if self.active(): return None
        runs = self.interrupted_runs()
        if not runs: return None
        self.resume(runs[0]); return runs[0]
    def release_stale_lock(self):
        info = self.lock_info()
        if not info: return False
        if info['alive'] is not False: raise ControlError(f'PID {info["pid"]} is nog actief of niet met zekerheid te controleren.')
        (self.runs / 'active.lock').unlink(missing_ok=True); return True
    # ---------- sessions ----------
    def session_defs(self, run_id):
        try: d = json_read(self.run_dir(run_id) / 'sessions.json'); return d if isinstance(d, list) else []
        except (OSError, ValueError): return []
    def session_states(self, run_id):
        try: return (json_read(self.run_dir(run_id) / 'sessions-state.json') or {}).get('sessions') or {}
        except (OSError, ValueError): return {}
    def add_session(self, run_id, d):
        if self.active() != Path(self.run_dir(run_id)).name: raise ControlError('Sessies toevoegen kan alleen bij de actieve run.')
        d = dict(d, id=d.get('id') or sess.new_id()); errs = sess.validate_session(d)
        if errs: raise ControlError('Ongeldige sessie: ' + '; '.join(errs))
        defs = self.session_defs(run_id); defs.append(d); atomic_json(self.run_dir(run_id) / 'sessions.json', defs); return d['id']
    def can_add(self, run_id):
        """The running run, or one that stopped and can go on."""
        if self.active() != self.run_dir(run_id).name and self.state(run_id).get('status') not in RESUMABLE: raise ControlError('Een sessie toevoegen kan alleen bij een run die loopt of nog verder kan.')
        if not self.session_defs(run_id): raise ControlError('Deze run werkt niet met sessies; stuur je wens als feedback.')
    def add_side_session(self, run_id, d):
        """Right after the session that is running (and after earlier side sessions and enrichment rounds that wait there)."""
        self.can_add(run_id); errs = sess.validate_session(d)
        if errs: raise ControlError('Ongeldige sessie: ' + '; '.join(errs))
        defs = self.session_defs(run_id); states = self.session_states(run_id)
        status = lambda x: (states.get(x.get('id')) or {}).get('status', 'pending')
        pos = next((n + 1 for n, x in enumerate(defs) if status(x) in ('active', 'awaiting_approval')), None)
        if pos is None: pos = next((n for n, x in enumerate(defs) if status(x) == 'pending'), len(defs))
        while pos < len(defs) and (defs[pos].get('side') or defs[pos].get('enrich_of')) and status(defs[pos]) == 'pending': pos += 1
        atomic_json(self.run_dir(run_id) / 'sessions.json', defs[:pos] + [d] + defs[pos:]); return d['id']
    def _pending(self, run_id, sid):
        st = self.session_states(run_id).get(sid) or {}; side = any(x.get('id') == sid and x.get('side') for x in self.session_defs(run_id)) and self.state(run_id).get('status') in RESUMABLE
        if (self.active() != self.run_dir(run_id).name and not side) or st.get('status') not in (None, 'pending'): raise ControlError('Alleen wachtende sessies van de actieve run kunnen worden gewijzigd.')
    def update_session(self, run_id, d):
        self._pending(run_id, d.get('id')); errs = sess.validate_session(d)
        if errs: raise ControlError('Ongeldige sessie: ' + '; '.join(errs))
        atomic_json(self.run_dir(run_id) / 'sessions.json', [d if x.get('id') == d['id'] else x for x in self.session_defs(run_id)])
    def delete_session(self, run_id, sid):
        self._pending(run_id, sid)
        atomic_json(self.run_dir(run_id) / 'sessions.json', [x for x in self.session_defs(run_id) if x.get('id') != sid])
    def approval_policy(self, run_id):
        try:
            data = json_read(self.run_dir(run_id) / 'auto-approval.json')
            if data.get('run') == run_id:
                if data.get('mode') == 'run':
                    return data
                if data.get('mode') == 'night' and datetime.datetime.fromisoformat(data['until']).timestamp() > time.time():
                    return data
        except (OSError, ValueError, AttributeError, KeyError, TypeError, OverflowError):
            pass
        return {'mode':'off'}

    def set_approval_policy(self, run_id, mode):
        if mode not in ('off','night','run'):
            raise ControlError('Kies handmatig, vannacht of deze run.')
        with _approval_lock:
            if mode != 'off' and self.active() != run_id:
                raise ControlError('Automatische goedkeuring kan alleen voor de actieve run worden ingesteld.')
            now = datetime.datetime.now()
            data = dict(run=run_id, mode=mode, changed=now.astimezone().isoformat(timespec='seconds'))
            if mode == 'night':
                end = now.replace(hour=8, minute=0, second=0, microsecond=0)
                if end <= now:
                    end += datetime.timedelta(days=1)
                data['until'] = end.astimezone().isoformat(timespec='seconds')
            atomic_json(self.run_dir(run_id) / 'auto-approval.json', data)
            return data

    def evidence_ready(self, rid, sid, current):
        import nightshift_evidence as proof
        definition = current.get('definition') or next((d for d in self.session_defs(rid) if d.get('id') == sid), {})
        if not definition.get('criteria'):
            return not current.get('verification')
        cfg = self.config(rid)
        if not proof.requires(definition, (cfg.get('profile') or {}).get('files')):
            return True
        run = self.run_dir(rid)
        return proof.valid(run, current.get('verification'), definition, current.get('last_cycle'),
                           project_workdir(run, cfg))

    def approve_waiting(self):
        # Runs in the service, also for workers already waiting when the setting changes.
        with _approval_lock:
            rid = self.active()
            if not rid:
                return
            policy = self.approval_policy(rid)
            if policy['mode'] == 'off':
                return
            run = self.run_dir(rid)
            state = self.state(rid)
            wait = state.get('awaiting_approval') or {}
            sid = wait.get('session')
            if (not sid or state.get('phase') != 'approval' or state.get('status') != 'RUNNING'
                    or (run / 'STOP').exists() or not re.fullmatch(r'[A-Za-z0-9_-]+', sid)):
                return
            current = self.session_states(rid).get(sid) or {}
            results = current.get('results') or []
            if (current.get('status') != 'awaiting_approval' or not results
                    or current.get('passed') != current.get('total') or current.get('total') != len(results)
                    or not all(r.get('ok') is True for r in results)):
                return
            if not self.evidence_ready(rid, sid, current):
                return
            folder = run / 'approvals'
            if any((folder / (sid + suffix)).exists() for suffix in ('.json','.park.json','.accept.json')):
                return
            key = [sid, wait.get('since'), state.get('cycle')]
            if policy.get('handled') == key:
                return
            note = 'Automatisch goedgekeurd · ' + ('nachtmodus' if policy['mode']=='night' else 'deze run')
            self.approve(rid, sid, 'approve', note)
            atomic_json(run / 'auto-approval.json', dict(policy, handled=key))

    def approve(self, run_id, session_id, decision='approve', note=''):
        with _approval_lock:
            return self._approve(run_id, session_id, decision, note)

    def _approve(self, run_id, session_id, decision, note):
        if decision not in ('approve', 'reject'): raise ControlError('decision moet approve of reject zijn')
        if decision == 'approve' and not self.evidence_ready(run_id, session_id, self.session_states(run_id).get(session_id) or {}):
            raise ControlError('Bewijs ontbreekt of is gewijzigd. Laat de controller opnieuw controleren.')
        s = self.state(run_id); wait = s.get('awaiting_approval') or {}
        if wait.get('session') != session_id:
            st = self.session_states(run_id).get(session_id) or {}
            if st.get('status') != 'awaiting_approval': raise ControlError('Deze sessie wacht niet op goedkeuring.')
        folder = self.run_dir(run_id) / 'approvals'; folder.mkdir(exist_ok=True)
        atomic_json(folder / f'{session_id}.json', {'decision': decision, 'note': str(note or '')[:2000], 't': datetime.datetime.now().astimezone().isoformat(timespec='seconds')})
        return True
    def accept_session(self, run_id, session_id, note=''):
        """Owner is satisfied: close this session now (after the running cycle), even when not every criterion passed."""
        st = self.session_states(run_id).get(session_id) or {}
        if not self.evidence_ready(run_id, session_id, st):
            raise ControlError('Sessie afronden vereist gecontroleerd bewijs.')
        if st.get('status') not in ('active', 'awaiting_approval'): raise ControlError('Alleen de sessie waaraan nu gewerkt wordt kan worden afgerond.')
        folder = self.run_dir(run_id) / 'approvals'; folder.mkdir(exist_ok=True)
        atomic_json(folder / f'{session_id}.accept.json', {'decision': 'accept', 'note': str(note or '')[:2000], 't': datetime.datetime.now().astimezone().isoformat(timespec='seconds')})
        return True
    def park_session(self, run_id, session_id, note=''):
        """Put the running session on hold and go on with the next one; it comes back after the others."""
        states = self.session_states(run_id); st = states.get(session_id) or {}
        if st.get('status') not in ('active', 'awaiting_approval'): raise ControlError('Alleen de sessie waaraan nu gewerkt wordt kan in de wacht.')
        rest = [d for d in self.session_defs(run_id) if d.get('id') != session_id and (states.get(d.get('id')) or {}).get('status') != 'done' and not ((states.get(d.get('id')) or {}).get('status') == 'parked' and states[d['id']].get('retried'))]
        if not rest: raise ControlError('Er is geen andere sessie om mee door te gaan.')
        folder = self.run_dir(run_id) / 'approvals'; folder.mkdir(exist_ok=True)
        atomic_json(folder / f'{session_id}.park.json', {'decision': 'park', 'note': str(note or '')[:2000], 't': datetime.datetime.now().astimezone().isoformat(timespec='seconds')}); return True
    # ---------- queue (ideas / variants) ----------
    def queue(self):
        try: d = json_read(self.queue_file); return d.get('items') or [] if isinstance(d, dict) else []
        except (OSError, ValueError): return []
    def enqueue(self, cfg, label=None):
        return self.enqueue_many([(cfg, label)])

    def enqueue_many(self, jobs):
        items = self.queue()
        for cfg, label in jobs:
            items.append({'id': uuid.uuid4().hex[:8], 'label': label or cfg.get('idea') or cfg.get('bootstrap') or 'run', 'config': cfg, 'added': datetime.datetime.now().isoformat(timespec='seconds')})
        self.home.mkdir(parents=True, exist_ok=True); atomic_json(self.queue_file, {'items': items}); return len(items)
    def dequeue(self, item_id):
        items = [x for x in self.queue() if x.get('id') != item_id]; atomic_json(self.queue_file, {'items': items}); return len(items)
    # ---------- single owner of the queue ----------
    def service_info(self):
        """The running NightShift service (nightshift_service.py), or None. Only a live process counts."""
        try: d = json_read(self.home / 'service.json')
        except (OSError, ValueError): return None
        return d if isinstance(d, dict) and process_alive(d.get('pid')) is True else None
    def _pump_lock(self):
        """Exclusive pump lock file (O_EXCL). A lock of a dead process or older than 120 s is stale. Returns True when held."""
        lock = self.home / 'pump.lock'; self.home.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, 'w', encoding='utf-8') as f: json.dump({'pid': os.getpid(), 't': time.time()}, f)
                return True
            except FileExistsError:
                try: d = json_read(lock)
                except (OSError, ValueError): d = {}
                if process_alive(d.get('pid')) is False or time.time() - float(d.get('t') or 0) > 120: lock.unlink(missing_ok=True); continue
                return False
        return False
    def pump(self, owner=None):
        """Start the next queued run when nothing is active. Returns the started run id, or None.
        owner='service' is the NightShift service; any other caller (GUI, API, CLI) steps aside while a service runs.
        A pump lock makes sure two processes never start a queued run at the same time."""
        if owner != 'service' and self.service_info(): return None
        if self.active(): return None
        if not self._pump_lock(): return None
        try: return self._pump()
        finally: (self.home / 'pump.lock').unlink(missing_ok=True)
    def _pump(self):
        if self.active(): return None
        items = self.queue()
        while items:
            item = items.pop(0); atomic_json(self.queue_file, {'items': items})
            try:
                p = self.create_run(item['config']); self.start_worker(p); return p.name
            except ControlError as e:
                err = self.home / 'queue-errors.log'
                with err.open('a', encoding='utf-8') as f: f.write(f'{datetime.datetime.now().isoformat(timespec="seconds")} {item.get("label")}: {e}\n')
        return None
    def enqueue_bootstrap(self, boot, which=None, overrides=None, codex=None):
        """Put the base plan and/or ideas of a bootstrap in the queue (which: list of variant labels, None = all)."""
        n = 0
        for label, variant in pr.variants(boot):
            if which is not None and label not in which: continue
            self.enqueue(pr.run_config(variant, overrides, codex), f'{boot.get("name")} · {label}'); n += 1
        return n
    # ---------- reading ----------
    def events(self, run_id, offset=0):
        import nightshift_data as nd
        return nd.read_events(self.run_dir(run_id) / 'events.jsonl', int(offset or 0))
    def report(self, run_id):
        p = self.run_dir(run_id) / 'MORNING-REPORT.md'
        return p.read_text(encoding='utf-8') if p.is_file() else None
    def api_token(self):
        try:
            t = self.token_file.read_text(encoding='utf-8').strip()
            if len(t) >= 32: return t
        except OSError: pass
        self.home.mkdir(parents=True, exist_ok=True); t = secrets.token_urlsafe(32); self.token_file.write_text(t, encoding='utf-8'); return t
