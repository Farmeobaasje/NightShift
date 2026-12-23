"""Read account limits over local Codex stdio. No thread, prompt or login."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

_lock = threading.Lock()
_cache = None
_updated = None


def native_cli():
    path = shutil.which('codex')
    if not path:
        return None
    cli = Path(path)
    if os.name != 'nt' or cli.suffix.lower() == '.exe':
        return cli
    # Prefer the npm package's binary so timeout cleanup owns the actual process.
    root = cli.parent / 'node_modules' / '@openai' / 'codex'
    for folder in (root / 'node_modules' / '@openai', root.parent):
        for exe in folder.glob('codex-win32-*/vendor/*/bin/codex.exe'):
            if exe.is_file():
                return exe
    return None


def read_account(exe, env=None):
    with subprocess.Popen([str(exe), 'app-server', '--listen', 'stdio://'], env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as proc:
        def send(**message):
            proc.stdin.write((json.dumps(message) + '\n').encode())
            proc.stdin.flush()

        timer = threading.Timer(15, proc.kill)
        timer.start()
        try:
            send(id=1, method='initialize', params={'clientInfo': {'name':'nightshift', 'title':'Night Shift', 'version':'1.1.0'}})
            for raw in proc.stdout:
                msg = json.loads(raw)
                if msg.get('id') == 1 and 'result' in msg:
                    send(method='initialized')
                    send(id=2, method='account/rateLimits/read', params={})
                elif msg.get('id') == 2:
                    return msg.get('result') or {}
                elif msg.get('id') == 1:
                    break
            return {}
        finally:
            timer.cancel()
            proc.stdin.close()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()


def summary(data):
    limits = (data.get('rateLimitsByLimitId') or {}).get('codex') or data.get('rateLimits') or {}
    rows = []
    for key in ('primary', 'secondary'):
        window = limits.get(key) or {}
        used = window.get('usedPercent')
        if type(used) not in (int, float) or not math.isfinite(used) or used < 0:
            continue
        mins, reset = window.get('windowDurationMins'), window.get('resetsAt')
        rows.append(dict(kind=key, remaining=max(0, 100-used),
                         minutes=mins if type(mins) is int and mins > 0 else None,
                         reset=reset if type(reset) is int and 0 < reset < 253402300800 else None))
    credits = limits.get('credits') or {}
    balance = str(credits.get('balance') or '') if credits.get('hasCredits') is True else ''
    if not balance.replace('.', '', 1).isdigit() or len(balance) > 24:
        balance = None
    return dict(windows=rows, balance=balance, blocked=data.get('ordinaryUsageAllowed') is False,
                checked=int(time.time()))


def usage(refresh=False):
    global _cache, _updated
    with _lock:
        if _updated is not None and time.monotonic() - _updated < (5 if refresh else 270):
            return _cache
        try:
            exe = native_cli()
            result = summary(read_account(exe) if exe else {})
        except (OSError, ValueError, TypeError, AttributeError, OverflowError, subprocess.SubprocessError):
            result = summary({})
        _cache, _updated = result, time.monotonic()
        return result


_per_home = {}

def usage_for(env, refresh=False):
    """Limits of one Codex login (its CODEX_HOME in env), cached like usage(). Used for every account in the helper list."""
    key = str((env or {}).get('CODEX_HOME') or '')
    with _lock:
        hit = _per_home.get(key)
        if hit and time.monotonic() - hit[0] < (5 if refresh else 270): return hit[1]
    try:
        exe = native_cli()
        result = summary(read_account(exe, env) if exe else {})
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, subprocess.SubprocessError):
        result = summary({})
    with _lock: _per_home[key] = (time.monotonic(), result)
    return result

