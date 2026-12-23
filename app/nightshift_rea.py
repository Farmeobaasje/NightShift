"""REA (Reverse Engineer Anything) as NightShift's own analysis engine: install, check, update and roll back with one click.

REA is used through its command line with JSON output, not as an MCP server. Rules:
- one exact npm version per folder (library/rea-agents/<version>), install scripts and optional parts (Frida) off;
- `rea setup` is never run: it would change the settings of Claude Code and Codex and offer to install Hopper;
- a version only becomes active after NightShift's own check passed; the previous one stays for rollback;
- a new major version (7 -> 8) is only activated after the owner confirmed it, because the JSON may change.
"""
from __future__ import annotations
import hashlib, json, os, re, shutil, subprocess, threading, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

import nightshift_library as library

PACKAGE = 'rea-agents'
REGISTRY = 'https://registry.npmjs.org/'
VERSION = re.compile(r'(\d+)\.(\d+)\.(\d+)')
_lock = threading.Lock()
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


# ---------------------------------------------------------------- versions
def parse(version):
    m = VERSION.fullmatch(str(version or '').strip().lstrip('v'))
    if not m: raise ValueError('Gebruik een exacte versie zoals 7.1.0.')
    return tuple(int(x) for x in m.groups())

def major(version): return parse(version)[0]

def satisfies(version, rule):
    """npm engines rule with ||, ^, ~, >=, > and exact versions; enough for REA's 'node' field."""
    have = parse(version)
    for part in str(rule or '').split('||'):
        terms = part.split()
        if terms and all(_term(have, t) for t in terms): return True
    return not str(rule or '').strip()

def _term(have, term):
    m = re.fullmatch(r'(\^|~|>=|>|<=|<|=)?v?(\d+)(?:\.(\d+|x|\*))?(?:\.(\d+|x|\*))?', term)
    if not m: return False
    op = m.group(1) or '='; nums = [int(x) if x and x.isdigit() else 0 for x in m.groups()[1:]]; want = tuple(nums)
    if op == '^': return have >= want and have[0] == want[0]
    if op == '~': return have >= want and have[:2] == want[:2]
    return {'>=': have >= want, '>': have > want, '<=': have <= want, '<': have < want, '=': have == want}[op]


# ---------------------------------------------------------------- files
def root(home): return Path(home) / 'library' / PACKAGE

def _state_path(home): return root(home) / 'state.json'

def _load(home):
    try: data = json.loads(_state_path(home).read_text(encoding='utf-8'))
    except (OSError, ValueError): data = {}
    data.setdefault('active', None); data.setdefault('previous', None); data.setdefault('versions', {})
    return data

def _save(home, data):
    root(home).mkdir(parents=True, exist_ok=True)
    library.write_atomic(_state_path(home), json.dumps(data, indent=2, ensure_ascii=False).encode('utf-8'))

def _folder(home, version):
    parse(version); path = (root(home) / version).resolve()
    if not path.is_relative_to(root(home).resolve()): raise ValueError('Ongeldige versiemap.')
    return path

def _main(folder):
    """The CLI entry from the installed package.json, never outside the package."""
    pkg = (Path(folder) / 'node_modules' / PACKAGE).resolve()
    meta = json.loads((pkg / 'package.json').read_text(encoding='utf-8'))
    bins = meta.get('bin') or {}
    target = bins if isinstance(bins, str) else bins.get('rea') or bins.get(PACKAGE)
    main = (pkg / target).resolve() if target else None
    if not main or not main.is_relative_to(pkg) or not main.is_file(): raise ValueError('Het REA-pakket bevat geen startbaar programma.')
    return meta, main


# ---------------------------------------------------------------- node and npm
def node_info():
    node = shutil.which('node.exe') or shutil.which('node')
    if not node: return {'path': None, 'version': None}
    try: out = subprocess.run([node, '--version'], capture_output=True, text=True, timeout=20, creationflags=_NO_WINDOW).stdout.strip()
    except (OSError, subprocess.SubprocessError): out = ''
    return {'path': node, 'version': out.lstrip('v') or None}

def latest(timeout=10):
    """Newest published version and the Node.js versions it needs, straight from the npm registry."""
    try:
        with urllib.request.urlopen(REGISTRY + PACKAGE + '/latest', timeout=timeout) as r: meta = json.loads(r.read(2 * 1024 * 1024))
    except urllib.error.HTTPError as e: raise ValueError(f'npm antwoordt met HTTP {e.code}; probeer het later opnieuw.') from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e: raise ValueError(f'npm is niet bereikbaar: {getattr(e, "reason", e)}') from None
    if meta.get('name') != PACKAGE: raise ValueError('npm gaf een ander pakket terug.')
    parse(meta.get('version'))
    return {'version': meta['version'], 'node': (meta.get('engines') or {}).get('node') or '', 'published': None}


# ---------------------------------------------------------------- running REA
def _run(main, args, cwd, timeout=180, env=None):
    node = node_info()['path']
    if not node: raise ValueError('Node.js ontbreekt.')
    return subprocess.run([node, str(main), *args], cwd=str(cwd), capture_output=True, timeout=timeout, creationflags=_NO_WINDOW,
                          env=dict(os.environ, NO_COLOR='1', **(env or {})))

def provider_env(home):
    """GHIDRA_INSTALL_DIR and JAVA_HOME of the Ghidra that NightShift installed, only for REA's own processes."""
    g = _load(home).get('ghidra') or {}
    if g.get('dir') and g.get('java_home') and Path(g['dir']).is_dir() and Path(g['java_home']).is_dir():
        return {'GHIDRA_INSTALL_DIR': g['dir'], 'JAVA_HOME': g['java_home']}
    return {}

def _json_out(run):
    text = run.stdout.decode('utf-8', 'replace').strip()
    try: return json.loads(text)
    except ValueError: raise ValueError('REA gaf geen leesbare JSON terug: ' + (text or run.stderr.decode('utf-8', 'replace'))[-300:]) from None

def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''): h.update(block)
    return h.hexdigest()

def _check_folder(folder, version, progress=lambda *_: None, env=None):
    """NightShift's own check of one installed version. REA only reads; no app is started."""
    t0 = time.monotonic(); steps = []; ghidra = False
    def step(name, ok, detail):
        steps.append({'name': name, 'ok': bool(ok), 'detail': str(detail)[:300]}); progress(('✓ ' if ok else '✗ ') + f'{name}: {detail}', True)
        return bool(ok)
    try:
        meta, main = _main(folder)
        good = step('Pakket', meta.get('name') == PACKAGE and meta.get('version') == version, f'{meta.get("name")} {meta.get("version")}')
        node = node_info()
        good &= step('Node.js', node['version'] and satisfies(node['version'], (meta.get('engines') or {}).get('node')),
                     f'{node["version"] or "ontbreekt"} (nodig: {(meta.get("engines") or {}).get("node") or "geen eis"})')
        work = Path(folder) / 'work'; work.mkdir(exist_ok=True)
        if good:
            run = _run(main, ['--version'], work, 60, env); said = run.stdout.decode('utf-8', 'replace').strip()
            good &= step('Start', run.returncode == 0 and said == version, said or run.stderr.decode('utf-8', 'replace')[-200:])
        if good:
            doc = _json_out(_run(main, ['doctor', '--json'], work, 120, env))
            found = {p.get('id'): bool(p.get('available')) for p in doc.get('providerInspections') or [] if isinstance(p, dict)}
            ghidra = found.get('ghidra', False)
            good &= step('Gereedheid', isinstance(doc.get('providerInspections'), list),
                         'Ghidra gevonden' if ghidra else 'werkt zonder Ghidra; diepe analyse van programmacode is dan niet beschikbaar')
        if good:
            sample = Path(node['path']); want = _sha256(sample)
            ev = _json_out(_run(main, ['inspect-artifact', str(sample), '--json', '--no-retain'], work, 180, env))
            ident = ((ev.get('subject') or {}).get('identity') or {})
            good &= step('Proefanalyse', ev.get('evidence_format') == 2 and ev.get('operation') == 'inspect_artifact' and ident.get('format') == 'pe' and ident.get('sha256') == want,
                         f'node.exe herkend als {ident.get("format")}, SHA-256 {"klopt" if ident.get("sha256") == want else "klopt NIET"}, bewijsformaat {ev.get("evidence_format")}')
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        step('Controle', False, e); good = False
    return {'ok': bool(good), 'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'seconds': round(time.monotonic() - t0, 1), 'steps': steps, 'ghidra': ghidra,
            'message': f'REA {version} werkt.' if good else f'REA {version} haalde de controle niet: ' + next((s['name'] + ' — ' + s['detail'] for s in steps if not s['ok']), 'onbekend')}


# ---------------------------------------------------------------- owner actions
def state(home, newest=None):
    data = _load(home); node = node_info(); rows = []
    for version, row in sorted(data['versions'].items(), key=lambda kv: parse(kv[0]), reverse=True):
        rows.append(dict(row, version=version, active=version == data['active'], previous=version == data['previous'], present=(root(home) / version).is_dir()))
    out = {'package': PACKAGE, 'active': data['active'], 'previous': data['previous'], 'versions': rows, 'node': node, 'folder': str(root(home)),
           'ghidra': data.get('ghidra'), 'ghidra_ready': bool(provider_env(home))}
    if newest:
        out['latest'] = newest
        out['node_ok'] = bool(node['version'] and satisfies(node['version'], newest.get('node')))
        out['update'] = bool(newest['version'] != data['active'] and (not data['active'] or parse(newest['version']) > parse(data['active'])))
        out['major_jump'] = bool(data['active'] and major(newest['version']) != major(data['active']))
    return out

def preflight(home, version, confirm_major=False):
    """Refuse before a job starts: a major jump needs the owner's yes."""
    data = _load(home); parse(version)
    if data['active'] and major(version) != major(data['active']) and not confirm_major:
        raise ValueError(f'REA {version} is een nieuwe hoofdversie (nu {data["active"]}). De uitvoer kan veranderd zijn; bevestig dit eerst.')

def install(home, version, progress, confirm_major=False):
    """Download one exact version next to the others, check it, and only then make it active."""
    version = '.'.join(map(str, parse(version))); preflight(home, version, confirm_major)
    with _lock:
        final = _folder(home, version); temp = final.with_name('.' + version + '.tmp')
        if temp.exists(): shutil.rmtree(temp)
        if not (final / 'node_modules' / PACKAGE / 'package.json').is_file():
            if final.exists(): shutil.rmtree(final)
            node, npm_cli = library.npm_tools(); temp.mkdir(parents=True)
            progress(f'REA {version} downloaden van npm (ongeveer 220 MB, zonder installatiescripts)…', True)
            library.setup_command([node, npm_cli, 'install', '--no-audit', '--no-fund', '--ignore-scripts', '--omit=optional',
                                   '--registry', REGISTRY, '--prefix', str(temp), f'{PACKAGE}@{version}'], temp)
            temp.rename(final); progress('Download klaar.', True)
        else: progress(f'REA {version} staat al in de bibliotheek; opnieuw controleren.', True)
        progress('Controleren: starten, gereedheid en een proefanalyse…', True)
        result = _check_folder(final, version, progress, env=provider_env(home))
        data = _load(home); row = data['versions'].get(version, {})
        data['versions'][version] = dict(row, installed_at=row.get('installed_at') or time.strftime('%Y-%m-%dT%H:%M:%S'), check=result)
        if result['ok'] and data['active'] != version:
            data['previous'], data['active'] = data['active'], version
        _save(home, data)
    return {'status': 'installed', 'version': version, 'active': result['ok'], 'check': {'state': 'ok' if result['ok'] else 'failed', 'message': result['message']},
            'message': (f'REA {version} is geïnstalleerd, gecontroleerd en actief.' + (f' {data["previous"]} blijft bewaard om terug te zetten.' if data['previous'] else ''))
                       if result['ok'] else result['message'] + ' De vorige versie blijft actief.'}

def check(home, progress, version=None):
    data = _load(home); version = version or data['active']
    if not version: raise ValueError('REA is nog niet geïnstalleerd.')
    with _lock:
        folder = _folder(home, version)
        if not folder.is_dir(): raise ValueError(f'De map van REA {version} bestaat niet meer. Installeer opnieuw.')
        result = _check_folder(folder, version, progress, env=provider_env(home))
        data = _load(home); data['versions'].setdefault(version, {})['check'] = result; _save(home, data)
    return {'version': version, 'check': {'state': 'ok' if result['ok'] else 'failed', 'message': result['message']}, 'message': result['message']}

def rollback(home):
    with _lock:
        data = _load(home); back = data['previous']
        if not back: raise ValueError('Er is geen vorige versie om naar terug te gaan.')
        if not ((data['versions'].get(back) or {}).get('check') or {}).get('ok') or not (root(home) / back).is_dir():
            raise ValueError(f'REA {back} is niet (meer) goedgekeurd of niet aanwezig; installeer hem opnieuw.')
        data['active'], data['previous'] = back, data['active']; _save(home, data)
    return state(home)

def remove(home, version):
    with _lock:
        data = _load(home); parse(version)
        if version == data['active']: raise ValueError('De actieve versie kun je niet verwijderen.')
        folder = _folder(home, version)
        if folder.exists(): shutil.rmtree(folder)
        data['versions'].pop(version, None)
        if data['previous'] == version: data['previous'] = None
        _save(home, data)
    return state(home)

def command(home):
    """[node, rea.mjs] of the active, checked version, for NightShift's own analysis steps."""
    data = _load(home); version = data['active']
    if not version: raise ValueError('REA is nog niet geïnstalleerd. Installeer het bij Analyse-engine.')
    _meta, main = _main(_folder(home, version)); node = node_info()['path']
    if not node: raise ValueError('Node.js ontbreekt.')
    return [node, str(main)]


# ---------------------------------------------------------------- analysis for Project starten
# Execution-free follow-up probes that REA itself proposes. Anything that starts, debugs or captures a program is left out.
SAFE_PROBES = ('inspect_pe_imports', 'inspect_pe_resources', 'inspect_pe_certificates', 'inspect_pe_load_config', 'inspect_pe_overlay',
               'inspect_native_exports', 'inspect_binary_hardening', 'inspect_managed_artifact', 'inspect_managed_native_boundaries',
               'inspect_android_package', 'inspect_apk_signature', 'identify_flutter_build', 'inspect_electron_fuses', 'identify_native_toolchain',
               'audit_release_exposure')
DEEP = ('pe', 'elf', 'macho', 'mach-o')
JS_MARKS = ('package.json', 'node_modules', 'app.asar', 'index.html')
MAX_PROBES = 8
SUMMARY_CHARS = 12000

def _short(value, depth=0):
    """A compact, readable picture of one REA result: counts for lists, a few names, scalars as they are."""
    if isinstance(value, dict):
        if depth >= 2: return '{…}'
        parts = []
        for k, v in value.items():
            if k in ('evidence_id', 'evidence_links', 'local_path', 'raw_result', 'view_digest', 'parent_digest') or k.endswith('_id'): continue
            parts.append(f'{k}: {_short(v, depth + 1)}')
            if len(parts) >= 10: parts.append('…'); break
        return '{' + '; '.join(parts) + '}'
    if isinstance(value, list):
        names = [str(x.get('name') or x.get('dll') or x.get('library') or x.get('kind') or x.get('operation') or '') if isinstance(x, dict) else str(x) for x in value[:6]]
        names = [n[:60] for n in names if n]
        return f'{len(value)}×' + (f' ({", ".join(names)}{", …" if len(value) > 6 else ""})' if names else '')
    text = str(value)
    return text if len(text) <= 120 else text[:117] + '…'

def _section(title, ev):
    res = ev.get('normalized_result') if isinstance(ev, dict) else None
    lines = [f'### {title}']
    if isinstance(ev, dict) and ev.get('error'):
        return lines + [f'Niet gelukt: {str(ev.get("message") or ev.get("error"))[:300]}']
    if isinstance(res, dict):
        for k, v in res.items():
            if k in ('subject', 'evidence_links', 'coverage', 'limitations', 'inspection_id', 'substeps', 'next_probes', 'unexplored_branches', 'artifact', 'view', 'kind') or k.endswith(('_id', '_digest')): continue
            lines.append(f'- {k}: {_short(v)}')
            if len(lines) > 14: lines.append('- …'); break
    lim = (res or {}).get('limitations') if isinstance(res, dict) else None
    if lim: lines.append('- grenzen: ' + ' | '.join(str(x)[:160] for x in lim[:3]))
    return lines

def _probe(main, op, path, work, env):
    run = _run(main, [op.replace('_', '-'), str(path), '--json', '--no-retain'], work, 240, env)
    try: return _json_out(run)
    except ValueError as e: return {'error': 'geen JSON', 'message': str(e)}

def analyze(home, path, progress, stop=lambda: False):
    """One click from Project starten: REA reads one package or folder without running it and writes the evidence to the library.
    Returns a bounded Dutch summary that goes into the goal of the report session."""
    target = Path(str(path or '')).expanduser()
    if not target.is_absolute() or not target.exists(): raise ValueError('Kies een bestaand bestand of een bestaande map.')
    target = target.resolve()
    if not _load(home)['active']:
        progress('REA is nog niet geïnstalleerd: eerst installeren…', True)
        got = install(home, latest()['version'], progress)
        if not got['active']: raise ValueError(got['message'])
    version = _load(home)['active']; _meta, main = _main(_folder(home, version)); env = provider_env(home)
    out_dir = Path(home) / 'analysis' / 'rea' / time.strftime('%Y%m%d-%H%M%S'); out_dir.mkdir(parents=True, exist_ok=True)
    def keep(name, data): (out_dir / f'{name}.json').write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    progress(f'REA {version} leest {target.name} (niets wordt gestart of geïnstalleerd)…', True)
    first = _probe(main, 'inspect_artifact', target, out_dir, env); keep('inspect_artifact', first)
    if first.get('error'): raise ValueError('REA kon dit niet openen: ' + str(first.get('message') or first['error'])[:300])
    ident = (first.get('subject') or {}).get('identity') or {}; fmt = str(ident.get('format') or 'onbekend').lower()
    sections = [f'Bron: {target.name} · formaat {fmt}{" · " + ident["architecture"] if ident.get("architecture") else ""} · SHA-256 {str(ident.get("sha256") or "")[:16]}…', *_section('Overzicht (inspect_artifact)', first)]
    asked = [p.get('operation') for p in (first.get('normalized_result') or {}).get('next_probes') or [] if isinstance(p, dict)]
    todo = [op for op in dict.fromkeys(asked) if op in SAFE_PROBES][:MAX_PROBES]
    skipped = [op for op in dict.fromkeys(asked) if op and op not in SAFE_PROBES and op not in ('analyze_javascript_application', 'inspect', 'open_binary')]
    done = ['inspect_artifact']
    for i, op in enumerate(todo, 1):
        if stop(): progress('Gestopt op jouw verzoek.', True); break
        progress(f'Onderzoek {i}/{len(todo)}: {op}…', True)
        ev = _probe(main, op, target, out_dir, env); keep(op, ev); sections += _section(op, ev); done.append(op)
    if target.is_dir() and any((target / m).exists() for m in JS_MARKS) and not stop():
        progress('JavaScript-toepassing statisch reconstrueren (kan een halve minuut duren)…', True)
        ev = _probe(main, 'analyze_javascript_application', target, out_dir, env); keep('analyze_javascript_application', ev); done.append('analyze_javascript_application')
        sections += _section('JavaScript-toepassing', ev.get('summary') if isinstance(ev.get('summary'), dict) else ev)
    if fmt in DEEP and env and not stop():
        progress('Ghidra: overzicht van de programmacode (kan enkele minuten duren)…', True)
        ev = _probe(main, 'inspect', target, out_dir, env); keep('inspect', ev); sections += _section('Programmacode (Ghidra)', ev); done.append('inspect')
    elif fmt in DEEP: sections.append('Zonder Ghidra: geen leesbare programmacode. Installeer Ghidra bij Analyse-engine voor diepere analyse.')
    if skipped: sections.append('Niet gedaan (start of debugt het programma, of vraagt een extra hulpmiddel): ' + ', '.join(skipped[:10]))
    head = f'REA-bewijs (REA {version}, gemeten zonder het programma uit te voeren; volledige JSON in {out_dir})'
    text = head + '\n' + '\n'.join(sections)
    if len(text) > SUMMARY_CHARS: text = text[:SUMMARY_CHARS - 40].rsplit('\n', 1)[0] + '\n… (ingekort; zie de JSON-bestanden)'
    (out_dir / 'REA-BEWIJS.md').write_text(text, encoding='utf-8')
    return {'status': 'done', 'format': fmt, 'probes': done, 'skipped': skipped, 'folder': str(out_dir), 'summary': text,
            'message': f'REA onderzocht {target.name}: {len(done)} onderzoek(en), bewijs in {out_dir.name}.'}


# ---------------------------------------------------------------- Ghidra + Java, one click
GHIDRA_API = 'https://api.github.com/repos/NationalSecurityAgency/ghidra/releases/latest'
JDK_API = 'https://api.adoptium.net/v3/assets/latest/25/hotspot?architecture=x64&image_type=jdk&os=windows&vendor=eclipse'
GHIDRA_MIN = (12, 2)

def _get_json(url):
    req = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'NightShift'})
    try:
        with urllib.request.urlopen(req, timeout=15) as r: return json.loads(r.read(8 * 1024 * 1024))
    except urllib.error.HTTPError as e: raise ValueError(f'{urllib.parse.urlsplit(url).hostname} antwoordt met HTTP {e.code}.') from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e: raise ValueError(f'Niet bereikbaar: {getattr(e, "reason", e)}') from None

def ghidra_plan():
    """What one click will download: exact files, sizes and the SHA-256 that the publishers list."""
    rel = _get_json(GHIDRA_API); tag = str(rel.get('tag_name') or '')
    m = re.fullmatch(r'Ghidra_(\d+)\.(\d+)(?:\.(\d+))?_build', tag)
    if not m or (int(m[1]), int(m[2])) < GHIDRA_MIN: raise ValueError(f'Onverwachte Ghidra-versie: {tag or "geen"}; REA vraagt 12.2 of nieuwer.')
    asset = next((a for a in rel.get('assets') or [] if str(a.get('name', '')).endswith('.zip') and str(a.get('digest', '')).startswith('sha256:')), None)
    if not asset: raise ValueError('Geen Ghidra-zip met SHA-256 gevonden in de officiële release.')
    jdk = next(iter(_get_json(JDK_API) or []), None)
    pkg = (jdk or {}).get('binary', {}).get('package') or {}
    if not re.fullmatch(r'[0-9a-f]{64}', str(pkg.get('checksum') or '')) or not str(pkg.get('link', '')).startswith('https://github.com/adoptium/'):
        raise ValueError('Geen Java 25 (Temurin) met SHA-256 gevonden bij Adoptium.')
    version = '.'.join(x for x in m.groups() if x)
    return {'ghidra': {'version': version, 'name': asset['name'], 'size': int(asset['size']), 'sha256': asset['digest'][7:], 'url': asset['browser_download_url']},
            'jdk': {'version': jdk['release_name'], 'name': pkg['name'], 'size': int(pkg['size']), 'sha256': pkg['checksum'], 'url': pkg['link']}}

def _download(item, folder, progress, stop):
    """Resumable download to .part; only a file with the listed SHA-256 is kept."""
    target = Path(folder) / item['name']; part = target.with_name(target.name + '.part')
    if target.is_file() and target.stat().st_size == item['size'] and _sha256(target) == item['sha256']: progress(f'{item["name"]} al aanwezig; SHA-256 klopt.', True); return target
    have = part.stat().st_size if part.is_file() else 0
    if have > item['size']: part.unlink(); have = 0
    req = urllib.request.Request(item['url'], headers={'User-Agent': 'NightShift', **({'Range': f'bytes={have}-'} if have else {})})
    progress(f'Downloaden: {item["name"]} ({item["size"] / 1024 ** 2:.0f} MB)…', True); last = 0.0
    with urllib.request.urlopen(req, timeout=60) as r:
        if have and r.status != 206: have = 0
        with open(part, 'ab' if have else 'wb') as f:
            while True:
                if stop(): return None
                block = r.read(1024 * 1024)
                if not block: break
                f.write(block); have += len(block)
                if time.monotonic() - last > .5: last = time.monotonic(); progress(f'Downloaden: {item["name"]} {have / item["size"]:.0%}')
    if part.stat().st_size != item['size'] or _sha256(part) != item['sha256']:
        part.unlink(missing_ok=True); raise ValueError(f'{item["name"]}: grootte of SHA-256 klopt niet; het bestand is verwijderd.')
    part.replace(target); progress(f'{item["name"]}: SHA-256 klopt.', True); return target

def _unzip(archive, dest, progress):
    """Extract next to the final folder, refuse paths that leave it, then move into place. Returns the single top folder."""
    import zipfile
    dest = Path(dest); temp = dest.with_name(dest.name + '.tmp')
    if temp.exists(): shutil.rmtree(temp)
    temp.mkdir(parents=True); progress(f'Uitpakken: {Path(archive).name}…', True)
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            out = (temp / info.filename).resolve()
            if not out.is_relative_to(temp.resolve()): raise ValueError('Het archief bevat een pad buiten de doelmap; gestopt.')
        z.extractall(temp)
    tops = list(temp.iterdir()); single = tops[0].name if len(tops) == 1 and tops[0].is_dir() else None
    if dest.exists(): shutil.rmtree(dest)
    temp.rename(dest)
    return dest / single if single else dest

def install_ghidra(home, progress, stop=lambda: False):
    """Java 25 + Ghidra in NightShift's own library, checked by SHA-256. Nothing is changed in Windows settings:
    only REA processes started by NightShift get GHIDRA_INSTALL_DIR and JAVA_HOME."""
    plan = ghidra_plan(); lib = Path(home) / 'library'; downloads = lib / 'downloads'; downloads.mkdir(parents=True, exist_ok=True)
    need = (plan['ghidra']['size'] + plan['jdk']['size']) * 3
    if shutil.disk_usage(lib).free < need: raise ValueError(f'Te weinig schijfruimte: nodig ongeveer {need / 1024 ** 3:.1f} GB op {lib.anchor}.')
    files = {}
    for key in ('jdk', 'ghidra'):
        got = _download(plan[key], downloads, progress, stop)
        if not got: return {'status': 'paused', 'message': 'Gepauzeerd. Klik opnieuw op Ghidra installeren om verder te gaan.'}
        files[key] = got
    java = _unzip(files['jdk'], lib / 'jdk' / plan['jdk']['version'].replace('+', '_'), progress)
    ghidra = _unzip(files['ghidra'], lib / 'ghidra' / plan['ghidra']['version'], progress)
    if not (java / 'bin' / 'java.exe').is_file(): raise ValueError('java.exe ontbreekt na uitpakken.')
    if not (ghidra / 'support').is_dir(): raise ValueError('Ghidra lijkt onvolledig: de map support ontbreekt.')
    with _lock:
        data = _load(home); data['ghidra'] = {'version': plan['ghidra']['version'], 'dir': str(ghidra), 'java_home': str(java), 'jdk': plan['jdk']['version'],
                                              'installed_at': time.strftime('%Y-%m-%dT%H:%M:%S')}; _save(home, data)
    for f in files.values(): f.unlink(missing_ok=True)
    if not _load(home)['active']: return {'status': 'installed', 'message': f'Ghidra {plan["ghidra"]["version"]} en Java {plan["jdk"]["version"]} staan klaar. Installeer REA om ze te gebruiken.'}
    progress('REA opnieuw controleren met Ghidra…', True); res = check(home, progress)
    ready = bool((_load(home)['versions'].get(_load(home)['active'], {}).get('check') or {}).get('ghidra'))
    return {'status': 'installed', 'check': res['check'],
            'message': f'Ghidra {plan["ghidra"]["version"]} met Java {plan["jdk"]["version"]} geïnstalleerd.' + (' REA ziet Ghidra.' if ready else ' Let op: REA meldt Ghidra nog niet als beschikbaar; zie het verslag.')}
