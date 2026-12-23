"""Claude Code status line for Night Shift: shows the subscription limits and saves them for Mission Control.

Claude Code runs this after each response and passes a JSON description of the session on stdin. Its 'rate_limits'
part (5-hour and weekly windows: used_percentage, resets_at) is written to nightshift-limits.json in the Claude config
folder ($CLAUDE_CONFIG_DIR or ~/.claude). Nothing else is kept: no prompts, paths, tokens or login data.
Standard library only; never fails Claude Code (any error prints an empty line).
"""
import json, os, sys, time
from pathlib import Path

KEEP = ('five_hour', 'seven_day', 'seven_day_opus', 'seven_day_sonnet', 'seven_day_oauth_apps')


def windows(rl):
    out = {}
    for k in KEEP:
        w = rl.get(k) if isinstance(rl, dict) else None
        if isinstance(w, dict) and isinstance(w.get('used_percentage'), (int, float)):
            out[k] = {'used_percentage': float(w['used_percentage']), 'resets_at': w.get('resets_at') if isinstance(w.get('resets_at'), (int, float)) else None}
    return out


def save(win, folder=None):
    folder = Path(folder or os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')
    tmp = folder / 'nightshift-limits.json.tmp'
    tmp.write_text(json.dumps({'checked': int(time.time()), 'windows': win}), encoding='utf-8')
    os.replace(tmp, folder / 'nightshift-limits.json')


def line(data, win):
    model = ((data.get('model') or {}).get('display_name') or '') if isinstance(data, dict) else ''
    parts = [model] if model else []
    for k, name in (('five_hour', '5u'), ('seven_day', 'week')):
        if k in win:
            w = win[k]; reset = time.strftime('%H:%M' if k == 'five_hour' else '%a %H:%M', time.localtime(w['resets_at'])) if w['resets_at'] else ''
            parts.append(f"{name} {100 - w['used_percentage']:.0f}% over" + (f' (vol {reset})' if reset else ''))
    return ' · '.join(parts)


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace') or '{}')
        win = windows(data.get('rate_limits') or {})
        if win: save(win)
        print(line(data, win))
    except Exception:
        print('')


if __name__ == '__main__':
    main()
