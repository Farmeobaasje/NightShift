"""Night Shift V1.0 local HTTP API (127.0.0.1 only, bearer token). Same operations as the UI and nsctl.

Start: from the launcher (Night Shift → Platform → API aan) or standalone: python nightshift_api.py --port 8765
Token: <data folder>/api-token.txt   Header: Authorization: Bearer <token>

GET  /v1/health                         version, active run
GET  /v1/runs                           runs with status
GET  /v1/runs/{id}                      state, config summary, sessions
GET  /v1/runs/{id}/events?offset=N      new events since byte offset N -> {events, offset}
GET  /v1/runs/{id}/report               MORNING-REPORT.md (text/markdown)
POST /v1/runs                           {"bootstrap": {...} | "bootstrap_path": "...", "idea": "name"?, "overrides": {...}?} -> start or queue
POST /v1/runs/{id}/stop | /resume
POST /v1/runs/{id}/sessions             {"session": {...}}  (active run)
POST /v1/runs/{id}/approve              {"session": "id", "decision": "approve"|"reject", "note": "..."}
GET  /v1/runs/{id}/adopt                plan for adopting into the original   POST same with {"confirm": true} | POST /v1/runs/{id}/restore
GET  /v1/queue    DELETE /v1/queue/{item}
GET  /v1/presets  POST /v1/bootstrap/validate {"bootstrap": {...}}
GET  /v1/models                         local Ollama models
"""
from __future__ import annotations
import argparse, hmac, json, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

import nightshift_profiles as pr
from nightshift_control import Control, ControlError
from nightshift import VERSION

MAX_BODY = 4 * 1024 * 1024

def make_handler(control, token, port):
    allowed_hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
    class Handler(BaseHTTPRequestHandler):
        server_version = 'NightShift/' + VERSION
        def log_message(self, *a): pass
        def send(self, code, obj=None, text=None, ctype='application/json'):
            body = (text if text is not None else json.dumps(obj, ensure_ascii=False, default=str)).encode('utf-8')
            self.send_response(code); self.send_header('Content-Type', ctype + '; charset=utf-8'); self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store'); self.send_header('X-Content-Type-Options', 'nosniff'); self.end_headers(); self.wfile.write(body)
        def guard(self):
            # DNS-rebinding protection + token. No CORS headers are ever sent, so browsers cannot call the API cross-origin.
            if self.headers.get('Host') not in allowed_hosts: self.send(403, {'error': 'host niet toegestaan'}); return False
            auth = self.headers.get('Authorization') or ''
            if not (auth.startswith('Bearer ') and hmac.compare_digest(auth[7:].strip(), token)): self.send(401, {'error': 'token vereist (Authorization: Bearer …)'}); return False
            return True
        def body(self):
            n = int(self.headers.get('Content-Length') or 0)
            if n > MAX_BODY: raise ControlError('verzoek te groot')
            raw = self.rfile.read(n) if n else b'{}'
            try: d = json.loads(raw or b'{}')
            except ValueError: raise ControlError('ongeldige JSON')
            if not isinstance(d, dict): raise ControlError('JSON-object verwacht')
            return d
        def route(self, method):
            if not self.guard(): return
            u = urlsplit(self.path); parts = [x for x in u.path.split('/') if x]; q = parse_qs(u.query)
            try:
                if parts[:1] != ['v1']: return self.send(404, {'error': 'onbekend pad'})
                p = parts[1:]
                if method == 'GET' and p == ['health']: return self.send(200, {'ok': True, 'version': VERSION, 'active': control.active(), 'queue': len(control.queue())})
                if method == 'GET' and p == ['runs']: return self.send(200, {'runs': control.list_runs()})
                if method == 'GET' and p == ['presets']: return self.send(200, {'presets': {k: {'label': v.get('label'), 'description': v.get('description')} for k, v in pr.all_presets().items()}})
                if method == 'GET' and p == ['queue']: return self.send(200, {'items': [{k: v for k, v in x.items() if k != 'config'} for x in control.queue()]})
                if method == 'DELETE' and len(p) == 2 and p[0] == 'queue': return self.send(200, {'remaining': control.dequeue(p[1])})
                if method == 'GET' and p == ['models']:
                    import nightshift_perf as perf
                    return self.send(200, {'models': [{'name': m.get('name'), 'size': m.get('size'), 'details': m.get('details')} for m in perf.ollama('/api/tags').get('models', [])]})
                if method == 'POST' and p == ['bootstrap', 'validate']: return self.send(200, {'errors': pr.validate_bootstrap(self.body().get('bootstrap'))})
                if method == 'POST' and p == ['runs']:
                    d = self.body()
                    if d.get('bootstrap_path'): boot = pr.load_bootstrap(d['bootstrap_path'])
                    else:
                        boot = d.get('bootstrap'); errs = pr.validate_bootstrap(boot)
                        if errs: return self.send(400, {'error': 'bootstrap ongeldig', 'errors': errs})
                    variants = dict(pr.variants(boot)); label = d.get('idea') or 'Basis'
                    if label not in variants: return self.send(400, {'error': f'idee niet gevonden: {label}', 'ideas': list(variants)})
                    rid, started, pos = control.start(pr.run_config(variants[label], d.get('overrides')), f'{boot.get("name")} · {label}')
                    return self.send(201 if started else 202, {'run': rid, 'started': started, 'queue_position': pos})
                if len(p) >= 2 and p[0] == 'runs':
                    rid = p[1]; control.run_dir(rid); rest = p[2:]
                    if method == 'GET' and not rest:
                        cfg = control.config(rid)
                        return self.send(200, {'id': rid, 'state': control.state(rid), 'config': {k: cfg.get(k) for k in ('project', 'preset', 'model', 'num_ctx', 'hours', 'cycles', 'actions', 'bootstrap', 'idea', 'models', 'version')}, 'sessions': control.session_defs(rid), 'session_states': control.session_states(rid)})
                    if method == 'GET' and rest == ['events']:
                        ev, off = control.events(rid, (q.get('offset') or ['0'])[0]); return self.send(200, {'events': ev, 'offset': off})
                    if method == 'GET' and rest == ['report']:
                        t = control.report(rid); return self.send(200, text=t, ctype='text/markdown') if t is not None else self.send(404, {'error': 'nog geen rapport'})
                    if method == 'POST' and rest == ['stop']: return self.send(200, {'stopping': control.stop(rid)})
                    if method == 'POST' and rest == ['resume']: return self.send(200, {'resumed': control.resume(rid)})
                    if method == 'POST' and rest == ['sessions']: return self.send(201, {'session': control.add_session(rid, self.body().get('session') or {})})
                    if rest == ['adopt'] or rest == ['restore']:
                        import nightshift_adopt as ad
                        try:
                            if method == 'GET' and rest == ['adopt']: return self.send(200, ad.plan(control, rid))
                            if method == 'POST' and rest == ['adopt']:
                                d = self.body()
                                if d.get('confirm') is not True: return self.send(400, {'error': 'stuur {"confirm": true} om echt over te nemen; GET toont het plan'})
                                return self.send(200, ad.adopt(control, rid, force=bool(d.get('force'))))
                            if method == 'POST' and rest == ['restore']: return self.send(200, ad.restore(control, rid))
                        except ad.AdoptError as e: return self.send(409, {'error': str(e)})
                    if method == 'POST' and rest == ['approve']:
                        d = self.body(); return self.send(200, {'ok': control.approve(rid, d.get('session'), d.get('decision', 'approve'), d.get('note', ''))})
                return self.send(404, {'error': 'onbekend pad of methode'})
            except (ControlError, ValueError) as e: return self.send(400, {'error': str(e)})
            except Exception as e: return self.send(500, {'error': f'{type(e).__name__}: {e}'[:500]})
        def do_GET(self): self.route('GET')
        def do_POST(self): self.route('POST')
        def do_DELETE(self): self.route('DELETE')
    return Handler

class ApiServer:
    def __init__(self, control=None, port=8765):
        self.control = control or Control(); self.port = int(port); self.token = self.control.api_token()
        self.httpd = ThreadingHTTPServer(('127.0.0.1', self.port), make_handler(self.control, self.token, self.port)); self.port = self.httpd.server_port
        self.httpd.RequestHandlerClass = make_handler(self.control, self.token, self.port)
        self.thread = None
    def start(self):
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True); self.thread.start(); return self
    def stop(self):
        self.httpd.shutdown(); self.httpd.server_close()

def main():
    ap = argparse.ArgumentParser(description='Night Shift lokale API'); ap.add_argument('--port', type=int, default=8765); ap.add_argument('--home'); a = ap.parse_args()
    srv = ApiServer(Control(a.home), a.port).start()
    print(f'Night Shift API op http://127.0.0.1:{srv.port}/v1/health — token in {srv.control.token_file}', flush=True)
    try:
        while True:
            time.sleep(10)
            try: srv.control.pump()
            except Exception as e: print('wachtrij:', e, flush=True)
    except KeyboardInterrupt: srv.stop()
if __name__ == '__main__': main()
