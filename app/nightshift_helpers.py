"""Help from outside ("hulp van buitenaf"): the ladder of coding agents that may help a stuck session.

The owner chooses which accounts may help and in which order (cfg['codex']['helpers']). Night Shift tries the first one;
after a turn without one more criterion, after its maximum number of turns, or when it hits its usage limit or is not
signed in, the next one takes over. The controller verifies every result itself (tests, browser QA, rollback).

Accounts: three fixed ones (Codex zakelijk = the default Codex login, Codex privé = ~/.codex-prive, Claude Code = the
default Claude login) plus any number the owner adds: a ChatGPT account (Codex with its own CODEX_HOME) or a Claude account
(Claude Code with its own CLAUDE_CONFIG_DIR), each in ~/.nightshift-accounts/<id>. Added accounts are kept in
cfg['codex']['accounts'] as [{'id', 'kind', 'label'}]; logins never live in the Night Shift data folder.
Gemini is listed so the owner sees it, but cannot be switched on yet. DeepSeek and others join as an OpenAI-compatible API.
Standard library only.
"""
import base64, json, os, re, shutil, subprocess, time, uuid
from pathlib import Path

HOME = Path.home()
PRIVATE_CODEX_HOME = HOME / '.codex-prive'
ACCOUNTS_ROOT = HOME / '.nightshift-accounts'

KINDS = {'codex': 'ChatGPT (Codex)', 'claude': 'Claude (Claude Code)', 'api': 'OpenAI-compatibele API'}
BUILTIN = [
    {'id': 'codex', 'kind': 'codex', 'label': 'Codex zakelijk', 'builtin': True},
    {'id': 'codex_prive', 'kind': 'codex', 'label': 'Codex privé', 'builtin': True},
    {'id': 'claude', 'kind': 'claude', 'label': 'Claude Code', 'builtin': True},
]
LATER = [
    {'id': 'gemini', 'kind': 'gemini', 'label': 'Gemini', 'cost': 'abonnement', 'later': 'Komt later: Gemini CLI is nog niet geïnstalleerd.'},
]
ID_RE = re.compile(r'^(codex|claude|api)_[a-z0-9]{6,12}$')
API_FIELDS = ('base_url', 'model', 'max_tokens_run', 'max_cost', 'price_in', 'price_out')
# kept for callers that only need the fixed set
HELPERS = {a['id']: dict(a, cost='abonnement') for a in BUILTIN} | {a['id']: a for a in LATER}
RUNNABLE = tuple(a['id'] for a in BUILTIN)

LIMIT_RE = re.compile(r'usage limit|limit reached|rate.?limit|quota|credit balance|insufficient|too many requests|\b429\b|out of credits|try again (?:at|in)', re.I)
LOGIN_RE = re.compile(r'log ?in|not signed|sign in|unauthori[sz]ed|\b401\b|authenticat|invalid api key', re.I)


# ---------------------------------------------------------------- accounts
def custom_accounts(codex_cfg):
    """The accounts the owner added, validated (unknown shapes are dropped)."""
    out = []
    for a in (codex_cfg or {}).get('accounts') or []:
        if isinstance(a, dict) and ID_RE.match(str(a.get('id') or '')) and a.get('kind') in KINDS and str(a['id']).startswith(a['kind'] + '_'):
            row = {'id': a['id'], 'kind': a['kind'], 'label': str(a.get('label') or KINDS[a['kind']])[:40], 'builtin': False}
            if a['kind'] == 'api': row.update({k: a.get(k) for k in API_FIELDS})
            out.append(row)
    return out


def accounts(codex_cfg=None):
    """All runnable accounts: the fixed three, then the added ones."""
    seen = set(); out = []
    for a in BUILTIN + custom_accounts(codex_cfg):
        if a['id'] not in seen: seen.add(a['id']); out.append(dict(a))
    return out


def resolve(helper, codex_cfg=None):
    """The account dict for an id, or None."""
    return next((a for a in accounts(codex_cfg) if a['id'] == helper), None)


def label(helper, codex_cfg=None):
    a = resolve(helper, codex_cfg) or next((x for x in LATER if x['id'] == helper), None)
    return a['label'] if a else 'Codex'


def kind(helper, codex_cfg=None):
    a = resolve(helper, codex_cfg)
    return a['kind'] if a else None


def account_dir(acc):
    """Where an account keeps its login: None means the tool's own default folder."""
    if not acc: return None
    if acc['id'] == 'codex': return None
    if acc['id'] == 'codex_prive': return PRIVATE_CODEX_HOME
    if acc['id'] == 'claude': return None
    return ACCOUNTS_ROOT / acc['id']


def _num(v, lo, hi, what, integer=False):
    if v in (None, ''): return None
    try: x = int(v) if integer else float(v)
    except (TypeError, ValueError): raise ValueError(f'{what}: vul een getal in.')
    if not lo <= x <= hi: raise ValueError(f'{what}: tussen {lo} en {hi}.')
    return x


def api_settings(extra, old=None):
    """Validated settings of an OpenAI-compatible account (never the key)."""
    import nightshift_openai as api
    e = extra or {}; o = dict(old or {})
    if 'base_url' in e or not o.get('base_url'): o['base_url'] = api.clean_url(e.get('base_url'))
    if 'model' in e or not o.get('model'):
        m = ' '.join(str(e.get('model') or '').split())[:120]
        if not m: raise ValueError('Vul de modelnaam in (bijv. gpt-4.1 of deepseek-chat), of haal de lijst op.')
        o['model'] = m
    if 'max_tokens_run' in e: o['max_tokens_run'] = _num(e['max_tokens_run'], 10_000, 50_000_000, 'Budget in tokens per run', True)
    if not o.get('max_tokens_run'): o['max_tokens_run'] = api.MAX_TOKENS_RUN
    for k, what in (('max_cost', 'Maximaal bedrag'), ('price_in', 'Prijs invoer per 1M tokens'), ('price_out', 'Prijs uitvoer per 1M tokens')):
        if k in e: o[k] = _num(e[k], 0, 100000, what)
    if o.get('max_cost') is not None and (o.get('price_in') is None or o.get('price_out') is None):
        raise ValueError('Een maximaal bedrag werkt alleen met beide prijzen per 1M tokens: vul die ook in.')
    return {k: o.get(k) for k in API_FIELDS}


def update_api(codex_cfg, helper, extra, key=None):
    """Change URL, model, budget and/or key of an API account. Returns the new accounts list."""
    import nightshift_openai as api
    acc = resolve(helper, codex_cfg)
    if not acc or acc['kind'] != 'api': raise ValueError('Onbekend API-account.')
    new = api_settings(extra, acc)
    if key: api.save_key(account_dir(acc), key)
    return [dict({k: a[k] for k in ('id', 'kind', 'label')}, **(new if a['id'] == helper else {k: a.get(k) for k in API_FIELDS} if a['kind'] == 'api' else {}))
            for a in custom_accounts(codex_cfg)]


def add_account(codex_cfg, kind_, name, extra=None, key=None):
    """A new account entry (not yet signed in). Returns (new accounts list, new entry)."""
    if kind_ not in KINDS: raise ValueError('Kies ChatGPT, Claude of een OpenAI-compatibele API.')
    name = ' '.join(str(name or '').split())[:40] or KINDS[kind_]
    have = custom_accounts(codex_cfg)
    if len(have) >= 12: raise ValueError('Maximaal 12 extra accounts.')
    if any(a['label'].lower() == name.lower() for a in accounts(codex_cfg)): raise ValueError(f'Er is al een account met de naam "{name}".')
    entry = {'id': f'{kind_}_{uuid.uuid4().hex[:8]}', 'kind': kind_, 'label': name}
    if kind_ == 'api':
        import nightshift_openai as api
        entry.update(api_settings(extra))
        if not key: raise ValueError('Vul de API-sleutel in.')
        api.save_key(ACCOUNTS_ROOT / entry['id'], key)
    keep = lambda a: dict({k: a[k] for k in ('id', 'kind', 'label')}, **({k: a.get(k) for k in API_FIELDS} if a['kind'] == 'api' else {}))
    return [keep(a) for a in have] + [entry], entry


def remove_account(codex_cfg, helper):
    """Remove an added account and its login folder (only inside ~/.nightshift-accounts). Returns the new accounts list."""
    acc = resolve(helper, codex_cfg)
    if not acc: raise ValueError('Onbekend account.')
    if acc.get('builtin'): raise ValueError('De vaste accounts kun je ontkoppelen en uitzetten, niet verwijderen.')
    folder = account_dir(acc)
    if folder and folder.resolve().is_relative_to(ACCOUNTS_ROOT.resolve()) and folder.is_dir(): shutil.rmtree(folder, ignore_errors=True)
    return [dict({k: a[k] for k in ('id', 'kind', 'label')}, **({k: a.get(k) for k in API_FIELDS} if a['kind'] == 'api' else {}))
            for a in custom_accounts(codex_cfg) if a['id'] != helper]


def ladder(codex_cfg):
    """Ordered ids of accounts that may help. No 'helpers' key (older runs and the V1.1 app): only Codex, as before."""
    raw = (codex_cfg or {}).get('helpers')
    if not isinstance(raw, list): return ['codex']
    ok = {a['id'] for a in accounts(codex_cfg)}
    return list(dict.fromkeys(h for h in raw if h in ok))


def clean(raw, codex_cfg=None):
    """Validated ladder from the settings screen: known accounts, no duplicates, order kept."""
    if not isinstance(raw, list): raise ValueError('helpers moet een lijst zijn')
    ok = {a['id'] for a in accounts(codex_cfg)}
    return list(dict.fromkeys(str(h) for h in raw if str(h) in ok))


def clean_env():
    """os.environ without the variables of a Claude Code session that may have started this process (CLAUDECODE,
    CLAUDE_CODE_*, ANTHROPIC_BASE_URL): a helper must use the owner's own login, never a parent session's."""
    return {k: v for k, v in os.environ.items() if not (k.upper().startswith('CLAUDE') or k.upper() in ('ANTHROPIC_BASE_URL', 'ANTHROPIC_AUTH_TOKEN'))}


def windows_sandbox_args(env, name=None):
    """Codex reads files in --sandbox read-only on Windows only when [windows] sandbox is set; otherwise every command asks for an approval
    nobody can give (18-12: Codex prive, without config.toml, wrote seven work orders blind). A login without that setting gets the
    value of the main login for this call; its own configuration stays as it is."""
    if (name or os.name) != 'nt': return []
    def value(folder):
        try: text = (Path(folder) / 'config.toml').read_text(encoding='utf-8')
        except OSError: return None
        m = re.search(r'(?ms)^\[windows\]\s*$(.*?)(?=^\[|\Z)', text); v = re.search(r'(?m)^\s*sandbox\s*=\s*"([a-z-]+)"', m.group(1)) if m else None
        return v.group(1) if v else None
    own = (env or {}).get('CODEX_HOME'); main = clean_env().get('CODEX_HOME') or HOME / '.codex'
    if not own or value(own) is not None: return []
    v = value(main)
    return ['-c', f'windows.sandbox={v}'] if v else []


def env_for(helper, codex_cfg=None):
    """Environment for one account: Codex gets its own CODEX_HOME, an added Claude account its own CLAUDE_CONFIG_DIR."""
    env = clean_env(); acc = resolve(helper, codex_cfg); folder = account_dir(acc)
    if acc and folder and acc['kind'] != 'api':
        folder.mkdir(parents=True, exist_ok=True)
        env['CODEX_HOME' if acc['kind'] == 'codex' else 'CLAUDE_CONFIG_DIR'] = str(folder)
    return env


def find_claude():
    return shutil.which('claude')


# ---------------------------------------------------------------- Claude Code turn
def claude_access_args(access):
    """What Claude Code may do, mirroring the Codex modes. Claude Code has no OS sandbox on Windows, so 'projectmap'
    allows file edits in the working folder plus only test and build commands."""
    if access == 'volledig': return ['--dangerously-skip-permissions']
    if access == 'projectmap':
        return ['--permission-mode', 'acceptEdits', '--allowedTools', 'Read', 'Edit', 'Write', 'Glob', 'Grep',
                'Bash(node:*)', 'Bash(npm test:*)', 'Bash(npm run:*)', 'Bash(npx:*)', 'Bash(python -m pytest:*)', 'Bash(git status:*)', 'Bash(git diff:*)']
    return ['--permission-mode', 'plan', '--allowedTools', 'Read', 'Glob', 'Grep']


def claude_argv(exe, access):
    return [exe, '-p', '--output-format', 'stream-json', '--verbose', *claude_access_args(access)]


def claude_event_text(ev):
    """One readable Dutch line for an event of `claude -p --output-format stream-json`, or None."""
    t = ev.get('type')
    if t == 'assistant':
        out = []
        for c in ((ev.get('message') or {}).get('content') or []):
            if not isinstance(c, dict): continue
            if c.get('type') == 'text' and str(c.get('text') or '').strip(): out.append('Claude: ' + ' '.join(str(c['text']).split())[:220])
            elif c.get('type') == 'tool_use':
                inp = c.get('input') if isinstance(c.get('input'), dict) else {}
                what = inp.get('command') or inp.get('file_path') or inp.get('pattern') or inp.get('path') or ''
                out.append(f'{c.get("name")}: {str(what)[:140]}')
        return ' | '.join(out) or None
    if t == 'result' and ev.get('is_error'): return 'mislukt: ' + str(ev.get('result') or ev.get('subtype'))[:200]
    return None


def failure_kind(text):
    """'limit', 'login' or None for the output of a failed helper turn."""
    if LIMIT_RE.search(str(text or '')): return 'limit'
    if LOGIN_RE.search(str(text or '')): return 'login'
    return None


# ---------------------------------------------------------------- who is signed in
PLAN = {'team': 'zakelijk (Team)', 'business': 'zakelijk', 'enterprise': 'zakelijk (Enterprise)', 'plus': 'Plus', 'pro': 'Pro', 'free': 'gratis',
        'max': 'Max', 'claude_max': 'Max', 'claude_pro': 'Pro'}


def codex_home(helper, codex_cfg=None):
    acc = resolve(helper, codex_cfg); folder = account_dir(acc)
    return folder or Path(clean_env().get('CODEX_HOME') or HOME / '.codex')


def codex_account(home):
    """{'email', 'plan'} from Codex' own login file (the id token's claims), or None. Reads only; the token never leaves this function."""
    try:
        d = json.loads((Path(home) / 'auth.json').read_text(encoding='utf-8'))
        tok = ((d.get('tokens') or {}).get('id_token') or '').split('.')
        claims = json.loads(base64.urlsafe_b64decode(tok[1] + '=' * (-len(tok[1]) % 4))) if len(tok) > 1 else {}
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(claims, dict) or not (d.get('tokens') or d.get('OPENAI_API_KEY')): return None
    auth = claims.get('https://api.openai.com/auth') or {}; plan = str(auth.get('chatgpt_plan_type') or '')
    orgs = [str(o.get('title') or '') for o in auth.get('organizations') or [] if isinstance(o, dict) and o.get('title')]
    # one e-mail can hold several subscriptions (a Team workspace and a personal Plus): same only when user AND workspace match
    uid = str(auth.get('chatgpt_user_id') or auth.get('user_id') or claims.get('sub') or '') + '|' + str(auth.get('chatgpt_account_id') or '')
    return {'email': str(claims.get('email') or '') or ('API-sleutel' if d.get('OPENAI_API_KEY') else ''), 'plan': PLAN.get(plan, plan),
            'workspace': ', '.join(orgs)[:80] if plan in ('team', 'business', 'enterprise') else '', 'until': str(auth.get('chatgpt_subscription_active_until') or '')[:32],
            'same_key': uid if uid.strip('|') else ''}


_claude_cache = {}

def claude_account(refresh=False, config_dir=None):
    """{'email', 'plan', 'org', 'expired'} from `claude auth status` for one Claude config folder (cached a minute), or None."""
    key = str(config_dir or '')
    hit = _claude_cache.get(key)
    if not refresh and hit and time.monotonic() - hit[0] < 60: return hit[1]
    exe = find_claude(); val = None
    if exe:
        env = clean_env()
        if config_dir: env['CLAUDE_CONFIG_DIR'] = str(config_dir)
        run = lambda fmt: subprocess.run([exe, 'auth', 'status', fmt], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL, env=env,
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            d = json.loads(run('--json').stdout or '{}')
            if isinstance(d, dict) and not d.get('loggedIn') and not d.get('email'):  # an expired login: only the text output names the account
                txt = run('--text').stdout or ''
                m = re.search(r'^Email:\s*(\S+)', txt, re.M); o = re.search(r'^Organization:\s*(.+)$', txt, re.M)
                if m: d = dict(d, email=m.group(1), orgName=o.group(1).strip() if o else '')
            if isinstance(d, dict) and (d.get('loggedIn') or d.get('email')):
                plan = str(d.get('subscriptionType') or d.get('planTier') or '')
                val = {'email': str(d.get('email') or ''), 'plan': PLAN.get(plan, plan), 'workspace': str(d.get('orgName') or ''), 'expired': not d.get('loggedIn'),
                       'tier': _claude_tier(config_dir), 'same_key': str(d.get('email') or '').lower()}
        except (OSError, ValueError, subprocess.SubprocessError):
            val = None
    _claude_cache[key] = (time.monotonic(), val)
    return val


def _claude_tier(config_dir):
    """The rate-limit tier Claude Code stored with the login (e.g. default_claude_max_20x), or ''."""
    try:
        d = json.loads((Path(config_dir or HOME / '.claude') / '.credentials.json').read_text(encoding='utf-8'))
        o = d.get('claudeAiOauth') or {}
        tier = str(o.get('rateLimitTier') or '').replace('default_claude_', '').replace('_', ' ').strip()[:40]
        return '' if tier in ('ai', 'default') else tier
    except (OSError, ValueError, AttributeError):
        return ''


CLAUDE_WINDOWS = (('five_hour', 'primary', 300), ('seven_day', 'secondary', 10080), ('seven_day_opus', 'opus', 10080), ('seven_day_sonnet', 'sonnet', 10080))

def claude_limits(config_dir=None):
    """Limits Claude Code itself reported, saved by the Night Shift status line (nightshift_claude_statusline.py), in the
    same shape as the Codex limits plus 'source'. None when Claude Code has not written them yet."""
    try:
        d = json.loads((Path(config_dir or HOME / '.claude') / 'nightshift-limits.json').read_text(encoding='utf-8'))
        win = d.get('windows') or {}
        out = [{'kind': kind_, 'minutes': mins, 'remaining': max(0.0, 100 - float(win[k]['used_percentage'])), 'reset': win[k].get('resets_at'),
                **({'label': 'Week Opus'} if kind_ == 'opus' else {'label': 'Week Sonnet'} if kind_ == 'sonnet' else {})}
               for k, kind_, mins in CLAUDE_WINDOWS if isinstance(win.get(k), dict)]
        return {'windows': out, 'balance': None, 'blocked': any(w['remaining'] <= 0 for w in out[:2]), 'checked': int(d.get('checked') or 0), 'source': 'statusregel'} if out else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def statusline_command(script_dir=None):
    import sys
    py = Path(sys.executable); py = py.with_name('python.exe') if py.name.lower() == 'pythonw.exe' else py
    script = Path(script_dir or Path(__file__).resolve().parent) / 'nightshift_claude_statusline.py'
    return f'"{py.as_posix()}" -I -X utf8 "{script.as_posix()}"'


def install_statusline(config_dir=None, script_dir=None):
    """Put the Night Shift status line in one Claude config folder's settings.json. Keeps every other setting;
    never replaces a status line the owner made themselves. Returns 'installed', 'already' or 'other'."""
    folder = Path(config_dir or HOME / '.claude'); f = folder / 'settings.json'
    try: s = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
    except ValueError: return 'other'
    if not isinstance(s, dict): return 'other'
    cur = s.get('statusLine') or {}
    if cur and 'nightshift_claude_statusline' not in str(cur.get('command') or ''): return 'other'
    cmd = statusline_command(script_dir)
    if cur.get('command') == cmd: return 'already'
    s['statusLine'] = {'type': 'command', 'command': cmd, 'padding': 0}
    folder.mkdir(parents=True, exist_ok=True); tmp = f.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False) + '\n', encoding='utf-8'); os.replace(tmp, f)
    return 'installed'


def statusline_installed(config_dir=None):
    try:
        s = json.loads((Path(config_dir or HOME / '.claude') / 'settings.json').read_text(encoding='utf-8'))
        return 'nightshift_claude_statusline' in str((s.get('statusLine') or {}).get('command') or '')
    except (OSError, ValueError, AttributeError):
        return False


def codex_limits(helper, codex_cfg=None, refresh=False):
    """5-hour and weekly windows, credits and whether the account is blocked, read from Codex itself for this account's login."""
    try:
        import nightshift_codex_usage as cu
        return cu.usage_for(env_for(helper, codex_cfg), refresh)
    except Exception:
        return None


def status(codex_cfg=None, codex_exe=None, usage=None, refresh=False, limits=True):
    """One row per account for the settings screen: enabled, order, state, account and a plain-language note.
    state: 'verbonden' | 'inloggen' | 'verlopen' | 'niet_geinstalleerd' | 'later'. Never starts a helper and never logs in."""
    accts = accounts(codex_cfg); enabled = ladder(codex_cfg)
    order = enabled + [a['id'] for a in accts if a['id'] not in enabled]
    claude = find_claude(); rows = []
    for h in order:
        a = resolve(h, codex_cfg)
        row = {'id': h, 'label': a['label'], 'kind': a['kind'], 'cost': 'abonnement', 'enabled': h in enabled, 'runnable': True, 'removable': not a.get('builtin')}
        if a['kind'] == 'api':
            import nightshift_openai as api
            folder = account_dir(a); hint = api.key_hint(folder); u = api.usage(folder)
            row.update(cost='betaald per verzoek', api={k: a.get(k) for k in API_FIELDS}, key_hint=hint,
                       spent={'tokens': u.get('tokens_in', 0) + u.get('tokens_out', 0), 'cost': u.get('cost'), 'requests': u.get('requests', 0)})
            if hint: row.update(state='verbonden', account={'email': f'{a.get("model")} · {a.get("base_url")}', 'plan': f'sleutel {hint}'},
                                note='Betaald per verzoek. Zelfde rechten als Codex en Claude, volgens Wat mag de hulp.')
            else: row.update(state='inloggen', note='Vul de API-sleutel opnieuw in.')
            rows.append(row); continue
        if a['kind'] == 'codex':
            home = codex_home(h, codex_cfg); acc = codex_account(home)
            if not codex_exe: row.update(state='niet_geinstalleerd', note='Codex is niet gevonden op deze pc.')
            elif acc: row.update(state='verbonden', account=acc, note=f'Aanmelding in {home}.')
            else: row.update(state='inloggen', note='Log in met het ChatGPT-account dat hier hoort.')
            if acc and codex_exe and limits: row['limits'] = codex_limits(h, codex_cfg, refresh)
        else:
            if not claude: row.update(state='niet_geinstalleerd', note='Claude Code is niet gevonden op deze pc.')
            elif (acc := claude_account(refresh, account_dir(a))) and not acc.get('expired'): row.update(state='verbonden', account=acc, note='Gebruikt het tegoed van dit Claude-abonnement.' + (' Ook je eigen Claude Code-sessies gebruiken dit account.' if h == 'claude' else ''))
            elif acc: row.update(state='verlopen', account=acc, note='De login is verlopen. Log opnieuw in.')
            else: row.update(state='inloggen', note='Log in met het Claude-account dat hier hoort.')
            if acc:
                row['limits'] = claude_limits(account_dir(a)); row['statusline'] = statusline_installed(account_dir(a))
        rows.append(row)
    seen = {}
    for row in rows:  # two entries signed in to the same account share one usage limit: say so
        key = (row['kind'], str((row.get('account') or {}).get('same_key') or '').lower())
        if key[1] and key in seen: row['same_as'] = seen[key]
        elif key[1]: seen[key] = row['label']
    for a in LATER:
        rows.append({'id': a['id'], 'label': a['label'], 'kind': a['kind'], 'cost': a['cost'], 'enabled': False, 'runnable': False, 'removable': False, 'state': 'later', 'note': a['later']})
    return rows


# ---------------------------------------------------------------- sign in / out (the owner does it)
def login_argv(helper, codex_exe=None, codex_cfg=None):
    k = kind(helper, codex_cfg)
    if k == 'codex' and codex_exe: return [codex_exe, 'login', '--device-auth']  # a link plus a code: the owner picks the account (works in a private window)
    if k == 'claude' and find_claude(): return [find_claude(), 'auth', 'login']
    return None


def open_login(helper, codex_exe=None, codex_cfg=None):
    """Open a console window where the owner signs in themselves. Night Shift never types credentials.
    The account's own folder goes through the process environment (CODEX_HOME / CLAUDE_CONFIG_DIR), never through a shell line."""
    argv = login_argv(helper, codex_exe, codex_cfg)
    if not argv: raise ValueError('Voor deze hulp is (nog) geen aanmelding mogelijk.')
    if os.name != 'nt': raise ValueError('Dit werkt alleen op Windows; voer uit in een terminal: ' + ' '.join(argv))
    subprocess.Popen(['cmd', '/k', *argv], env=env_for(helper, codex_cfg), creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
    _claude_cache.clear()
    return argv


def logout(helper, codex_exe=None, codex_cfg=None):
    """Disconnect one account: `codex logout` in its CODEX_HOME, or `claude auth logout` in its config folder. Returns a Dutch message."""
    acc = resolve(helper, codex_cfg)
    if not acc: raise ValueError('Onbekend account.')
    if acc['kind'] == 'api':
        import nightshift_openai as api
        api.key_file(account_dir(acc)).unlink(missing_ok=True)
        return f'De sleutel van {acc["label"]} is van deze pc gewist.'
    env = env_for(helper, codex_cfg); flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    if acc['kind'] == 'codex':
        if not codex_exe: raise ValueError('Codex is niet gevonden op deze pc.')
        argv = [codex_exe, 'logout']
        if Path(codex_exe).suffix.lower() in ('.cmd', '.bat'): argv = [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/c', *argv]
        r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=flags)
        if codex_account(codex_home(helper, codex_cfg)): raise ValueError('Uitloggen is niet gelukt: ' + ' '.join((r.stderr or r.stdout or '').split())[:200])
    else:
        exe = find_claude()
        if not exe: raise ValueError('Claude Code is niet gevonden op deze pc.')
        subprocess.run([exe, 'auth', 'logout'], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=env, creationflags=flags)
        left = claude_account(True, account_dir(acc))
        if left and not left.get('expired'): raise ValueError('Uitloggen bij Claude Code is niet gelukt.')
    return f'{acc["label"]} is ontkoppeld.'
