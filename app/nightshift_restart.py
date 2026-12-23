"""One click 'Bijwerken en herstarten': wait until the old service has stopped, build Mission Control when its source is here,
start the service again and open a fresh Mission Control window. Everything it does goes to <home>/restart.log."""
from __future__ import annotations
import argparse, os, shutil, subprocess, sys, time
from pathlib import Path

import nightshift_paths

_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def source_dir():
    """The Mission Control source next to the served dist, only in a development setup (dist inside apps/desktop)."""
    dist = nightshift_paths.v2_dist(); app = dist.parent
    return app if (app / 'package.json').is_file() and (app / 'src').is_dir() else None


def spawn(home, port, pid, build):
    """Start this helper detached from the service, so it survives the service stopping."""
    exe = Path(sys.executable); exe = exe.with_name('pythonw.exe') if exe.with_name('pythonw.exe').is_file() else exe
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0) | _NO_WINDOW
    args = [str(exe), str(Path(__file__).resolve()), '--home', str(home), '--port', str(port), '--pid', str(pid)] + (['--build'] if build else [])
    subprocess.Popen(args, cwd=str(Path(__file__).parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)


def _alive(pid):
    try:
        out = subprocess.run(['tasklist', '/FI', f'PID eq {int(pid)}', '/NH'], capture_output=True, text=True, timeout=15, creationflags=_NO_WINDOW).stdout
        return str(int(pid)) in out
    except (OSError, subprocess.SubprocessError, ValueError): return False


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--home', required=True); ap.add_argument('--port', type=int, required=True)
    ap.add_argument('--pid', type=int, required=True); ap.add_argument('--build', action='store_true'); a = ap.parse_args()
    log = Path(a.home) / 'restart.log'
    def say(text):
        with open(log, 'a', encoding='utf-8') as f: f.write(time.strftime('%H:%M:%S ') + text + '\n')
    log.write_text(time.strftime('%Y-%m-%d %H:%M:%S ') + 'Herstart gevraagd.\n', encoding='utf-8')
    t0 = time.time()
    while _alive(a.pid) and time.time() - t0 < 60: time.sleep(0.5)
    if _alive(a.pid): say(f'De oude service (pid {a.pid}) stopte niet binnen 60 s; herstart afgebroken.'); return 1
    say('Oude service gestopt.')
    app = source_dir() if a.build else None
    if a.build and not app: say('Geen broncode van Mission Control gevonden; bouwen overgeslagen (geïnstalleerde versie).')
    if app:
        npm = shutil.which('npm.cmd')
        if not npm: say('npm ontbreekt; bouwen overgeslagen.')
        else:
            say(f'Mission Control bouwen in {app}…')
            run = subprocess.run([npm, 'run', 'build'], cwd=str(app), capture_output=True, timeout=600, creationflags=_NO_WINDOW)
            tail = (run.stdout + run.stderr).decode('utf-8', 'replace').strip().splitlines()[-6:]
            say(('Bouwen geslaagd.' if run.returncode == 0 else 'BOUWEN MISLUKT; de vorige versie van het venster blijft in gebruik.') + '\n  ' + '\n  '.join(tail))
    import nightshift_service as ns
    try: ns.open_app(a.home, a.port, wait=40); say('Service gestart en Mission Control geopend.')
    except Exception as e: say(f'Starten mislukt: {e}'); return 1
    return 0


if __name__ == '__main__': sys.exit(main())
