"""OpenAI-compatible API as an outside helper (owner 18-12): any service with /v1/chat/completions (OpenAI, DeepSeek,
OpenRouter, a reseller, a local server) can join the helper ladder next to Codex and Claude Code.

An API has no hands of its own, so Night Shift gives it tools through function calling, with the same three access modes as
Codex and Claude Code (owner 18-12: "evenveel rechten als de rest"):
  advies      list_files, read_file, grep
  projectmap  + write_file, replace_in_file and run_command, confined to the project (commands run in the Docker sandbox)
  volledig    the same tools without confinement: any file and any command on this pc
Everything it changes goes through the same policy check and independent verification as a Codex turn; every tool call is logged.

The key is stored in the account's own folder (~/.nightshift-accounts/<id>/api-key), never in the Night Shift data folder,
a run folder, a log or an answer of the service; screens only see its last four characters.
Paid per request, so every account has a budget (tokens, and money when the owner gives prices); at the limit the turn stops
with a "quota" failure and the next helper takes over. Standard library only.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

MAX_TOKENS_RUN = 400_000      # default token budget per account per run
MAX_TOOL_ROUNDS = 80
CMD_TIMEOUT, CMD_MAX, CMD_CHARS, CMD_OUT = 300, 900, 8000, 12000
READ_LIMIT = 400              # lines per read_file
TIMEOUT = 300
URL_RE = re.compile(r'^(https://[^\s/]+|http://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?)(/[^\s?#]*)?$', re.I)


# ---------------------------------------------------------------- settings and key
def clean_url(url):
    u = str(url or '').strip().rstrip('/')
    if u.endswith('/chat/completions'): u = u[: -len('/chat/completions')]
    if not URL_RE.match(u): raise ValueError('Basis-URL: gebruik https://… (of http://localhost voor een server op deze pc).')
    return u


def key_file(folder): return Path(folder) / 'api-key'


def save_key(folder, key):
    key = str(key or '').strip()
    if not key or len(key) > 400 or re.search(r'\s', key): raise ValueError('Vul een geldige API-sleutel in (één woord, zonder spaties).')
    Path(folder).mkdir(parents=True, exist_ok=True); key_file(folder).write_text(key, encoding='utf-8')


def read_key(folder):
    try: return key_file(folder).read_text(encoding='utf-8').strip() or None
    except OSError: return None


def key_hint(folder):
    k = read_key(folder)
    return ('…' + k[-4:]) if k else ''


def usage_file(folder): return Path(folder) / 'usage.json'


def usage(folder):
    try: return json.loads(usage_file(folder).read_text(encoding='utf-8'))
    except (OSError, ValueError): return {'tokens_in': 0, 'tokens_out': 0, 'cost': 0.0, 'requests': 0, 'runs': {}}


def cost_of(acc, tin, tout):
    pin, pout = acc.get('price_in'), acc.get('price_out')
    if pin is None and pout is None: return None
    return round((tin * float(pin or 0) + tout * float(pout or 0)) / 1_000_000, 6)


def record(folder, acc, run_id, tin, tout):
    u = usage(folder); c = cost_of(acc, tin, tout) or 0.0
    u['tokens_in'] += tin; u['tokens_out'] += tout; u['cost'] = round(u.get('cost', 0) + c, 6); u['requests'] = u.get('requests', 0) + 1
    r = u.setdefault('runs', {}).setdefault(str(run_id or 'los'), {'tokens': 0, 'cost': 0.0})
    r['tokens'] += tin + tout; r['cost'] = round(r['cost'] + c, 6)
    try: usage_file(folder).write_text(json.dumps(u, indent=1), encoding='utf-8')
    except OSError: pass
    return u


def over_budget(folder, acc, run_id):
    """'' or why the budget is used up (the text contains "quota" so the ladder treats it as a limit)."""
    u = usage(folder); r = (u.get('runs') or {}).get(str(run_id or 'los')) or {}
    cap = int(acc.get('max_tokens_run') or MAX_TOKENS_RUN)
    if r.get('tokens', 0) >= cap: return f'budget (quota) bereikt: {r["tokens"]:,} van {cap:,} tokens in deze run'.replace(',', '.')
    money = acc.get('max_cost')
    if money is not None and u.get('cost', 0) >= float(money): return f'budget (quota) bereikt: {u["cost"]:.2f} van {float(money):.2f} besteed'
    return ''


# ---------------------------------------------------------------- HTTP
class ApiError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None   # a redirect would carry the key to another address


_opener = urllib.request.build_opener(_NoRedirect)
_quirks = {}   # (base, model) -> request fields this model refuses (newer OpenAI models: max_tokens, temperature)


def _request(url, key, body=None, timeout=TIMEOUT):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = urllib.request.Request(url, data=data, method='POST' if body is not None else 'GET',
                                 headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json', 'User-Agent': 'NightShift'})
    try:
        with _opener.open(req, timeout=timeout) as r: return json.loads(r.read().decode('utf-8', 'replace') or '{}')
    except urllib.error.HTTPError as e:
        try: msg = e.read().decode('utf-8', 'replace')[:400]
        except Exception: msg = ''
        msg = msg.replace(key, '***') if key else msg
        word = {401: 'invalid api key (401)', 403: 'unauthorized (403)', 402: 'insufficient credit (402)', 429: 'rate limit (429)'}.get(e.code, f'HTTP {e.code}')
        raise ApiError(f'{word}: {msg}') from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ApiError(f'niet bereikbaar: {str(getattr(e, "reason", e))[:200]}') from None
    except ValueError:
        raise ApiError('het antwoord was geen JSON') from None


def list_models(base, key):
    d = _request(clean_url(base) + '/models', key, timeout=30)
    return sorted({str(m.get('id')) for m in (d.get('data') or []) if isinstance(m, dict) and m.get('id')})


def chat(base, key, model, messages, tools=None, max_tokens=8000):
    """One request. Returns (message, tokens in, tokens out, finish reason). Tokens are estimated when the service omits them."""
    base = clean_url(base); bad = _quirks.setdefault((base, model), set())
    while True:
        body = {'model': model, 'messages': messages, ('max_completion_tokens' if 'max_tokens' in bad else 'max_tokens'): max_tokens}
        if 'temperature' not in bad: body['temperature'] = 0.2
        if tools: body['tools'] = tools; body['tool_choice'] = 'auto'
        try: d = _request(base + '/chat/completions', key, body); break
        except ApiError as e:
            field = next((f for f in ('max_tokens', 'temperature') if f in str(e) and f not in bad), None) if str(e).startswith('HTTP 400') else None
            if not field: raise
            bad.add(field)
    if not isinstance(d, dict): raise ApiError('onverwacht antwoord van de API')
    if d.get('error'): raise ApiError(str(d['error']).replace(key, '***')[:300])
    if not d.get('choices'): raise ApiError('het antwoord bevat geen choices; controleer de basis-URL')
    ch = d['choices'][0]; msg = ch.get('message') or {}; u = d.get('usage') or {}
    tin, tout = int(u.get('prompt_tokens') or 0), int(u.get('completion_tokens') or 0)
    if not tin and not tout:  # no usage reported: the budget must still count (about 4 characters per token)
        tin = len(json.dumps(body, ensure_ascii=False)) // 4 + 1; tout = len(json.dumps(msg, ensure_ascii=False)) // 4 + 1
    return msg, tin, tout, ch.get('finish_reason')


def test(base, key, model):
    """A one-line round trip: proves URL, key and model work. Returns the reply text."""
    msg, tin, tout, _ = chat(base, key, model, [{'role': 'user', 'content': 'Reply with exactly: ok'}], max_tokens=512)  # room for models that think first
    return str(msg.get('content') or '').strip()[:40], tin, tout


# ---------------------------------------------------------------- file tools (confined to the project)
def _fn(name, desc, props, req):
    return {'type': 'function', 'function': {'name': name, 'description': desc, 'parameters': {'type': 'object', 'properties': props, 'required': req}}}


S = {'type': 'string'}; I = {'type': 'integer'}
READ_TOOLS = [
    _fn('list_files', 'List project files (relative paths), optionally filtered by a glob like "src/**/*.kt".', {'glob': S}, []),
    _fn('read_file', f'Read lines of a project file (max {READ_LIMIT} per call), with line numbers.', {'path': S, 'start': I, 'count': I}, ['path']),
    _fn('grep', 'Search project files for a regular expression; returns path:line: text.', {'pattern': S, 'glob': S}, ['pattern']),
]
WRITE_TOOLS = [
    _fn('write_file', 'Create a file or replace its whole content.', {'path': S, 'content': S}, ['path', 'content']),
    _fn('replace_in_file', 'Replace one exact, unique piece of text in a file.', {'path': S, 'old': S, 'new': S}, ['path', 'old', 'new']),
]
COMMAND_TOOL = _fn('run_command', 'Run one shell command and return its exit code and output. timeout in seconds (default 300, max 900).', {'command': S, 'timeout': I}, ['command'])
SKIP_DIRS = {'.git', 'node_modules', 'dist', 'build', '.gradle', '.nightshift', '__pycache__', '.idea', 'coverage', '.cache'}


def _files(base, pattern=None, check_path=None, limit=3000):
    """Project files the policy lets a helper read: secrets such as .env never go to an outside service."""
    base = Path(base); out = []
    for folder, dirs, names in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for n in sorted(names):
            r = (Path(folder) / n).relative_to(base).as_posix()
            if pattern and not (fnmatch.fnmatch(r, pattern) or fnmatch.fnmatch(r, pattern.replace('**/', ''))): continue
            if check_path:
                try: check_path(r, False)
                except (ValueError, OSError): continue
            out.append(r)
            if len(out) >= limit: return out
    return out


def _write(p, text):
    """Keep the line endings of an existing file (Python on Windows would turn every LF into CRLF)."""
    crlf = p.is_file() and b'\r\n' in p.read_bytes(); text = text.replace('\r\n', '\n')
    p.write_bytes((text.replace('\n', '\r\n') if crlf else text).encode('utf-8'))


def host_command(cwd, cmd, timeout, env=None, check=None, kill=None):
    """'volledig' only: one command on this pc (PowerShell on Windows). Output goes to a file, so a server it leaves behind
    cannot keep the turn waiting on an open pipe."""
    if os.name == 'nt':
        argv = ['powershell', '-NoProfile', '-NonInteractive', '-Command',
                '[Console]::OutputEncoding = [Text.Encoding]::UTF8\n' + cmd + '\nif ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }']
    else: argv = ['sh', '-c', cmd]
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        end = time.monotonic() + timeout; late = False
        try:
            while proc.poll() is None:
                if check: check()
                if time.monotonic() > end: late = True; break
                try: proc.wait(0.3)
                except subprocess.TimeoutExpired: pass
        finally:
            if proc.poll() is None: (kill or (lambda p: p.kill()))(proc); proc.wait(30)
        out.seek(0); text = out.read().decode('utf-8', 'replace').strip()
    if len(text) > CMD_OUT: text = text[:3000] + f'\n… [{len(text) - CMD_OUT} characters left out] …\n' + text[-(CMD_OUT - 3000):]
    return (f'TIMEOUT after {timeout} s; stopped' if late else f'exit {proc.returncode}') + '\n' + (text or '(no output)')


def run_tool(base, name, args, may_write, check_path, command=None):
    """Result text of one tool call. `check_path(rel, write)` raises ValueError for a path outside the policy."""
    base = Path(base); args = args if isinstance(args, dict) else {}
    try:
        if name == 'list_files':
            fs = _files(base, args.get('glob') or None, check_path); return '\n'.join(fs[:800]) + (f'\n… {len(fs) - 800} more' if len(fs) > 800 else '') or '(no files)'
        if name == 'read_file':
            rel = str(args.get('path') or ''); p = check_path(rel, False)
            lines = p.read_text(encoding='utf-8', errors='replace').splitlines()
            a = max(1, int(args.get('start') or 1)); n = max(1, min(READ_LIMIT, int(args.get('count') or READ_LIMIT)))
            body = '\n'.join(f'{k}: {lines[k - 1]}' for k in range(a, min(len(lines), a + n - 1) + 1))
            return f'{rel} lines {a}-{min(len(lines), a + n - 1)} of {len(lines)}\n{body}'
        if name == 'grep':
            rx = re.compile(str(args.get('pattern') or ''), re.I); hits = []
            for rel in _files(base, args.get('glob') or None, check_path):
                if len(hits) >= 200: break
                try: text = (base / rel).read_text(encoding='utf-8', errors='strict')
                except (OSError, UnicodeDecodeError): continue
                hits += [f'{rel}:{k}: {l.strip()[:200]}' for k, l in enumerate(text.splitlines(), 1) if rx.search(l)][:200 - len(hits)]
            return '\n'.join(hits) or 'no matches'
        if name in ('write_file', 'replace_in_file'):
            if not may_write: return 'REFUSED: this helper may only advise (access mode "Alleen advies"); describe the change in your final answer.'
            rel = str(args.get('path') or ''); p = check_path(rel, True)
            if name == 'write_file':
                p.parent.mkdir(parents=True, exist_ok=True); _write(p, str(args.get('content') or '')); return f'OK: {rel} written'
            text = p.read_text(encoding='utf-8'); old = str(args.get('old') or '').replace('\r\n', '\n')
            if not old or text.count(old) != 1: return f'NOT CHANGED: the old text occurs {text.count(old) if old else 0} times in {rel}; it must occur exactly once. Read the file again.'
            _write(p, text.replace(old, str(args.get('new') or ''), 1)); return f'OK: {rel} changed'
        if name == 'run_command':
            if not command or not may_write: return 'REFUSED: commands are not available in this access mode.'
            cmd = str(args.get('command') or '').strip()
            if not cmd or len(cmd) > CMD_CHARS or '\x00' in cmd: return f'ERROR: give one command of at most {CMD_CHARS} characters; write file content with write_file.'
            return command(cmd, max(5, min(CMD_MAX, int(args.get('timeout') or CMD_TIMEOUT))))
        return f'unknown tool {name}'
    except (ValueError, TypeError, OSError, re.error) as e:
        return f'ERROR: {str(e)[:300]}'


# ---------------------------------------------------------------- one helper turn
def run_turn(base, acc, folder, brief, access, run_id, check_path, step=None, stop=None, deadline=None, command=None, record_call=None):
    """Tool loop until the model answers without tool calls. Returns (final text, failure, usage dict)."""
    key = read_key(folder)
    if not key: return '', 'geen API-sleutel ingevuld (invalid api key)', {}
    may_write = access != 'advies'
    tools = READ_TOOLS + (WRITE_TOOLS if may_write else []) + ([COMMAND_TOOL] if may_write and command else [])
    system = ('You are an outside helper for Night Shift, a coding agent that is stuck. Use the tools to read the project, then '
              + ('make the fix yourself with write_file / replace_in_file. ' if may_write else 'write a concrete repair plan (files, exact changes). ')
              + ((('You have full access to this pc: absolute paths and any command are allowed, in ' + ('PowerShell' if os.name == 'nt' else 'sh') + ', starting in the project folder. ') if access == 'volledig' else
                  'Commands run with sh in a sandbox that starts in the project folder. ') + 'Run the relevant tests to check your fix. ' if may_write and command else 'You cannot run commands. ')
              + 'You cannot see images; judge visual defects from the written evidence. Night Shift builds and tests afterwards. Never weaken or delete tests. '
                'Finish with a short summary of what you changed or advise, and what is still open.')
    msgs = [{'role': 'system', 'content': system}, {'role': 'user', 'content': brief}]
    used = {'input_tokens': 0, 'output_tokens': 0, 'requests': 0}; final = ''
    for _ in range(MAX_TOOL_ROUNDS):
        if stop: stop()
        why = over_budget(folder, acc, run_id)
        if why: return final, why, used
        if deadline and time.monotonic() > deadline: return final, 'tijdslimiet van de hulpbeurt bereikt', used
        try: msg, tin, tout, reason = chat(acc['base_url'], key, acc['model'], msgs, tools)
        except ApiError as e: return final, f'{acc["label"]}: {e}', used
        record(folder, acc, run_id, tin, tout)
        used['input_tokens'] += tin; used['output_tokens'] += tout; used['requests'] += 1
        calls = msg.get('tool_calls') or []
        if msg.get('content'): final = str(msg['content']); step and step(f'{acc["label"]}: ' + ' '.join(final.split())[:200])
        if not calls: return final, '', used
        msgs.append({'role': 'assistant', 'content': msg.get('content') or '', 'tool_calls': calls})
        for c in calls:
            f = c.get('function') or {}; name = f.get('name')
            try: args = json.loads(f.get('arguments') or '{}')
            except ValueError: args = None
            if not isinstance(args, dict): args = {}; out = 'ERROR: the arguments were not valid JSON' + (' (the answer was cut off; send a smaller change)' if reason == 'length' else '')
            else: out = run_tool(base, name, args, may_write, check_path, command)
            if record_call: record_call(name, args, out)
            step and step(f'{name}: {str(args.get("path") or args.get("command") or args.get("pattern") or args.get("glob") or "")[:140]}' + (' → ' + out[:80] if out.startswith(('ERROR', 'NOT', 'REFUSED')) else ''))
            msgs.append({'role': 'tool', 'tool_call_id': c.get('id') or name, 'content': out[:30000]})
    return final, f'meer dan {MAX_TOOL_ROUNDS} gereedschapsrondes zonder eindantwoord', used
