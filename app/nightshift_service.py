"""NightShift Service (V2): one GUI-independent process that owns the queue and serves API V2 + the V2 desktop frontend.

- Single instance: <home>/service.lock (O_EXCL, pid); a second start refuses while the first is alive.
- Only 127.0.0.1; Host header must be 127.0.0.1:<port> or localhost:<port>.
- Browser auth without tokens in URLs that last: the launcher asks the service (with the existing bearer token from
  api-token.txt) for a one-time launch code (60 s, single use); /auth?code=… swaps it for an HttpOnly SameSite=Strict
  session cookie and redirects to / (the code leaves the address bar). State-changing requests also need the X-CSRF header.
  Scripts keep using Authorization: Bearer <token>.
- SSE /v2/runs/{id}/stream: events with id = line number in events.jsonl (Last-Event-ID resumes exactly), plus live token
  deltas, state, health and chat updates. The worker is a separate process: closing the window or the service never stops a run.

Start:  python nightshift_service.py            (service; --port, default 8766)
        python nightshift_service.py --open     (start the service if needed and open the Edge app window)
"""
from __future__ import annotations
import argparse, hashlib, hmac, json, mimetypes, os, re, secrets, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, quote
from urllib.request import Request, urlopen

from nightshift_control import Control, ControlError, RUN_ID_RE, can_recover_start
from nightshift import process_alive, qa_resume_seconds, repair_recheck
import nightshift_health as nh
import nightshift_trace as ntr

VERSION = '2.0.0-dev'
DEFAULT_PORT = 8766
API_LEVEL = 18  # raise when the frontend needs new routes; the frontend warns when the running service is older
import nightshift_paths
DIST = nightshift_paths.v2_dist()
ARTIFACT_EXT = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.json', '.md', '.txt', '.log', '.html', '.css', '.js', '.mjs', '.diff', '.patch'}
MAX_ARTIFACT = 25 * 1024 * 1024
SESSION_TTL = 12 * 3600


class AlreadyRunning(Exception): pass


def acquire_instance(home):
    home = Path(home); home.mkdir(parents=True, exist_ok=True); lock = home / 'service.lock'
    for _ in range(2):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, 'w', encoding='utf-8') as f: json.dump({'pid': os.getpid(), 't': time.time()}, f)
            return lock
        except FileExistsError:
            try: d = json.loads(lock.read_text(encoding='utf-8'))
            except (OSError, ValueError): d = {}
            if process_alive(d.get('pid')) is True: raise AlreadyRunning(f'NightShift-service draait al (pid {d.get("pid")}).')
            lock.unlink(missing_ok=True)
    raise AlreadyRunning('Service-lock kon niet worden verkregen.')


def _json(p, default=None):
    try: return json.loads(Path(p).read_text(encoding='utf-8'))
    except (OSError, ValueError): return default


# ---------- read models (pure, testable) ----------
def display_source(cfg):
    """Provide a stable label without exposing the prompt, URL path or query."""
    rows = cfg.get('sessions')
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    name = str(first.get('name') or '')[:160]
    host = ''
    if not cfg.get('project'):
        goal = str(cfg.get('goal') or '')
        if 'WEBSITEANALYSE.md' in goal or 'openbare HTTPS-pagina' in goal:
            match = re.search(r'https://[^\s]+', goal, re.I)
            if match:
                try:
                    host = (urlsplit(match.group()).hostname or '').rstrip('.')[:253]
                except ValueError:
                    pass
    return {'source_host': host, 'first_session': name}


def run_summary(control, rid):
    p = control.run_dir(rid); st = _json(p / 'state.json', {}) or {}; cfg = _json(p / 'config.json', {}) or {}
    open_issues = []
    if repair_recheck(st):
        sessions = _json(p / 'sessions-state.json', {}) or {}
        current = sessions.get('sessions', {}).get(sessions.get('active')) or {}
        open_issues = [str(r.get('evidence') or r.get('text'))[:400] for r in current.get('results', []) if not r.get('ok')]
    return {**display_source(cfg), 'integration':cfg.get('integration'), 'repair_recheck':repair_recheck(st), 'open_issues':open_issues, 'id': rid, 'status': st.get('status'), 'phase': st.get('phase'), 'message': st.get('message'), 'cycle': st.get('cycle'), 'step': st.get('step'),
            'can_recover_start': can_recover_start(st, cfg), 'empty_start': (st.get('snapshot') or {}).get('files') == 0, 'qa_remaining': qa_resume_seconds(st, cfg, p),
            'retry_id': (_json(p / 'start-retry.json', {}) or {}).get('id') if st.get('status') == 'BLOCKED' else None,
            'actions_per_cycle': st.get('actions_per_cycle'), 'nie_degraded': st.get('nie_degraded'), 'project': cfg.get('project'), 'idea': cfg.get('idea') or cfg.get('bootstrap'),
            'workdir': str(Path(cfg['project']) if cfg.get('direct_work') and cfg.get('project') else p / 'candidate'), 'direct_work': bool(cfg.get('direct_work')),
            'adopted': _json(p / 'ADOPTED.json', None),
            'started': st.get('started'), 'active_seconds': st.get('active_seconds'), 'session': st.get('session'), 'last_good': st.get('last_good'),
            'model': st.get('model'), 'adaptive_decision': st.get('adaptive_decision'), 'runtime_context': st.get('runtime_context') or cfg.get('num_ctx'),
            'tokens': st.get('tokens'), 'runtime_size': st.get('runtime_size'), 'runtime_vram': st.get('runtime_vram')}


def models_report(events):
    """Per model/LoRA: requests, tokens, speed, thinking. Per cycle: where the time went (measured seconds only)."""
    corr_adapter = {}
    for e in events:
        if e.get('type') == 'ADAPTIVE_ROUTE_SELECTED' and e.get('correlation_id'): corr_adapter[e['correlation_id']] = e.get('adapter') or ('basismodel' if e.get('provider') == 'llamacpp' else e.get('provider'))
    corr_model = {}
    for e in events:
        if e.get('type') == 'model' and e.get('correlation_id'): corr_model[e['correlation_id']] = corr_model.get(e['correlation_id'], 0.0) + float(e.get('total_seconds') or 0)
    by = {}; cycles = {}
    for e in events:
        t = e.get('type'); n = e.get('cycle')
        if t == 'model':
            key = corr_adapter.get(e.get('correlation_id')) or e.get('model') or '?'
            b = by.setdefault(key, {'model': key, 'requests': 0, 'prompt_tokens': 0, 'output_tokens': 0, 'thinking_chars': 0, 'seconds': 0.0, 'tps': []})
            b['requests'] += 1; b['prompt_tokens'] += int(e.get('prompt_tokens') or 0); b['output_tokens'] += int(e.get('output_tokens') or 0)
            b['thinking_chars'] += int(e.get('thinking_chars') or 0); b['seconds'] += float(e.get('total_seconds') or 0)
            if e.get('tokens_per_second'): b['tps'].append(float(e['tokens_per_second']))
        if n is None: continue
        c = cycles.setdefault(n, {'cycle': n, 'model': 0.0, 'model_prompt': 0.0, 'model_output': 0.0, 'model_load': 0.0, 'tools': 0.0, 'workorder': 0.0, 'total': None, 'discarded': 0, 'requests': 0, 'split_measured': False})
        if t == 'model':
            c['requests'] += 1; c['model'] += float(e.get('total_seconds') or 0)
            ps, os_, ls = float(e.get('prompt_seconds') or 0), float(e.get('output_seconds') or 0), float(e.get('load_seconds') or 0)
            if ps or os_: c['split_measured'] = True
            c['model_prompt'] += ps; c['model_output'] += os_; c['model_load'] += ls
        elif t == 'action':  # action.seconds is the whole step (model + tool); tool time = step minus its model request
            c['tools'] += max(0.0, float(e.get('seconds') or 0) - corr_model.get(e.get('correlation_id'), 0.0))
        elif t == 'workorder' and e.get('what') != 'start': c['workorder'] += float(e.get('seconds') or 0)
        elif t == 'cycle': c['total'] = e.get('seconds')
        elif t == 'feedback' and 'niet uitgevoerd' in str(e.get('message')): c['discarded'] += 1
    import datetime
    def ts(e):
        try: return datetime.datetime.fromisoformat(str(e.get('t'))).timestamp()
        except ValueError: return None
    starts = [(e.get('cycle'), ts(e)) for e in events if e.get('type') == 'cycle_start' and ts(e)]
    ends = [ts(e) for e in events if ts(e)]
    wall = {}
    for i, (n, t0) in enumerate(starts):  # wall clock from this cycle_start to the next one (or the last event)
        t1 = starts[i + 1][1] if i + 1 < len(starts) else (max(ends) if ends else None)
        if t1 and n is not None: wall[n] = round(t1 - t0, 1)
    for b in by.values():
        b['avg_tps'] = round(sum(b['tps']) / len(b['tps']), 1) if b['tps'] else None; b['seconds'] = round(b['seconds'], 1); del b['tps']
    for c in cycles.values():
        for k in ('model', 'model_prompt', 'model_output', 'model_load', 'tools', 'workorder'): c[k] = round(c[k], 1)
        known = c['model'] + c['tools'] + c['workorder']
        c['wall'] = wall.get(c['cycle'])
        c['other'] = round(c['wall'] - known, 1) if c['wall'] and c['wall'] >= known else None
    return {'models': sorted(by.values(), key=lambda b: -b['requests']), 'cycles': [cycles[k] for k in sorted(cycles, key=lambda x: (x is None, x))],
            'note': '"wall" = kloktijd van cyclusstart tot de volgende; "other" = wall min modeltijd, tooltijd en werkorder (QA-controle, review, overhead). De splitsing prompt/uitvoer is alleen gemeten waar split_measured=true (Ollama); de LoRA-server levert die nog niet.'}


def read_events_from(path, after_line=0, limit=500):
    """Events after line number `after_line` (1-based numbering, the SSE id). Returns (events, last_line)."""
    out = []; last = after_line
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            for n, line in enumerate(f, 1):
                if n <= after_line: continue
                if not line.endswith('\n'): break  # half-written line: read again next time
                try: e = json.loads(line)
                except ValueError: last = n; continue
                e['_line'] = n; out.append(e); last = n
                if len(out) >= limit: break
    except OSError: pass
    return out, last


class EventTail:
    """Reads events.jsonl onward from where it stopped. 19-12: every batch used to read the file from line 1 again; for a night's run (17 MB,
    22,000 lines) opening a window meant reading it 75 times."""
    HISTORY = ('cycle_start', 'cycle', 'qa', 'criteria', 'review', 'action', 'mcp', 'mcp_selection', 'mcp_skipped', 'mcp_discovery', 'run', 'workorder', 'approval')   # what the screens count over a whole run
    ROW = ('_line', 'type', 't', 'cycle', 'session', 'session_name', 'seconds', 'changed', 'note', 'action', 'ok', 'path', 'commit', 'server', 'tool')
    def __init__(self, path, after=0): self.path = Path(path); self.after = int(after or 0); self.pos = 0; self.line = 0
    def rows(self, limit=None):
        """(events, whole) of the next lines; `limit` None = all that is there."""
        out = []
        try:
            if self.path.stat().st_size < self.pos: self.pos = self.line = self.after = 0
            with self.path.open('rb') as f:
                f.seek(self.pos)
                for raw in f:
                    if not raw.endswith(b'\n'): break   # half-written line: read again next time
                    self.pos += len(raw); self.line += 1
                    if self.line <= self.after: continue
                    self.after = self.line
                    try: e = json.loads(raw.decode('utf-8', 'replace'))
                    except ValueError: continue
                    if not isinstance(e, dict): continue
                    e['_line'] = self.line; out.append(e)
                    if limit and len(out) >= limit: break
        except OSError: pass
        return out
    @classmethod
    def short(cls, e):
        """An old event with only what the overviews use: long texts cut, large parts left out."""
        if e.get('type') in ('action', 'qa', 'criteria', 'review'): return {k: (v[:400] if isinstance(v, str) else v) for k, v in e.items() if k in cls.ROW}
        return {k: (v[:1200] if isinstance(v, str) else v) for k, v in e.items() if not isinstance(v, (dict, list)) or len(json.dumps(v, default=str)) <= 4000}
    def opening(self, recent=1500):
        """Everything so far for a new window: the last `recent` events whole, older ones short and only the kinds the overviews need."""
        rows = self.rows(); old = rows[:-recent] if len(rows) > recent else []
        return [self.short(e) for e in old if e.get('type') in self.HISTORY] + rows[len(old):]


def live_delta(prev, cur):
    """Incremental live update: only the new thinking/content text when the same request continues, else a reset."""
    if not prev or prev.get('request_started') != cur.get('request_started'):
        return {'kind': 'reset', 'live': cur}
    d = {'kind': 'delta'}
    for k in ('thinking', 'content'):
        a, b = str(prev.get(k) or ''), str(cur.get(k) or '')
        if b.startswith(a): d[k] = b[len(a):]
        else: return {'kind': 'reset', 'live': cur}
    d['meta'] = {k: cur.get(k) for k in ('active', 'phase', 'purpose', 'chunks', 'tps', 'elapsed', 'model', 'adaptive', 'effort', 'waiting_for_first_token')}
    return d


def safe_artifact(run_dir, rel):
    run_dir = Path(run_dir).resolve(); rel = str(rel or '').replace('\\', '/').lstrip('/')
    if not rel or '..' in rel.split('/'): raise ValueError('ongeldig pad')
    p = (run_dir / rel).resolve()
    if run_dir not in p.parents: raise ValueError('buiten de runmap')
    if p.suffix.lower() not in ARTIFACT_EXT: raise ValueError('bestandstype niet toegestaan')
    if not p.is_file(): raise FileNotFoundError(rel)
    if p.stat().st_size > MAX_ARTIFACT: raise ValueError('bestand te groot')
    return p


def _sid_key(sid):
    return hashlib.sha256(str(sid).encode('utf-8')).hexdigest()


# ---------- HTTP ----------

class Windows:
    """Open Mission Control windows. Each window says it is there every few seconds and says goodbye when it closes.
    A reload says goodbye and is back within seconds, so there is a short grace time. When the pc sleeps, nobody pings;
    a jump in time therefore never counts as 'closed'. Before the first window there is nothing to close."""
    GRACE, STALE = 10, 180   # a minimised window is throttled by the browser to about one ping per minute
    # 17-12: with the screen off, Edge freezes the app window after ~15 min: no pings, no goodbye, the window is still there.
    # Three night runs stopped that way. `present` lists the Mission Control windows still on the desktop; while one is,
    # nothing counts as closed.
    def __init__(self, clock=time.monotonic, wall=time.time, present=None):
        self.clock, self.wall, self.present = clock, wall, present; self.seen = {}; self.ever = False; self.bye_at = None; self.lock = threading.Lock()
        self.last_check = None
    def ping(self, wid):
        with self.lock: self.seen[str(wid)[:64]] = self.clock(); self.ever = True; self.bye_at = None
    def bye(self, wid):
        with self.lock:
            self.seen.pop(str(wid)[:64], None)
            if not self.seen: self.bye_at = self.clock()
    def all_closed(self):
        with self.lock:
            now = self.clock(); wall = self.wall()
            if self.last_check and wall - self.last_check[1] - (now - self.last_check[0]) > 15 or (self.last_check and now - self.last_check[0] > 30):
                self.seen = {k: now for k in self.seen}; self.bye_at = now if self.bye_at else None   # pc slept: start counting again
            self.last_check = (now, wall)
            if not self.ever: return False
            self.seen = {k: v for k, v in self.seen.items() if now - v < self.STALE}
            if self.seen: return False
            if self.bye_at is not None and now - self.bye_at < self.GRACE: return False
        if self.present:
            try:
                if self.present(): return False
            except Exception: pass   # cannot look: fall back to the pings
        return True

def child_pids(pid):
    if os.name != 'nt': return []
    try:
        out = subprocess.run(['powershell', '-NoProfile', '-Command', f'(Get-CimInstance Win32_Process -Filter "ParentProcessId={int(pid)}").ProcessId'],
                             capture_output=True, text=True, timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
    except (OSError, subprocess.SubprocessError): return []
    return [int(x) for x in out.split() if x.isdigit() and int(x) != int(pid)]

def kill_tree(pid):
    if not pid: return
    try: subprocess.run(['taskkill', '/PID', str(int(pid)), '/T', '/F'], capture_output=True, timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError, ValueError): pass

class Service:
    def __init__(self, control=None, port=DEFAULT_PORT, dist=DIST):
        self.control = control or Control(); self.port = int(port); self.dist = Path(dist)
        self.token = self.control.api_token(); self.codes = {}; self.lock = threading.Lock(); self.stop_flag = threading.Event()
        self.windows = Windows(present=app_windows)   # 16-12 owner: closing the last Mission Control window closes everything
        self.sessions_file = Path(self.control.home) / 'ui-sessions.json'; self.sessions = self.load_sessions()
        self.chat_jobs = {}; self.started = time.time()
        import nightshift_v2ops; self.jobs = nightshift_v2ops.Jobs(); self.previews = nightshift_v2ops.Preview()
        self.httpd = ThreadingHTTPServer(('127.0.0.1', self.port), make_handler(self)); self.httpd.daemon_threads = True; self.port = self.httpd.server_port

    # auth
    def launch_code(self):
        code = secrets.token_urlsafe(24)
        with self.lock: self.codes[code] = time.time() + 60
        return code

    def redeem(self, code):
        with self.lock:
            exp = self.codes.pop(code, None)
            if not exp or exp < time.time(): return None
            sid = secrets.token_urlsafe(32); self.sessions[_sid_key(sid)] = {'csrf': secrets.token_urlsafe(24), 'exp': time.time() + SESSION_TTL}
            self.save_sessions()
            return sid

    # 16-12: a login survives a service restart (before, every restart left the open window "niet aangemeld").
    # Only sha256 of the session id is on disk, next to api-token.txt; expired entries are dropped.
    def load_sessions(self):
        try: raw = json.loads(self.sessions_file.read_text(encoding='utf-8'))
        except (OSError, ValueError): return {}
        now = time.time()
        return {k: {'csrf': str(v['csrf']), 'exp': float(v['exp'])} for k, v in (raw.items() if isinstance(raw, dict) else [])
                if isinstance(v, dict) and re.fullmatch(r'[0-9a-f]{64}', str(k)) and isinstance(v.get('csrf'), str) and float(v.get('exp') or 0) > now}

    def save_sessions(self):
        now = time.time(); self.sessions = {k: v for k, v in self.sessions.items() if v['exp'] > now}
        try:
            tmp = self.sessions_file.with_suffix('.tmp'); tmp.write_text(json.dumps(self.sessions), encoding='utf-8'); os.replace(tmp, self.sessions_file)
        except OSError as e: print('sessies niet bewaard:', e, flush=True)

    def session(self, cookie_header):
        m = re.search(r'(?:^|;\s*)ns_session=([A-Za-z0-9_\-]+)', cookie_header or '')
        if not m: return None
        with self.lock:
            s = self.sessions.get(_sid_key(m.group(1)))
            if s and s['exp'] > time.time(): return s
        return None

    def bearer_ok(self, header):
        return bool(header) and header.startswith('Bearer ') and hmac.compare_digest(header[7:].strip(), self.token)

    # lifecycle
    def pump_loop(self):
        while not self.stop_flag.wait(3):
            if self.windows.all_closed():
                threading.Thread(target=self.close_everything, daemon=True, name='close-everything').start(); return
            try: self.control.pump(owner='service')
            except Exception as e: print('wachtrij:', e, flush=True)
            try: self.control.approve_waiting()
            except Exception as e: print('automatische goedkeuring:', e, flush=True)
            try: self.follow_side()
            except Exception as e: print('zijsessies:', e, flush=True)

    def follow_side(self):
        """Progress of side sessions in the chat: the active run, and the last one it followed until its end has been told."""
        import nightshift_side
        active = self.control.active(); runs = sorted((p for p in self.control.runs.iterdir() if (p / 'feedback' / 'side').is_dir()), reverse=True)[:1]
        for p in {*([self.control.run_dir(active)] if active else []), *runs}: nightshift_side.tick(p)

    def serve(self):
        info = {'pid': os.getpid(), 'port': self.port, 'url': f'http://127.0.0.1:{self.port}/', 'version': VERSION, 'started': time.strftime('%Y-%m-%dT%H:%M:%S')}
        (self.control.home / 'service.json').write_text(json.dumps(info), encoding='utf-8')
        threading.Thread(target=self.pump_loop, daemon=True).start()
        try: self.httpd.serve_forever(poll_interval=0.5)
        finally:
            self.stop_flag.set()
            try: (self.control.home / 'service.json').unlink()
            except OSError: pass

    def shutdown(self):
        self.stop_flag.set(); self.previews.stop_all(); self.httpd.shutdown(); self.httpd.server_close()

    def close_everything(self, wait=600):
        """The last window was closed: stop the run (as Stop does), then the helper processes and the service itself.
        Started programs stay only if they are not ours. A run that does not stop within `wait` seconds is ended hard."""
        self.stop_flag.set(); log = self.control.home / 'shutdown.log'
        def say(text):
            try:
                with log.open('a', encoding='utf-8') as f: f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + text + '\n')
            except OSError: pass
        say('Laatste venster gesloten: NightShift sluit af.')
        rid = self.control.active()
        if rid:
            say(f'Run {rid} wordt gestopt.'); self.control.stop(rid); t0 = time.time()
            while self.control.active() and time.time() - t0 < wait: time.sleep(2)
            if self.control.active():
                info = self.control.lock_info() or {}
                say(f'Run stopte niet binnen {wait} s; proces {info.get("pid")} wordt beëindigd.'); kill_tree(info.get('pid'))
                try: (self.control.runs / 'active.lock').unlink()
                except OSError: pass
            else: say(f'Run {rid} is gestopt.')
        for pid in child_pids(os.getpid()):   # Codex, MCP and build helpers started by this service
            kill_tree(pid)
        say('Service gestopt.'); self.shutdown()


def make_handler(svc):
    class H(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def log_message(self, *a): pass

        # --- helpers
        def host_ok(self):
            return (self.headers.get('Host') or '') in (f'127.0.0.1:{svc.port}', f'localhost:{svc.port}')

        def security_headers(self):
            self.send_header('X-Content-Type-Options', 'nosniff'); self.send_header('Referrer-Policy', 'no-referrer'); self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

        def send(self, code, obj, headers=None):
            body = json.dumps(obj, ensure_ascii=False, default=str).encode('utf-8')
            self.send_response(code); self.send_header('Content-Type', 'application/json; charset=utf-8'); self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store'); self.security_headers()
            for k, v in (headers or {}).items(): self.send_header(k, v)
            self.end_headers(); self.wfile.write(body)

        def body(self):
            return self.request_json

        def read_json(self):
            n = int(self.headers.get('Content-Length') or 0)
            if self.headers.get('Transfer-Encoding') or n < 0 or n > 12 * 1024 * 1024:
                raise ValueError('ongeldige verzoeklengte')
            raw = self.rfile.read(n) if n else b'{}'
            try: d = json.loads(raw.decode('utf-8') or '{}')
            except ValueError: raise ValueError('ongeldige JSON')
            if not isinstance(d, dict): raise ValueError('JSON-object verwacht')
            return d

        def auth(self, method):
            """('bearer'|'session'|None, session). Session POSTs need X-CSRF and, when present, a same-origin Origin."""
            if svc.bearer_ok(self.headers.get('Authorization')): return 'bearer', None
            s = svc.session(self.headers.get('Cookie'))
            if not s: return None, None
            if method in ('POST', 'DELETE'):
                origin = self.headers.get('Origin')
                if origin and origin not in (f'http://127.0.0.1:{svc.port}', f'http://localhost:{svc.port}'): return None, None
                if not hmac.compare_digest(self.headers.get('X-CSRF') or '', s['csrf']): return None, None
            return 'session', s

        # --- routing
        def handle_any(self, method):
            # A handler instance serves multiple HTTP/1.1 requests. Consume each
            # payload once, including empty JSON sent to routes like delete/resume.
            self.request_json = {}
            if not self.host_ok():
                self.close_connection = True
                return self.send(403, {'error': 'host geweigerd'})
            if self.headers.get('Content-Length') or self.headers.get('Transfer-Encoding'):
                try:
                    self.request_json = self.read_json()
                except ValueError as exc:
                    self.close_connection = True
                    return self.send(400, {'error': str(exc)})
            u = urlsplit(self.path); parts = [x for x in u.path.split('/') if x]; q = parse_qs(u.query)
            try:
                if method == 'GET' and parts == ['auth']:
                    sid = svc.redeem((q.get('code') or [''])[0])
                    if not sid: return self.send(401, {'error': 'Startcode ongeldig of verlopen. Open NightShift opnieuw via de launcher.'})
                    self.send_response(303); self.send_header('Location', '/'); self.send_header('Content-Length', '0'); self.security_headers()
                    self.send_header('Set-Cookie', f'ns_session={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_TTL}'); self.end_headers(); return
                if method == 'POST' and parts == ['v2', 'launch']:  # bearer only: the launcher asks for a one-time code
                    if not svc.bearer_ok(self.headers.get('Authorization')): return self.send(401, {'error': 'token vereist'})
                    return self.send(200, {'code': svc.launch_code(), 'expires_in': 60})
                kind, sess = self.auth(method)
                if parts[:1] != ['v2']:
                    if not kind: return self.static_denied()
                    return self.static(u.path)
                if not kind: return self.send(401, {'error': 'niet aangemeld'})
                self.auth_kind, self.auth_session = kind, sess   # U02: owner checks need the real login, not a module named sess
                return self.api(method, parts[1:], q, sess)
            except FileNotFoundError as e: return self.send(404, {'error': f'niet gevonden: {e}'})
            except (ControlError, ValueError) as e: return self.send(400, {'error': str(e)})
            except RuntimeError as e: return self.send(409, {'error': str(e)})
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): return
            except Exception as e: return self.send(500, {'error': f'{type(e).__name__}: {e}'[:400]})

        def static_denied(self):
            body = ('<!doctype html><meta charset="utf-8"><title>NightShift</title><body style="font:15px Segoe UI;background:#080a1c;color:#f2eeff;padding:40px">'
                    '<h2>NightShift V2</h2><p>Open NightShift via de launcher (Night Shift → NightShift V2) of met <code>python nightshift_service.py --open</code>.</p>').encode('utf-8')
            self.send_response(401); self.send_header('Content-Type', 'text/html; charset=utf-8'); self.send_header('Content-Length', str(len(body))); self.security_headers(); self.end_headers(); self.wfile.write(body)

        def static(self, path):
            root = svc.dist.resolve()
            rel = path.lstrip('/') or 'index.html'
            p = (root / rel).resolve()
            if root not in p.parents and p != root or not p.is_file(): p = root / 'index.html'
            if not p.is_file(): return self.send(503, {'error': f'V2-frontend niet gebouwd ({root})'})
            data = p.read_bytes()
            ctype = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon', '.json': 'application/json', '.woff2': 'font/woff2'}.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or 'application/octet-stream'
            self.send_response(200); self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith('text') else '')); self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-cache' if p.name == 'index.html' else 'max-age=3600'); self.security_headers(); self.end_headers(); self.wfile.write(data)

        def api(self, method, parts, q, sess):
            c = svc.control
            if method == 'GET' and parts == ['session']:
                return self.send(200, {'csrf': (sess or {}).get('csrf'), 'version': VERSION, 'port': svc.port, 'api_level': API_LEVEL})
            if method == 'GET' and parts == ['run-ids']:
                active = c.active()
                ids = [row['id'] for row in c.list_runs(None)
                       if row['id'] != active and RUN_ID_RE.fullmatch(row['id'])]
                return self.send(200, {'ids':ids, 'active':active})
            if method == 'GET' and parts == ['overview']:
                active = c.active(); runs = [run_summary(c, r['id'] if isinstance(r, dict) else r) for r in (c.list_runs(30) or [])]
                return self.send(200, {'service': {'pid': os.getpid(), 'version': VERSION, 'uptime': round(time.time() - svc.started)}, 'active': active,
                                       'queue': [{k: x.get(k) for k in ('id', 'label', 'added')} for x in c.queue()], 'runs': runs})
            if len(parts) >= 2 and parts[0] == 'runs':
                rid = parts[1]
                if not RUN_ID_RE.fullmatch(rid): raise ValueError('ongeldige run-id')
                run = c.run_dir(rid)
                if not run.is_dir(): raise FileNotFoundError(rid)
                rest = parts[2:]
                if method == 'GET' and rest == []: return self.send(200, run_summary(c, rid))
                if method == 'GET' and rest == ['health']: return self.send(200, nh.diagnose(run, home=c.home))
                if method == 'GET' and rest == ['trace']: return self.send(200, ntr.build(run))
                if method == 'GET' and rest == ['explain']: return self.send(200, {'path': (q.get('path') or [''])[0], 'changes': ntr.explain_file(ntr.build(run), (q.get('path') or [''])[0])})
                if method == 'GET' and rest == ['log-tail']:
                    import nightshift_v2ops as ops
                    return self.send(200, ops.log_tail(c, rid, int((q.get('offset') or ['-1'])[0] or -1), max(50_000, min(8_000_000, int((q.get('first') or ['2000000'])[0] or 2_000_000)))))
                if method == 'GET' and rest == ['live-monitor']:
                    from nightshift_qa_live import snapshot
                    return self.send(200, snapshot(run, include_log=(q.get('log') or [''])[0]=='1'))
                if method == 'GET' and rest == ['mcp-diagnostics']:
                    from nightshift_efficiency import diagnostics
                    return self.send(200, {'rows':diagnostics(nh.read_events(run))})
                if method == 'GET' and rest == ['models']: return self.send(200, models_report(nh.read_events(run)))
                if method == 'GET' and rest == ['live']: return self.send(200, _json(run / 'live.json', {}) or {})
                if method == 'GET' and rest == ['events']:
                    ev, last = read_events_from(run / 'events.jsonl', int((q.get('after') or ['0'])[0] or 0), 2000); return self.send(200, {'events': ev, 'last': last})
                if method == 'GET' and rest == ['file']: return self.artifact(run, (q.get('path') or [''])[0])
                if method == 'GET' and rest == ['chat']:
                    import nightshift_feedback as fb
                    return self.send(200, {'rows': fb.chat(run), 'busy': bool(svc.chat_jobs.get(rid) and not svc.chat_jobs[rid].done)})
                if method == 'POST' and rest == ['chat']: return self.chat(rid, run, self.body())
                if method == 'POST' and rest == ['stop']: return self.send(200, {'ok': c.stop(rid)})
                if method == 'GET' and rest == ['stream']: return self.stream(run, q)
                return self.run_ops(method, rid, rest, q)
            return self.ops(method, parts, q)

        def ops(self, method, parts, q):
            """Project, start, queue, LoRA and settings (nightshift_v2ops; same rules as the V1.1 panel)."""
            import nightshift_v2ops as ops, nightshift_v2lib as lib, nightshift_sessions as sess, nightshift_catalog as catalog, nightshift_mcplib as mcplib
            c = svc.control; arg = lambda k, d='': (q.get(k) or [d])[0]
            def nsm(): import nightshift_models; return nightshift_models
            G, P = method == 'GET', method == 'POST'
            if G and parts == ['draft']: return self.send(200, ops.draft(c.home))
            if P and parts == ['draft']: return self.send(200, ops.save_draft(c.home, self.body()))
            if P and parts == ['draft', 'plan']:
                import nightshift_planner
                body = self.body()
                return self.send(202, svc.jobs.start('draft-plan', lambda progress, stop: nightshift_planner.propose(c.home, body, progress, stop), True))
            if P and parts == ['draft', 'check']: return self.send(200, ops.check(c, self.body()))
            if P and parts == ['start']:
                b = self.body(); return self.send(200, ops.start(c, b.get('draft') or {}, bool(b.get('downloads_ok')), bool(b.get('queue_if_busy'))))
            if G and parts == ['models']: return self.send(200, ops.ollama_models())
            if G and parts == ['presets']: return self.send(200, {'presets': ops.presets()})
            if G and parts == ['detect']: return self.send(200, ops.detect(arg('path')))
            if G and parts == ['fs']: return self.send(200, ops.fs_list(arg('path'), arg('files') or ''))
            if G and parts == ['fs', 'text']: return self.send(200, ops.fs_text(arg('path')))
            if G and parts == ['fs', 'places']: return self.send(200, {'places': ops.fs_places()})
            if P and parts == ['fs', 'mkdir']: b = self.body(); return self.send(200, {'path': ops.new_project_folder(b.get('parent'), b.get('name'))})
            if G and parts == ['projects', 'recent']: return self.send(200, {'projects': ops.recent_projects(c)})
            if G and parts == ['bootstraps']: return self.send(200, {'bootstraps': ops.bootstraps(c.home)})
            if P and parts == ['bootstraps', 'import']: b = self.body(); return self.send(200, ops.import_bootstrap(c.home, b.get('path') or '', b.get('text') or '', b.get('name') or ''))
            if P and parts == ['bootstraps', 'check']: return self.send(200, ops.guide.check(self.body().get('text') or '', c.home))
            if P and parts == ['bootstraps', 'guide']: b = self.body(); return self.send(200, {'text': __import__('nightshift_lang').Outgoing(svc.control.home).prompt(ops.guide.guide(b.get('idea'), b.get('project')), owner=True), 'example': ops.guide.EXAMPLE.read_text(encoding='utf-8'), 'example_path': str(ops.guide.EXAMPLE)})
            if P and parts == ['bootstraps', 'forget']: return self.send(200, ops.forget_bootstrap(c.home, self.body().get('path') or ''))
            if P and parts == ['bootstraps', 'apply']: b = self.body(); return self.send(200, ops.apply_bootstrap(c.home, b.get('path'), b.get('variant'), b.get('keep_project', True)))
            if P and parts == ['bootstraps', 'enqueue']: b = self.body(); return self.send(200, ops.enqueue_variants(c, b.get('path'), b.get('variants') or [], b.get('draft') or ops.draft(c.home)))
            if P and parts == ['sessions', 'richness']:
                b = self.body(); return self.send(200, {'groups': list(sess.RICHNESS), 'lines': sess.richness_lines(b['group'], b.get('existing') or []) if b.get('group') in sess.RICHNESS else []})
            if P and parts == ['sessions', 'validate']: return self.send(200, {'errors': ops.validate_sessions(self.body().get('sessions'))})
            if G and parts == ['queue']: return self.send(200, {'items': [{k: x.get(k) for k in ('id', 'label', 'added')} for x in c.queue()], 'active': c.active()})
            if P and len(parts) == 3 and parts[0] == 'queue' and parts[2] == 'delete': return self.send(200, {'left': c.dequeue(parts[1])})
            if P and parts == ['queue', 'next']:
                if c.active(): raise ValueError('Er draait al een run; de volgende start daarna automatisch.')
                return self.send(200, {'started': c.pump(owner='service')})
            if G and parts == ['lock']: return self.send(200, ops.lock_status(c))
            if P and parts == ['lock', 'release']: return self.send(200, {'released': c.release_stale_lock()})
            if G and parts == ['loras']: return self.send(200, ops.loras(c.home))
            if P and parts == ['loras', 'update']:  # adapter ids contain '/', '@' and '#': they travel in the body
                b = self.body(); return self.send(200, ops.lora_update(str(b.get('id') or ''), b.get('enabled'), b.get('tasks')))
            if P and parts == ['loras', 'loadcheck']:
                b = self.body(); lid, on = str(b.get('id') or ''), str(b.get('model') or '') or None; return self.send(202, svc.jobs.start('loadcheck', lambda progress: ops.lora_load_check(lid, progress, on), label=on or ''))
            if G and parts == ['loras', 'model']: return self.send(200, ops.lora_model(arg('id')))
            if P and parts == ['lora-runtime']: return self.send(200, ops.runtime_save(self.body()))
            if G and parts == ['library', 'models']: return self.send(200, nsm().state(c.home))
            if G and parts == ['library', 'models', 'search']: return self.send(200, nsm().search(arg('q'), kind=q.get('kind', ['model'])[0]))
            if G and parts == ['library', 'models', 'repo']: return self.send(200, nsm().detail(arg('id')))
            if P and parts == ['library', 'models', 'update']:
                b = self.body(); nsm().update(b.get('name'), b.get('enabled'), b.get('specialism'), b.get('route'), main=b.get('main')); return self.send(200, nsm().state(c.home))
            if P and parts == ['library', 'models', 'install']:
                b = self.body(); repo, name = str(b.get('repo') or ''), str(b.get('file') or '')
                return self.send(202, svc.jobs.start('model-install', lambda progress, stop: nsm().install(repo, name, progress, stop), True, f'{repo} · {name}'))
            if P and parts == ['library', 'models', 'check']:
                name = str(self.body().get('name') or ''); return self.send(202, svc.jobs.start('model-check', lambda progress, stop: nsm().check(name, progress, stop=stop), True, name))
            if P and parts == ['library', 'models', 'repair']:
                name = str(self.body().get('name') or ''); return self.send(202, svc.jobs.start('model-repair', lambda progress, stop: nsm().repair_model(name, progress, stop=stop), True, name))
            if G and parts == ['hub', 'search']: return self.send(200, lib.hub_search(arg('q')))
            if G and parts == ['hub', 'repo']: return self.send(200, lib.hub_repo(arg('id'), arg('rev') or 'main'))
            if P and parts == ['loras', 'install']:
                b = self.body(); repo, rev, name = (str(b.get(k) or '') for k in ('repo', 'revision', 'file'))
                return self.send(202, svc.jobs.start('lora-install', lambda progress, stop: catalog.after_install(c.home, lib.lora_install(repo, rev, name, progress, stop), progress, stop), True, f'{repo} · {name}'))
            if P and parts == ['loras', 'classify']:  # costs the owner one Codex call per six LoRAs, so only on their click
                want = [str(x) for x in self.body().get('ids') or []][:200]
                return self.send(202, svc.jobs.start('lora-classify', lambda progress, stop: catalog.classify(c.home, want or None, progress, stop), True))
            if P and parts == ['loras', 'open-folder']: return self.send(200, lib.lora_folder(self.body().get('id')))
            if G and parts == ['mcp']: return self.send(200, lib.mcp_state(c.home))
            if P and parts == ['mcp', 'github-token']:
                return self.send(200, lib.save_github_token(c.home, self.body().get('token')))
            if P and parts == ['mcp', 'check']: return self.send(200, lib.mcp_check(c.home, self.body().get('name') or None))
            if P and parts == ['mcp', 'install']:
                b = self.body(); key = str(b.get('key') or ''); reg = str(b.get('registry') or '')
                run = (lambda progress: lib.mcp_install_registry(c.home, reg, str(b.get('version') or ''), b.get('values'), progress)) if reg else (lambda progress: lib.mcp_install(c.home, key, progress))
                return self.send(202, svc.jobs.start('mcp-install', lambda progress: mcplib.after_install(c.home, run(progress), progress), label=reg or key))
            if P and parts == ['mcp', 'search']: return self.send(200, mcplib.search(self.body().get('q'), lib.mcp.registry(c.home)))
            if G and parts == ['mcp', 'search']: return self.send(200, mcplib.search(q.get('q', [''])[0], lib.mcp.registry(c.home)))
            if G and parts == ['mcp', 'detail']: return self.send(200, mcplib.detail(q.get('name', [''])[0], q.get('version', [''])[0]))
            if P and parts == ['mcp', 'classify']:  # one Codex call per four servers, only on the owner's click
                names = self.body().get('names'); want = [str(x) for x in names][:40] if isinstance(names, list) else None
                return self.send(202, svc.jobs.start('mcp-classify', lambda progress, stop: mcplib.classify(c.home, want, progress, stop), True))
            if P and parts == ['mcp', 'disconnect']: return self.send(200, lib.mcp_disconnect(c.home, str(self.body().get('name') or '')))
            if P and parts == ['mcp', 'probe']:
                b = self.body(); return self.send(200, lib.mcp_probe(**({'home': c.home, 'name': str(b['name'])} if b.get('name') else {'command': b.get('command')})))
            if P and parts == ['mcp', 'save']:
                b = self.body(); return self.send(200, lib.mcp_save(c.home, b.get('name'), b.get('tools'), b.get('command'), bool(b.get('create')), b.get('card')))
            if parts[:1] == ['rea']:  # REA analysis engine: own CLI integration, not an MCP server
                import nightshift_rea as rea
                if G and parts == ['rea']: return self.send(200, rea.state(c.home))
                if P and parts == ['rea', 'latest']: return self.send(200, rea.state(c.home, rea.latest()))
                if P and parts in (['rea', 'install'], ['rea', 'check']) and c.active():
                    raise ValueError('Er loopt een run. Installeer of controleer REA als die klaar is; één zware taak tegelijk.')
                if P and parts == ['rea', 'install']:
                    b = self.body(); version = str(b.get('version') or '') or rea.latest()['version']; confirm = bool(b.get('confirm_major'))
                    rea.preflight(c.home, version, confirm)
                    return self.send(202, svc.jobs.start('rea-install', lambda progress: rea.install(c.home, version, progress, confirm), label=version))
                if P and parts == ['rea', 'check']:
                    v = str(self.body().get('version') or '') or None; return self.send(202, svc.jobs.start('rea-check', lambda progress: rea.check(c.home, progress, v), label=v or ''))
                if P and parts == ['rea', 'rollback']: return self.send(200, rea.rollback(c.home))
                if P and parts == ['rea', 'remove']: return self.send(200, rea.remove(c.home, str(self.body().get('version') or '')))
                if P and parts == ['rea', 'analyze']:
                    if c.active(): raise ValueError('Er loopt een run. Laat REA onderzoeken als die klaar is; één zware taak tegelijk.')
                    path = str(self.body().get('path') or ''); return self.send(202, svc.jobs.start('rea-analyze', lambda progress, stop: rea.analyze(c.home, path, progress, stop), True, Path(path).name))
                if P and parts == ['rea', 'ghidra', 'plan']: return self.send(200, rea.ghidra_plan())
                if P and parts == ['rea', 'ghidra', 'install']:
                    if c.active(): raise ValueError('Er loopt een run. Installeer Ghidra als die klaar is; één zware taak tegelijk.')
                    return self.send(202, svc.jobs.start('rea-ghidra', lambda progress, stop: rea.install_ghidra(c.home, progress, stop), True))
            if P and parts == ['service', 'restart']:  # one click: stop, (build), start, open a fresh window
                import nightshift_restart
                if c.active(): raise ValueError('Er loopt een run. Herstart de service als die klaar is.')
                if any(j['state'] == 'running' for j in svc.jobs.get()): raise ValueError('Er loopt nog een achtergrondtaak. Wacht tot die klaar is.')
                build = bool(self.body().get('build', True)) and nightshift_restart.source_dir() is not None
                nightshift_restart.spawn(c.home, svc.port, os.getpid(), build)
                threading.Timer(1.0, svc.shutdown).start()
                return self.send(202, {'restarting': True, 'build': build})
            if G and parts == ['service', 'restart-log']:
                f = c.home / 'restart.log'; return self.send(200, {'log': f.read_text(encoding='utf-8', errors='replace')[-4000:] if f.is_file() else ''})
            if G and parts == ['jobs']: return self.send(200, {'jobs': svc.jobs.get()})
            if P and parts == ['jobs', 'cancel']: return self.send(200, svc.jobs.cancel(str(self.body().get('id') or '')))
            if G and parts == ['settings']: return self.send(200, ops.settings(c.home))
            if parts[:1] == ['intelligence'] and len(parts) > 1:  # U02: owner management; all checks are server-side in mc_admin
                from nightshift_nie import mc_admin
                from nightshift_nie.contracts import ContractError as NieError
                from nightshift_intelligence_service import DATA as idata
                adm = mc_admin.Admin(idata); sub = parts[1:]; arg = lambda k, d=None: (q.get(k) or [d])[0]
                ctx = {'kind': getattr(self, 'auth_kind', None), 'run_active': bool(c.active()), 'session_id': (getattr(self, 'auth_session', None) or {}).get('csrf')}
                try:
                    if G and sub == ['memory']: return self.send(200, adm.memory_list(arg('status'), arg('type'), arg('q'), arg('offset', 0), arg('limit', 50)))
                    if G and len(sub) == 2 and sub[0] == 'memory': return self.send(200, adm.memory_detail(sub[1]))
                    if G and sub == ['models']: return self.send(200, adm.explain(arg('task', 'default')))
                    if G and sub == ['policy']: return self.send(200, adm.policy_state())
                    if G and sub == ['audit']: return self.send(200, adm.audit(arg('offset', 0), arg('limit', 50)))
                    if G and sub == ['export']: return self.send(200, adm.export())
                    if P and sub == ['memory', 'invalidate']: return self.send(200, adm.memory_invalidate(ctx, self.body()))
                    if P and sub == ['memory', 'delete']: return self.send(200, adm.memory_delete(ctx, self.body()))
                    if P and sub == ['models', 'pin']: return self.send(200, adm.model_pin(ctx, self.body()))
                    if P and sub == ['policy', 'apply']: return self.send(200, adm.policy_apply(ctx, self.body(), ctx['run_active']))
                    if P and sub == ['policy', 'rollback']: return self.send(200, adm.policy_rollback(ctx, self.body()))
                    if P and sub == ['policy', 'mode']: return self.send(200, adm.set_mode(ctx, self.body()))
                except NieError as e:
                    return self.send({'DENIED': 403, 'NOT_FOUND': 404, 'BLOCKED': 409, 'STALE_REVISION': 409}.get(e.code, 400), {'error': e.message, 'code': e.code})
                return self.send(404, {'error': 'onbekende intelligence-actie'})
            if parts == ['intelligence']:  # U01: read-only NIE snapshot; no state owner, no actions
                if not G: return self.send(405, {'error': 'alleen lezen'})
                from nightshift_nie import mc_view
                from nightshift_intelligence_service import DATA as idata
                nie_cfg = ops.NIE_LEVELS.get(ops.nie_level(c.home))   # the switch that new runs use (Instellingen > NIE)
                return self.send(200, mc_view.snapshot(idata / 'intelligence.sqlite3', nie_cfg, idata / 'nie-policy',
                                                       (q.get('offset') or ['0'])[0], (q.get('limit') or ['50'])[0]))
            if P and parts == ['settings']: return self.send(200, ops.save_settings(c.home, self.body()))
            if P and parts == ['codex', 'usage']:
                from nightshift_codex_usage import usage
                return self.send(200, usage(self.body().get('refresh') is True))
            if P and parts == ['codex', 'test']: return self.send(200, ops.codex_test(self.body().get('command') or ''))
            if G and parts == ['helpers']: return self.send(200, ops.helpers_view(c.home, refresh=(q.get('refresh') or [''])[0] == '1' if isinstance(q.get('refresh'), list) else q.get('refresh') == '1'))
            if P and parts == ['helpers', 'add']: b = self.body(); return self.send(200, ops.helper_add(c.home, b.get('kind'), b.get('name'), b.get('api'), b.get('key')))
            if P and parts == ['helpers', 'api']: b = self.body(); return self.send(200, ops.helper_api_update(c.home, b.get('id'), b.get('api'), b.get('key')))
            if P and parts == ['helpers', 'api', 'models']: b = self.body(); return self.send(200, ops.helper_api_models(c.home, b.get('id'), b.get('base_url'), b.get('key')))
            if P and parts == ['helpers', 'api', 'test']: return self.send(200, ops.helper_api_test(c.home, str(self.body().get('id') or '')))
            if P and parts == ['helpers', 'remove']: return self.send(200, ops.helper_remove(c.home, str(self.body().get('id') or '')))
            if P and parts == ['helpers', 'logout']: return self.send(200, ops.helper_logout(c.home, str(self.body().get('id') or '')))
            if P and parts == ['helpers', 'login']: return self.send(200, ops.helper_login(c.home, str(self.body().get('id') or '')))
            if P and parts == ['client', 'ping']:
                svc.windows.ping(self.body().get('id') or ''); style_windows(); return self.send(200, {'active': c.active()})
            if P and parts == ['client', 'bye']:
                svc.windows.bye(self.body().get('id') or ''); return self.send(200, {'ok': True})
            if P and parts == ['service', 'stop']:
                threading.Thread(target=lambda: (time.sleep(0.5), svc.shutdown()), daemon=True).start()
                return self.send(200, {'stopping': True, 'note': 'De service stopt. Runs die lopen gaan gewoon door; de V1.1-app neemt de wachtrij over.'})
            return self.send(404, {'error': 'onbekend pad of methode'})

        def run_ops(self, method, rid, rest, q):
            import nightshift_v2ops as ops
            c = svc.control; G, P = method == 'GET', method == 'POST'
            if G and rest in (['report'], ['handoff'], ['log']): return self.send(200, ops.run_texts(c, rid, rest[0]))
            if G and rest == ['sessions','recovered']:
                import nightshift_followup as follow
                return self.send(200, follow.recovered(c, rid))
            if P and rest == ['sessions','from-bootstrap']:
                import nightshift_followup as follow
                body = self.body(); return self.send(200, follow.from_bootstrap(c, rid, body.get('path'), body.get('variant')))
            if P and rest in (['sessions','propose'], ['sessions','approve-plan']):
                import nightshift_followup as follow
                body = self.body()
                if rest[-1] == 'propose':
                    return self.send(202, svc.jobs.start('followup', lambda progress, stop: follow.propose(c, rid, body.get('feedback'), progress, stop), True, rid))
                return self.send(200, follow.approve(c, rid, body))
            if P and rest == ['auto-approval']:
                return self.send(200, c.set_approval_policy(rid, self.body().get('mode')))
            if G and rest == ['sessions']: return self.send(200, ops.sessions_view(c, rid))
            if G and rest == ['qt-probe']:
                from nightshift_qml import view
                return self.send(200, view(c.run_dir(rid)))
            if G and rest == ['quality']: return self.send(200, ops.quality(c, rid))
            if G and len(rest) == 3 and rest[0] == 'cycles' and rest[1].isdigit() and rest[2] in ('files', 'diff'):
                try:
                    if rest[2] == 'files': return self.send(200, ops.cycle_files(c, rid, int(rest[1])))
                    return self.send(200, ops.cycle_file_diff(c, rid, int(rest[1]), (q.get('path') or [''])[0]))
                except ValueError as e: return self.send(400, {'error': str(e)})
            if G and rest == ['screenshots']: return self.send(200, ops.screenshots(c, rid))
            if G and rest == ['codex']: return self.send(200, ops.codex_view(c, rid))
            if G and rest == ['microtasks']: return self.send(200, ops.microtask_view(c, rid))
            if G and rest == ['adopt']: return self.send(200, ops.adopt_plan(c, rid))
            if P and rest == ['adopt']:
                b = self.body()
                if b.get('confirm') is not True: raise ValueError('bevestiging ontbreekt')
                return self.send(202, svc.jobs.start('adopt', lambda progress: ops.adopt_run(c, rid, bool(b.get('force')), progress)))
            if P and rest == ['restore']:
                if self.body().get('confirm') is not True: raise ValueError('bevestiging ontbreekt')
                return self.send(202, svc.jobs.start('restore', lambda progress: ops.restore_run(c, rid, progress)))
            if P and rest == ['copy-to']:
                b = self.body(); return self.send(202, svc.jobs.start('copy', lambda progress: ops.copy_candidate(c, rid, b.get('target') or '', progress)))
            if G and rest == ['preview']: return self.send(200, svc.previews.info(c, rid))
            if P and rest == ['preview']: return self.send(200, svc.previews.start(c, rid))
            if P and rest == ['open-folder']: return self.send(200, ops.open_folder(c, rid, self.body().get('which') or 'work'))
            if G and rest == ['codex', 'file']: return self.send(200, ops.codex_file(c, rid, (q.get('path') or [''])[0] if isinstance(q.get('path'), list) else q.get('path')))
            if G and rest == ['continue']: return self.send(200, ops.continue_draft(c, rid))
            if G and rest == ['config']: return self.send(200, c.config(rid))
            if P and rest == ['recover-start']:
                return self.send(200, {'id': c.recover_start(rid, self.body().get('confirm'))})
            if P and rest == ['resume-qa']:
                body = self.body()
                return self.send(200, {'ok': c.resume_qa(rid, body.get('confirm'), retry_repair=body.get('retry_repair') is True)})
            if P and rest == ['resume']: return self.send(200, {'ok': c.resume(rid)})
            if P and rest == ['delete']: return self.send(200, {'moved_to': str(c.delete_run(rid))})
            if P and len(rest) == 3 and rest[0] == 'sessions':
                sid, act = rest[1], rest[2]; b = self.body()
                if act == 'accept': return self.send(200, {'ok': c.accept_session(rid, sid, b.get('note') or '')})
                if act == 'park': return self.send(200, {'ok': c.park_session(rid, sid, b.get('note') or '')})
                if act in ('approve', 'reject'): return self.send(200, {'ok': c.approve(rid, sid, act, b.get('note') or '')})
                if act == 'update': c.update_session(rid, dict(b, id=sid)); return self.send(200, {'ok': True})
                if act == 'delete': c.delete_session(rid, sid); return self.send(200, {'ok': True})
            if P and rest == ['sessions', 'add']: return self.send(200, {'id': c.add_session(rid, self.body())})
            return self.send(404, {'error': 'onbekend pad of methode'})

        def artifact(self, run, rel):
            p = safe_artifact(run, rel); data = p.read_bytes()
            ctype = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif', '.json': 'application/json'}.get(p.suffix.lower()) or 'text/plain'
            if p.suffix.lower() in ('.html', '.js', '.mjs', '.css'): ctype = 'text/plain'  # shown as text, never executed
            self.send_response(200); self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith('text') or ctype.endswith('json') else ''))
            self.send_header('Content-Length', str(len(data))); self.send_header('Cache-Control', 'max-age=60'); self.security_headers(); self.end_headers(); self.wfile.write(data)

        def chat(self, rid, run, d):
            import base64, tempfile
            import nightshift_chat as nc
            text = str(d.get('text') or '').strip(); mode = d.get('mode') or 'auto'; image = None
            if d.get('image'):  # data URL from paste/screenshot: PNG/JPEG only, validated again by the feedback module
                m = re.fullmatch(r'data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)', str(d['image']))
                if not m: raise ValueError('afbeelding moet PNG of JPEG zijn')
                raw = base64.b64decode(m.group(2))
                if len(raw) > 10 * 1024 * 1024: raise ValueError('afbeelding groter dan 10 MiB')
                image = Path(tempfile.gettempdir()) / 'nightshift-chat' / f'v2-{int(time.time() * 1000)}.{ "png" if m.group(1) == "png" else "jpg"}'
                image.parent.mkdir(parents=True, exist_ok=True); image.write_bytes(raw)
            if mode in ('side', 'side-yes', 'side-no'):
                import nightshift_side as side
                if mode != 'side': return self.send(200, {'route': mode, 'session': side.decide(svc.control, run, d.get('draft'), mode == 'side-yes')})
                job = svc.chat_jobs.get(rid)
                if job and not job.done: raise ValueError('Codex is nog bezig met je vorige bericht.')
                svc.chat_jobs[rid] = side.ask(svc.control, run, text, str(image) if image else None, d.get('feedback'))
                return self.send(202, {'route': 'side', 'busy': True})
            route = 'command' if text.startswith('/') else (nc.classify(text) if mode == 'auto' else mode)
            if route == 'question':
                job = svc.chat_jobs.get(rid)
                if job and not job.done: raise ValueError('Codex is nog bezig met de vorige vraag.')
                svc.chat_jobs[rid] = nc.ask(str(run), text, str(image) if image else None)
                return self.send(202, {'route': 'question', 'busy': True})
            prio = d.get('priority') or 'normaal'
            if prio not in ('kritiek', 'normaal', 'info'): raise ValueError('prioriteit: kritiek, normaal of info')
            reply = nc.handle(str(run), text, str(image) if image else None, priority=prio) if route != 'command' else nc.handle(str(run), text, str(image) if image else None)
            return self.send(200, {'route': route, 'reply': reply})

        def stream(self, run, q):
            """Server-Sent Events. 'event' messages carry id = events.jsonl line number (resume with Last-Event-ID)."""
            try: after = int(self.headers.get('Last-Event-ID') or (q.get('after') or ['0'])[0] or 0)
            except ValueError: after = 0
            self.send_response(200); self.send_header('Content-Type', 'text/event-stream; charset=utf-8'); self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'keep-alive'); self.send_header('X-Accel-Buffering', 'no'); self.security_headers(); self.end_headers()
            self.close_connection = True

            def out(kind, data, eid=None):
                msg = (f'id: {eid}\n' if eid is not None else '') + f'event: {kind}\n' + ''.join(f'data: {line}\n' for line in json.dumps(data, ensure_ascii=False, default=str).split('\n')) + '\n'
                self.wfile.write(msg.encode('utf-8')); self.wfile.flush()

            out('hello', {'run': run.name, 'after': after, 'retry_ms': 2000})
            self.wfile.write(b'retry: 2000\n\n'); self.wfile.flush()
            last_live = None; last_state = None; chat_n = None; last_health = 0; beat = time.time(); new_events = True
            import nightshift_feedback as fb
            tail = EventTail(run / 'events.jsonl', after)
            if not after and (q.get('recent') or [''])[0] == '1':   # a new window: one message instead of the whole history in pieces
                ev = tail.opening()
                if ev: out('events', {'events': ev, 'last': tail.after, 'partial': True}, eid=tail.after)
            while not svc.stop_flag.is_set():
                ev = tail.rows(300)
                if ev:
                    out('events', {'events': ev, 'last': tail.after}, eid=tail.after); new_events = True
                    if len(ev) == 300: continue  # backlog: send the next batch right away
                live = _json(run / 'live.json')
                if isinstance(live, dict) and live != last_live:
                    out('live', live_delta(last_live, live)); last_live = live
                st = _json(run / 'state.json')
                if isinstance(st, dict) and st != last_state:
                    last_state = st; out('state', run_summary(svc.control, run.name))
                rows = fb.chat(run)
                if chat_n is None: chat_n = len(rows)
                elif len(rows) != chat_n:
                    out('chat', {'rows': rows[chat_n:], 'busy': bool(svc.chat_jobs.get(run.name) and not svc.chat_jobs[run.name].done)}); chat_n = len(rows)
                if new_events and time.time() - last_health > 10:
                    out('health', nh.diagnose(run, home=svc.control.home)); last_health = time.time(); new_events = False
                if time.time() - beat > 15: self.wfile.write(b': ping\n\n'); self.wfile.flush(); beat = time.time()
                time.sleep(0.5)
    H.do_GET = lambda self: self.handle_any('GET')
    H.do_POST = lambda self: self.handle_any('POST')
    H.do_DELETE = lambda self: self.handle_any('DELETE')
    return H


# ---------- launcher ----------
def edge_path():
    for p in (r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'):
        if Path(p).is_file(): return p
    return None


APP_TITLE = 'NightShift Mission Control'

def app_windows():
    """Visible top-level windows that show Mission Control (the Edge app window, or a browser tab that is in front)."""
    if os.name != 'nt': return []
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32; found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd): return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1); user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith(APP_TITLE): found.append(hwnd)
        return True
    user32.EnumWindows(proc(visit), 0)
    return found

# 16-12 owner: "kunnen we dit ook gestyled hebben de windows bars?" An Edge --app window ignores the page's theme-color
# (only an installed app uses it), so Windows 11 colours the caption itself: dark mode, house colours. Older Windows ignores it.
BAR, BAR_TEXT, BAR_BORDER = (0x08, 0x0a, 0x1c), (0xf8, 0xc4, 0x6e), (0x28, 0x2a, 0x58)


def style_windows(hwnds=None):
    if os.name != 'nt': return 0
    import ctypes
    from ctypes import wintypes
    try: dwm = ctypes.windll.dwmapi
    except OSError: return 0
    ref = lambda rgb: rgb[0] | (rgb[1] << 8) | (rgb[2] << 16)          # COLORREF 0x00BBGGRR
    done = 0
    for h in (app_windows() if hwnds is None else hwnds):
        for attr, value in ((20, 1), (35, ref(BAR)), (36, ref(BAR_TEXT)), (34, ref(BAR_BORDER))):   # dark mode, caption, text, border
            v = ctypes.c_int(value)
            ok = dwm.DwmSetWindowAttribute(wintypes.HWND(h), attr, ctypes.byref(v), ctypes.sizeof(v)) == 0
        done += ok
    return done


def already_open_notice(hwnds):
    """16-12 owner: opening NightShift a second time gives a message and starts nothing; the open window comes to the front."""
    import ctypes
    user32 = ctypes.windll.user32
    user32.MessageBoxW(0, 'NightShift draait al.\n\nHet venster van Mission Control is al open; er wordt geen tweede gestart.',
                       'NightShift', 0x00000040 | 0x00010000 | 0x00040000)   # information icon, set foreground, topmost
    hwnd = hwnds[0]
    if user32.IsIconic(hwnd): user32.ShowWindow(hwnd, 9)                     # SW_RESTORE
    user32.SetForegroundWindow(hwnd)

def open_app(home=None, port=DEFAULT_PORT, wait=20):
    """Start the service when it is not running (detached, survives this process), then open the Edge app window."""
    c = Control(home); info = c.service_info()
    if not info:
        exe = Path(sys.executable); exe = exe.with_name('pythonw.exe') if exe.with_name('pythonw.exe').is_file() else exe
        flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0) | getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        args = [str(exe), str(Path(__file__).resolve()), '--port', str(port)] + (['--home', str(home)] if home else [])
        subprocess.Popen(args, cwd=str(Path(__file__).parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
        t0 = time.time()
        while time.time() - t0 < wait and not info: time.sleep(0.3); info = c.service_info()
        if not info: raise RuntimeError('De NightShift-service startte niet binnen ' + str(wait) + ' s.')
    port = int(info['port'])
    req = Request(f'http://127.0.0.1:{port}/v2/launch', data=b'{}', method='POST', headers={'Authorization': 'Bearer ' + c.api_token(), 'Host': f'127.0.0.1:{port}', 'Content-Type': 'application/json'})
    code = json.loads(urlopen(req, timeout=10).read().decode('utf-8'))['code']
    url = f'http://127.0.0.1:{port}/auth?code={quote(code)}'
    edge = edge_path()
    if edge: subprocess.Popen([edge, f'--app={url}', '--window-size=1600,1000'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        import webbrowser; webbrowser.open(url)
    return port


def main():
    ap = argparse.ArgumentParser(description='NightShift Service (V2)')
    ap.add_argument('--port', type=int, default=DEFAULT_PORT); ap.add_argument('--home'); ap.add_argument('--open', action='store_true')
    a = ap.parse_args()
    if a.open:
        open_windows = app_windows()   # only the shortcut checks; a restart opens its fresh window through open_app directly
        if open_windows: already_open_notice(open_windows); return
        open_app(a.home, a.port); return
    control = Control(a.home)
    try: lock = acquire_instance(control.home)
    except AlreadyRunning as e: print(e, flush=True); sys.exit(2)
    try:
        svc = Service(control, a.port)
        print(f'NightShift-service {VERSION} op http://127.0.0.1:{svc.port}/ (pid {os.getpid()})', flush=True)
        svc.serve()
    finally: lock.unlink(missing_ok=True)


if __name__ == '__main__': main()
