"""Shared by every Night Shift Codex request. Never change Codex's own config."""
import json
import os
import re
from pathlib import Path
import nightshift_paths

DEFAULT = {'primary': 'gpt-6.2-astra', 'fallback': 'gpt-6.2-sol'}
FILE = 'codex-models.json'


def validate(value):
    if not isinstance(value, dict):
        raise ValueError('Ongeldige Codex-modelkeuze.')
    result = {}
    for key in DEFAULT:
        model = value.get(key)
        if not isinstance(model, str) or not (key == 'fallback' and not model.strip() or re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}', model.strip())):
            raise ValueError('Vul een geldige Codex-modelnaam in. Alleen het tweede model mag leeg blijven.')
        result[key] = model.strip()
    if result['primary'].lower() == result['fallback'].lower():
        raise ValueError('Kies twee verschillende modellen of laat het tweede veld leeg.')
    if 'economy' in value:
        if type(value['economy']) is not bool: raise ValueError('Ongeldige instelling voor zuinig gebruik.')
        result['economy'] = value['economy']
    if value.get('reserve') is not None:
        if type(value['reserve']) is not int or not 0 <= value['reserve'] <= 90: raise ValueError('Codex-limiet: vul een heel percentage van 0 tot 90 in.')
        result['reserve'] = value['reserve']
    return result


SWITCH_AT = 6          # 16-12 owner: "laat hem bij 6% automatisch naar de andere gaan, zo hebben we daar nooit een foute call"
_spent = {}            # account id -> monotonic time it reported its limit (usage is cached for minutes)
_listeners = []        # worker.log of the running run, told when Night Shift changes account
_last = [None]


def listen(fn):
    if fn not in _listeners: _listeners.append(fn)


def run_codex_cfg(run_dir):
    try: return (json.loads((Path(run_dir) / 'config.json').read_text(encoding='utf-8')) or {}).get('codex') or {}
    except (OSError, ValueError, AttributeError): return {}


def account_order(codex_cfg=None, prefer=None):
    """Codex logins in the owner's order (helper list first, then every other Codex account), only those signed in."""
    import nightshift_helpers as hp
    ids = ([prefer] if prefer else []) + hp.ladder(codex_cfg) + [a['id'] for a in hp.accounts(codex_cfg)]
    out = []
    for h in dict.fromkeys(ids):
        if h and hp.kind(h, codex_cfg) == 'codex' and hp.codex_account(hp.codex_home(h, codex_cfg)): out.append(h)
    return out


def mark_spent(helper):
    import time
    _spent[helper] = time.monotonic()


def pick_account(home=None, codex_cfg=None, prefer=None, quiet=False):
    """The Codex login to use now: the first one in order whose 5-hour and week windows both still have more than
    max(SWITCH_AT, owner's reserve) percent, is not blocked and did not just report its limit. Returns (id, env, notes);
    id None when no login qualifies. An unknown balance does not block."""
    import time, nightshift_helpers as hp, nightshift_codex_usage as cu
    floor = max(SWITCH_AT, settings(home).get('reserve') or 0); notes = []
    for h in account_order(codex_cfg, prefer) or ['codex']:
        env = hp.env_for(h, codex_cfg)
        if time.monotonic() - _spent.get(h, -1e9) < 600:
            notes.append(f'{hp.label(h, codex_cfg)}: limiet bereikt'); continue
        try: u = cu.usage_for(env) or {}
        except Exception: u = {}
        left = [w['remaining'] for w in u.get('windows') or []]
        if u.get('blocked') or (left and min(left) <= floor):
            notes.append(f'{hp.label(h, codex_cfg)}: nog {min(left) if left else 0:g}% over (grens {floor}%)'); continue
        # Log only a real switch: the first login in this order is at its limit and another one takes over. Said once per
        # situation (17-12 night log: probes and helper turns made "Codex wisselt" flip four times in one second).
        said = (notes[0].split(':')[0], h) if notes else None
        if not quiet and said and said != _last[0]:
            for fn in list(_listeners):
                try: fn(f'Codex wisselt naar {hp.label(h, codex_cfg)} ({"; ".join(notes)}).')
                except Exception: pass
        if not quiet: _last[0] = said
        return h, env, notes
    return None, None, notes


def budget(home=None, codex_cfg=None):
    """Why Night Shift may not use Codex now, or ''. Every Codex login keeps max(SWITCH_AT, reserve) percent; Night Shift
    moves to the next login first, and only stops when none is left."""
    h, _env, notes = pick_account(home, codex_cfg)
    if h: return ''
    return 'Codex usage limit — je eigen grens: alle Codex-accounts zitten aan hun grens (' + '; '.join(notes) + ').'


def settings(home=None):
    try:
        return validate(json.loads(((Path(home) if home else nightshift_paths.home()) / FILE).read_text(encoding='utf-8')))
    except FileNotFoundError:
        return DEFAULT.copy()


def choices():
    try:
        data = json.loads((Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'models_cache.json').read_text(encoding='utf-8'))
        return [r['slug'] for r in data['models'] if r.get('visibility') == 'list' and isinstance(r.get('slug'), str)]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []


def models(home=None, *, expert=False):
    cfg = settings(home)
    order = tuple(m for m in (cfg['primary'], cfg['fallback']) if m)
    return order[::-1] if expert and cfg.get('economy') else order


def economy(home):
    return bool(settings(home).get('economy'))


def complex_start(session, state, images):
    if state.get('cycles', 0): return False
    if images or session.get('kind') == 'diagnostic': return True
    task = ' '.join([str(session.get('name') or ''), str(session.get('goal') or ''), *map(str,session.get('criteria') or [])])
    return bool(re.search(r'\b(?:three\.?js|webgl2?|3d|glsl|shaders?|gltf|glb|architectuur|architecture|authenticatie|authentication|security|beveiliging|migratie|migration)\b', task, re.I))



def exhausted(error):
    return bool(re.search(r'out of credits|add credits to continue|insufficient[_ ](?:credits|quota)|credit balance is too low|usage limit|rate limit|\b429\b|quota', str(error or ''), re.I))


def rejected(error):
    """Retry explicit model refusal only."""
    if exhausted(error) or re.search(r'quota|usage limit|rate limit|\b(?:429|401)\b|not logged in|not signed in', error, re.I):
        return False
    return bool(re.search(r"model (?:is )?not supported|unsupported_model|model_not_found|model [^\n]{1,100} (?:is not supported|does not exist|is not available)|do not have access to (?:this |the )?model", error, re.I))


def output_stamp(path):
    """A resumed cycle can reuse a previous answer path. Never count that answer as new."""
    try:
        info = path.stat()
        return info.st_mtime_ns, info.st_size, info.st_ino
    except FileNotFoundError:
        return None
