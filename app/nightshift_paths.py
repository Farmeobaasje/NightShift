"""Where Night Shift keeps things, for any computer.

Order (first that applies wins):
  1. environment: NIGHTSHIFT_HOME (data: runs, queue, plugins, tokens), NIGHTSHIFT_ROOT (workspace root: Agents, MCP, Workspaces),
     NIGHTSHIFT_V2_DIST (built Mission Control frontend)
  2. paths.json next to this file (written by the installer): {"home": "...", "root": "..."}
  3. %USERPROFILE%\\NightShift (home) and its parent folder (root)
Nothing is created here; callers create folders when they write."""
from __future__ import annotations
import json, os
from pathlib import Path

APP = Path(__file__).resolve().parent

def _cfg():
    try:
        d = json.loads((APP / 'paths.json').read_text(encoding='utf-8-sig'))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}

def home() -> Path:
    if os.environ.get('NIGHTSHIFT_HOME'): return Path(os.environ['NIGHTSHIFT_HOME'])
    c = _cfg()
    if c.get('home'): return Path(c['home'])
    return Path(os.environ.get('USERPROFILE') or Path.home()) / 'NightShift'

def root() -> Path:
    if os.environ.get('NIGHTSHIFT_ROOT'): return Path(os.environ['NIGHTSHIFT_ROOT'])
    c = _cfg()
    if c.get('root'): return Path(c['root'])
    return home().parent

def v2_dist() -> Path:
    if os.environ.get('NIGHTSHIFT_V2_DIST'): return Path(os.environ['NIGHTSHIFT_V2_DIST'])
    bundled = APP / 'v2' / 'dist'
    if (bundled / 'index.html').is_file(): return bundled
    return APP.parent / 'mission-control' / 'dist'   # development checkout: npm run build in mission-control
