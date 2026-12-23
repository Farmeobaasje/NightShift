"""NightShift V2 library: LoRA search/install from Hugging Face and MCP servers (install, status, tool choice), without tkinter.
Same stores, registry and checks as V1.1 (Intelligence → LoRA Library and Koppelingen → MCP-bibliotheek).
Nothing from a repository is executed; sizes and SHA-256 always come from the pinned Hub metadata, never from the browser."""
from __future__ import annotations
import hashlib, json, os, re, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import nightshift_compat as compat
import nightshift_hubinfo as info
import nightshift_mcp as mcp
import nightshift_mcplib as mcplib
import nightshift_library as library
from nightshift import atomic_json
from nightshift_hub import Hub, classify_file, is_projector

MAX_FILE = 4 * 1024 ** 3


# ---------------------------------------------------------------- Hugging Face
def _net(fn):
    """Network errors become one readable sentence for the interface."""
    try: return fn()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403): raise ValueError('Deze repository is afgeschermd (gated of privé); Night Shift logt niet in bij Hugging Face.') from None
        if e.code == 404: raise ValueError('Repository of bestand niet gevonden op Hugging Face.') from None
        raise ValueError(f'Hugging Face antwoordt met HTTP {e.code}; probeer het later opnieuw.') from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e: raise ValueError(f'Hugging Face is niet bereikbaar: {getattr(e, "reason", e)}') from None

def _looks_like_lora(row):
    text = ' '.join([str(row.get('id', ''))] + [t for t in row.get('tags') or [] if isinstance(t, str)]).lower()
    return any(k in text for k in ('lora', 'adapter', 'adapted', 'peft'))

_base = {}
def my_base():
    """Name of the configured LoRA base model, from the .gguf itself ('' when it is not set)."""
    path = (_store().get('settings', 'adaptive', {}) or {}).get('model_path') or ''
    if path not in _base:
        try:
            from nightshift_lora_convert import read_gguf_info
            kv = read_gguf_info(path)['kv']; _base[path] = str(kv.get('general.basename') or kv.get('general.name') or '')
        except Exception: _base[path] = ''
    return _base[path]

def local_models():
    import nightshift_models as nsm
    return compat.profiles(nsm._tags()[0])

def hub_search(query, hub=None, base=None):
    """Search results that say what a LoRA does: specialism, summary from the card, fit with the own base model."""
    query = str(query or '').strip()
    if not 2 <= len(query) <= 200: raise ValueError('Typ een zoekwoord van 2 tot 200 tekens.')
    from nightshift_models import parse_repo
    hub = hub or Hub(); repo = parse_repo(query) if '/' in query else None; own = base is None; base = my_base() if own else base; here = local_models() if own else []
    rows = [r for r in _net(lambda: hub.search(repo or query)) if r.get('id')]; cards = info.readmes(hub, rows); out = []
    for r in rows:
        d = info.describe(r, cards.get(r['id']) or {}); names = [str(x.get('rfilename') or '').lower() for x in r.get('siblings') or []]; have = compat.by_name(d['base_models'], here)
        out.append(dict(d, lora=_looks_like_lora(r), gguf='gguf' in (r.get('tags') or []), base_match='yes' if have and have[0]['relation'] == 'trained' else info.base_match(d['base_models'], base), fits=have,
                        ready=any(n.endswith('.gguf') and not is_projector(n) for n in names), convertible=any(n.endswith('adapter_config.json') for n in names)))
    return {'query': query, 'open': repo, 'base': base, 'results': out}

def _config_name(filename):
    folder = filename.rpartition('/')[0]
    return (folder + '/' if folder else '') + 'adapter_config.json'

def _files(meta):
    names = {x.get('rfilename') for x in meta.get('siblings') or []}; out = []
    for x in meta.get('siblings') or []:
        name = x.get('rfilename') or ''
        if Path(name).suffix.lower() not in ('.gguf', '.safetensors'): continue
        lfs = x.get('lfs') or {}; size = x.get('size') or lfs.get('size') or 0; sha = lfs.get('sha256'); kind = 'no'; note = classify_file(name, size)
        if not sha or not size: note = 'geen controleerbare SHA-256 of grootte'
        elif size > MAX_FILE or is_projector(name) or re.search(r'model-\d+-of-\d+', name): pass
        elif name.lower().endswith('.gguf'): kind = 'gguf'
        elif _config_name(name) not in names: note = 'adapter_config.json ontbreekt: sterkte onbekend, omzetten is niet veilig'
        else: kind = 'convert'; note = 'safetensors: wordt gecontroleerd en omgezet naar GGUF'
        out.append({'name': name, 'size': size, 'sha256': sha, 'action': kind, 'note': note})
    return sorted(out, key=lambda f: ({'gguf': 0, 'convert': 1, 'no': 2}[f['action']], f['size']))

def hub_repo(repo, rev='main', hub=None):
    meta = _net(lambda: (hub or Hub()).inspect(str(repo or ''), rev or 'main')); card = meta.get('cardData') or {}
    installed = {a.get('sha256') for a in _store().list('adapter')} | {a.get('source_sha256') for a in _store().list('adapter')}
    files = _files(meta); base = my_base()
    for f in files: f['installed'] = bool(f['sha256'] and f['sha256'] in installed)
    d = info.describe(meta, info.readme(hub or Hub(), meta['id'], meta['sha'])); best = next((f for f in files if f['action'] != 'no'), None); tech = {}; trained_on = []
    names = {x.get('rfilename') for x in meta.get('siblings') or []}; cfg = _config_name(best['name']) if best else 'adapter_config.json'
    if cfg in names or 'adapter_config.json' in names:
        try:
            a = json.loads((hub or Hub()).small(meta['id'], meta['sha'], cfg if cfg in names else 'adapter_config.json').decode('utf-8')); t = a.get('target_modules')
            trained_on = [str(a['base_model_name_or_path'])] if a.get('base_model_name_or_path') else []
            tech = {'rank': a.get('r'), 'alpha': a.get('lora_alpha'), 'targets': len(t) if isinstance(t, list) else None}
        except (OSError, ValueError, AttributeError): pass
    try:
        import nightshift_models as nsm
        tags = nsm._tags()[0]; model = compat.needs(meta, hub or Hub(), compat.profiles(tags), nsm.hardware(tags), trained_on)
    except (OSError, ValueError, KeyError): model = None
    match = 'yes' if model and model['installed'] and model['installed'][0]['relation'] == 'trained' else info.base_match(d['base_models'], base)
    return {**d, 'model': model, 'card': info.readme(hub or Hub(), meta['id'], meta['sha']), 'tech': tech, 'base': base, 'base_match': match, 'recommended': best['name'] if best else None,
            'id': meta['id'], 'revision': meta['sha'], 'base_model': card.get('base_model'), 'gated': bool(meta.get('gated')),
            'tags': [t for t in meta.get('tags') or [] if isinstance(t, str)][:30], 'files': files}


# ---------------------------------------------------------------- LoRA install
def _store():
    from nightshift_intelligence_service import store
    return store()

def freeze_enabled(st):
    """First explicit choice: write down which adapters were implicitly on, so nothing changes for the others."""
    items = st.list('adapter')
    if any('enabled' in a for a in items): return
    cfg = st.get('settings', 'adaptive', {}) or {}
    for other in items:
        oid = other.pop('id'); st.put('adapter', oid, dict(other, enabled=other.get('sha256') == cfg.get('adapter_sha256')))

def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''): h.update(block)
    return h.hexdigest()

def _fetch(hub, repo, rev, f, root, progress, stop):
    target = Path(root) / repo / rev / f['name']
    if target.is_file() and target.stat().st_size == f['size'] and _sha(target) == f['sha256']:
        progress('Al gedownload; SHA-256 klopt.', True); return target
    progress(f'Downloaden: {f["name"]} ({f["size"] / 1024 ** 2:.1f} MiB)', True); last = [0.0]
    def step(done, total):
        if time.monotonic() - last[0] > .4: last[0] = time.monotonic(); progress(f'Downloaden: {done / total:.0%} van {total / 1024 ** 2:.0f} MiB')
    got = _net(lambda: hub.download(repo, rev, f['name'], root, f['sha256'], f['size'], stop=stop, progress=step))
    if got['status'] != 'downloaded': return None
    progress(f'SHA-256 klopt ({f["sha256"][:16]}…).', True); return Path(got['path'])

def lora_install(repo, rev, filename, progress, stop=lambda: False, hub=None, data=None):
    """Download (and convert when needed) one LoRA, register it, run the load test and only then switch it on."""
    import nightshift_intelligence_service as svc
    hub = hub or Hub(); data = Path(data or svc.DATA); st = _store()
    if not re.fullmatch(r'[0-9a-f]{40}', str(rev or '')): raise ValueError('Kies de repository opnieuw; de exacte versie ontbreekt.')
    meta = _net(lambda: hub.inspect(repo, rev)); f = next((x for x in _files(meta) if x['name'] == filename), None)
    if not f: raise ValueError('Dit bestand staat niet in de repository.')
    if f['action'] == 'no': raise ValueError(f'Niet te installeren: {f["note"]}.')
    card = meta.get('cardData') or {}; key = f'{repo}@{rev}:{filename}'; root = data / 'downloads'
    item = {'status': 'downloaded', 'repo': repo, 'revision': rev, 'base_model': card.get('base_model'), 'license': card.get('license'), 'format': 'gguf',
            'tags': [t for t in meta.get('tags') or [] if isinstance(t, str)][:30], 'validation_status': 'unverified', 'benchmark_status': 'unverified', 'enabled': False}
    if f['action'] == 'convert':
        import nightshift_lora_convert as lc
        base = (st.get('settings', 'adaptive', {}) or {}).get('model_path'); names = compat.by_name(info.bases_of(meta), here := local_models()); target = next((p for n in names for p in here if p['name'] == n['model'] and p['path']), None)
        if target and not (base and any(p['path'] and Path(p['path']) == Path(base) and p['name'] in [n['model'] for n in names if n['relation'] == names[0]['relation']] for p in here)): base = target['path']
        if not base or not Path(base).is_file(): raise ValueError('Stel eerst het basismodel (.gguf) in bij LoRA-server; omzetten controleert de adapter daartegen.')
        progress('Vooraf controleren: alleen de header en adapter_config.json…', True)
        config = json.loads(_net(lambda: hub.small(repo, rev, _config_name(filename))).decode('utf-8'))
        _plan, lines = lc.plan(filename, config, lc.read_gguf_info(base), header=lc.parse_header(_net(lambda: hub.header(repo, rev, filename))))
        for x in lines: progress(x, True)
        progress('Voorcontrole geslaagd: deze adapter past op je basismodel.', True)
        path = _fetch(hub, repo, rev, f, root, progress, stop)
        if not path: return {'status': 'paused', 'message': 'Gepauzeerd. Klik opnieuw op Installeren om verder te gaan waar hij was.'}
        sub = filename.rpartition('/')[0].rpartition('/')[2]; name = repo.split('/')[-1] + (f'-{sub}' if sub else '') + '-converted-lora-F16.gguf'
        res = lc.convert(path, config, base, root / repo / rev / 'converted' / name, name=repo.split('/')[-1], progress=lambda x: progress(x, not x.startswith('   …')))
        key += '#gguf'; item.update(path=res['out'], sha256=res['sha256'], size=res['size'], name=name, converted_from=filename, source_sha256=f['sha256'],
                                    conversion={k: res[k] for k in ('report', 'targets', 'r', 'alpha')})
    else:
        path = _fetch(hub, repo, rev, f, root, progress, stop)
        if not path: return {'status': 'paused', 'message': 'Gepauzeerd. Klik opnieuw op Installeren om verder te gaan waar hij was.'}
        item.update(path=str(path), sha256=f['sha256'], size=f['size'], name=filename)
    freeze_enabled(st); old = st.get('adapter', key) or {}
    item.update({k: old[k] for k in ('tasks', 'profile') if old.get(k)})
    st.put('adapter', key, item)
    if f['action'] == 'convert': st.emit('ADAPTER_CONVERTED', adapter_id=key, sha256=item['sha256'], source_sha256=f['sha256'])
    else: st.emit('ADAPTER_DOWNLOADED', adapter_id=key, sha256=item['sha256'])
    if svc.active_run():
        return {'status': 'installed', 'id': key, 'enabled': False, 'message': 'Geïnstalleerd, maar nog uit: er loopt een run en die gebruikt de GPU. Doe daarna de laadtest en zet hem aan.'}
    if stop(): return {'status': 'installed', 'id': key, 'enabled': False, 'message': 'Geïnstalleerd, maar nog uit: de laadtest is overgeslagen.'}
    progress('Laadtest: basismodel met deze LoRA op de GPU laden (meestal binnen 2 minuten; de eerste keer op een pc tot 15)…', True)
    from nightshift_adaptive import load_check
    cfg = st.get('settings', 'adaptive', {}) or {}; on_main = compat.shape_fit(item['path'], cfg.get('model_path'))[0]
    if on_main is False:  # not for the configured base model: try it on a model on this PC that it does fit
        have = compat.fits(item, local_models())
        if not have:
            text = 'Past op geen enkel model op je pc. Hieronder zie je welk model erbij hoort.'; st.put('adapter', key, dict(st.get('adapter', key) or item, enabled=False))
            return {'status': 'installed', 'id': key, 'enabled': False, 'message': 'Geïnstalleerd, maar uit. ' + text}
        row = next(p for p in local_models() if p['name'] == have[0]['model']); check = load_check(st, dict(item, id=key), data / 'load-checks', row['path'], row['name']); ok = check.get('load_check') == 'ok'
        compat.record(st, key, row['name'], ok, check.get('load_message'))
    else: check = load_check(st, dict(item, id=key), data / 'load-checks'); ok = check.get('load_check') == 'ok'
    st.put('adapter', key, dict(st.get('adapter', key) or item, **check, enabled=ok))
    return {'status': 'installed', 'id': key, 'enabled': ok,
            'message': 'Geïnstalleerd, laadtest geslaagd en ingeschakeld. Een geslaagde laadtest zegt nog niets over de kwaliteit.' if ok else f'Geïnstalleerd, maar uit: de laadtest mislukte ({check.get("load_message")}).'}

def lora_folder(item_id):
    item = _store().get('adapter', str(item_id or ''))
    if not item: raise FileNotFoundError(item_id)
    folder = Path(item.get('path', '')).parent
    if not folder.is_dir(): raise ValueError('De map van deze LoRA bestaat niet meer.')
    os.startfile(folder); return {'opened': str(folder)}


# ---------------------------------------------------------------- MCP
_lock = threading.Lock(); _checks = {}

def _python():
    p = Path(sys.executable); return p.with_name('python.exe') if p.name.lower() == 'pythonw.exe' else p

_user_env = mcp.user_env

def _search_provider():
    """Kindly can only search with a provider: (ok, sentence)."""
    serper, searx = _user_env('SERPER_API_KEY'), _user_env('SEARXNG_BASE_URL')
    if not serper[0] and not searx[0]: return False, 'Zoeken werkt nog niet: stel SERPER_API_KEY of SEARXNG_BASE_URL in bij de Windows-omgevingsvariabelen en start de service opnieuw.'
    if 'process' not in (serper[0], searx[0]): return False, 'De zoekinstelling staat in Windows maar is nieuwer dan deze service; start de service opnieuw.'
    if serper[0] == 'process': return True, 'Zoekprovider: Serper (sleutel ingesteld, niet getest).'
    try:
        with urllib.request.urlopen(searx[1], timeout=4) as r: r.read(1)
        return True, 'Zoekprovider: SearXNG, bereikbaar.'
    except urllib.error.HTTPError as e: return e.code < 500, f'Zoekprovider: SearXNG antwoordt met HTTP {e.code}.'
    except (OSError, ValueError): return False, 'De ingestelde SearXNG-server is niet bereikbaar; zoeken werkt nu niet.'

def _write(home, change):
    with _lock:
        items = mcp.registry(home); change(items); Path(home).mkdir(parents=True, exist_ok=True); atomic_json(Path(home) / 'mcp-servers.json', items)

def save_github_token(home, token):
    import nightshift_github
    entry = mcp.registry(home).get('github') or {}
    if entry.get('package') != 'github' or mcp.GITHUB_TOKEN not in entry.get('secrets', []):
        raise ValueError('Koppel eerst GitHub uit de bibliotheek.')
    if not isinstance(token, str) or not re.fullmatch(r'(?:ghp_|github_pat_)[a-zA-Z0-9_]{20,1000}', token.strip()):
        raise ValueError('Vul een persoonlijk GitHub-token in dat begint met ghp_ of github_pat_.')
    nightshift_github.save(token.strip())
    _checks.pop((str(home), 'github'), None)
    return {'saved': True}

def mcp_state(home):
    items = mcp.registry(home); catalog = []
    for key, (title, text, version, _url, _sum, tools) in library.CATALOG.items():
        e = items.get(key)
        catalog.append({'key': key, 'title': title, 'description': text, 'version': version, 'tools': tools, 'card': mcplib.card(None, key), 'needs': mcplib.needs(key), 'note': library.SETUP.get(key, {}).get('note'),
                        'state': 'missing' if not e else 'installed' if e.get('package') == key else 'name_taken', 'installed_version': (e or {}).get('version')})
    catalog.append({'key': 'vonk', 'title': 'Vonk · projectbrief', 'description': 'Voorbeeldserver met de afgesproken profiel-, match- en chatflow.', 'version': 'demo',
                    'tools': ['projectbrief'], 'card': mcplib.card(None, 'vonk'), 'needs': [], 'note': None, 'state': 'installed' if 'vonk' in items else 'missing', 'installed_version': None})
    servers = [{'name': n, 'package': e.get('package'), 'version': e.get('version'), 'tools': e.get('tools') or [], 'command': e.get('command') or [], 'card': mcplib.card(e, n), 'registry': e.get('registry'),
                'check': _checks.get((str(home), n))} for n, e in sorted(items.items())]
    return {'catalog': catalog, 'servers': servers, 'phases': mcplib.PHASES, 'unfiled': len(mcplib.unfiled(items))}

def _check_one(entry):
    t = time.monotonic(); out = {'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'available': [], 'missing': []}
    gone = [a for a in entry.get('command') or [] if re.match(r'[A-Za-z]:[\\/]', a) and not Path(a).exists()]
    if gone: return dict(out, state='failed', message=f'Bestand ontbreekt: {gone[0]}. Installeer opnieuw.', seconds=0)
    try:
        names = [x['name'] for x in mcp.exchange(entry, 'tools/list', {}, timeout=40)['tools'] if mcp.NAME.fullmatch(str(x.get('name', '')))]
    except Exception as e: return dict(out, state='failed', message=f'Start niet of antwoordt niet: {str(e)[:300]}', seconds=round(time.monotonic() - t, 1))
    missing = [x for x in entry.get('tools') or [] if x not in names]; out.update(available=names, missing=missing, seconds=round(time.monotonic() - t, 1))
    if missing: return dict(out, state='warn', message='Deze toegestane tools biedt de server niet meer aan: ' + ', '.join(missing))
    if not entry.get('tools'): return dict(out, state='warn', message='De server werkt, maar er zijn geen tools toegestaan.')
    if entry.get('package') == 'kindly':
        ok, text = _search_provider(); return dict(out, state='ok' if ok else 'warn', message=text)
    lacking = [x['text'] for x in mcplib.entry_needs(entry) if not x['ok']]
    if lacking: return dict(out, state='warn', message='De server start, maar werkt nog niet volledig: ' + ' '.join(lacking))
    return dict(out, state='ok', message=f'Beschikbaar; {len(names)} tool(s) gevonden.')

def mcp_check(home, name=None):
    """Really start each server and ask for its tools. No tool is called."""
    items = mcp.registry(home)
    if name and name not in items: raise FileNotFoundError(name)
    todo = {name: items[name]} if name else items
    if todo:
        with ThreadPoolExecutor(min(6, len(todo))) as pool:
            for n, res in zip(todo, pool.map(_check_one, todo.values())): _checks[(str(home), n)] = res
    return mcp_state(home)

def mcp_install(home, key, progress):
    """One click: pinned package, checksum or exact version, connection test, then the registry. Reinstalling keeps the chosen tools."""
    old = mcp.registry(home).get(key)
    if key == 'vonk':
        progress('Verbinding met Vonk testen…'); entry = {'command': [str(_python()), str(Path(__file__).with_name('vonk_mcp_server.py').resolve())], 'tools': ['projectbrief']}
        if 'projectbrief' not in {t.get('name') for t in mcp.exchange(entry, 'tools/list', {})['tools']}: raise ValueError('Projectbrief ontbreekt.')
    else:
        if key not in library.CATALOG: raise ValueError('Onbekend MCP-pakket.')
        if old and old.get('package') != key: raise ValueError(f'De naam {key} is al in gebruik door een eigen koppeling.')
        progress('Downloaden, installeren en verbinding testen; dit kan enkele minuten duren…'); entry = library.install(Path(home), key)
    if old and old.get('tools'): entry['tools'] = [t for t in old['tools'] if mcp.NAME.fullmatch(t)]
    if old and old.get('card'): entry['card'] = old['card']
    def put(items):
        now = items.get(key)
        if now and key != 'vonk' and now.get('package') != key: raise ValueError(f'De naam {key} is inmiddels in gebruik.')
        items[key] = entry
    _write(home, put); progress('Beschikbaarheid controleren…'); _checks[(str(home), key)] = _check_one(entry)
    return {'name': key, 'check': _checks[(str(home), key)]}

_EDITOR_SHA256 = '76a8f35f2d0814d5937eb6cd060b0dc6cb9c2ae5e575e9e085cf1d19ff353431'


def _existing_editor(folder):
    # Recover the pinned npm package after the old installer failed during initialization.
    import hashlib
    import shutil
    main = folder / 'node_modules' / mcplib.EDITOR_PACKAGE / 'dist' / 'server.js'
    node = shutil.which('node.exe')
    if not node or not main.is_file() or not main.resolve().is_relative_to(folder.resolve()): return None
    if hashlib.sha256(main.read_bytes()).hexdigest() != _EDITOR_SHA256: return None
    return dict(command=[node, str(main), *mcplib.EDITOR_ARGS], tools=[], version=mcplib.EDITOR_VERSION, cwd=str(folder),
                env={}, secrets=[], source=dict(kind='npm', name=mcplib.EDITOR_PACKAGE, version=mcplib.EDITOR_VERSION))


def mcp_install_registry(home, name, version, values, progress):
    """A server from the official MCP registry: exact version, no install scripts, and no tool allowed until the owner picks them."""
    items = mcp.registry(home)
    key = next((k for k, e in items.items() if e.get('registry') == name), None) or mcplib.free_name(name, set(items) | set(library.CATALOG) | {'vonk'})
    old = items.get(key) or {}
    editor = name == mcplib.EDITOR_ID and version == mcplib.EDITOR_VERSION
    if editor and (not isinstance(values, dict) or values.get('expectedPackage') != mcplib.EDITOR_PACKAGE):
        raise ValueError('Het npm-pakket is gewijzigd. Zoek het project opnieuw.')
    root = Path(home) / 'library' / 'register' / key
    entry = _existing_editor(root / mcplib.EDITOR_VERSION) if editor and not old else None
    if entry:
        progress('Three.js Editor is al gedownload. De werkmap wordt automatisch ingesteld…')
        required = []
    else:
        progress('Three.js Editor voorbereiden…' if editor else 'GitHub en npm opnieuw vergelijken…' if name.startswith('github:') else 'Gegevens uit het MCP-register ophalen…')
        plan = mcplib.plan(name, version, values)
        if name.startswith('github:') and (not isinstance(values, dict) or values.get('expectedPackage') != plan['package']):
            raise ValueError('Het npm-pakket is gewijzigd. Zoek het project opnieuw.')
        progress(f'{plan["package"]} {plan["version"]} installeren en verbinding testen; dit kan enkele minuten duren…')
        entry = library.install_package(root / plan['version'], plan['kind'], plan['package'], plan['version'], plan['args'], plan['env'], plan['secrets'])
        required = plan['required']
    if editor:
        import hashlib
        if hashlib.sha256(Path(entry['command'][1]).read_bytes()).hexdigest() != _EDITOR_SHA256:
            raise ValueError('Three.js Editor komt niet overeen met de gecontroleerde versie 0.2.0.')
        entry['card'] = dict(mcplib.EDITOR_CARD)
    entry.update(registry=name, required=required); offers = [t['name'] for t in mcp.exchange(entry, 'tools/list', {}, timeout=60)['tools'] if mcp.NAME.fullmatch(str(t.get('name', '')))]
    if not offers: raise ValueError('Deze server start, maar biedt geen bruikbare tools aan.')
    entry['tools'] = [t for t in old.get('tools') or [] if t in offers]
    if old.get('card'): entry['card'] = old['card']
    def put(now):
        if key in now and now[key].get('registry') != name: raise ValueError(f'De naam {key} is inmiddels in gebruik.')
        now[key] = entry
    _write(home, put); _checks[(str(home), key)] = _check_one(entry); return {'name': key, 'check': _checks[(str(home), key)], 'choose_tools': not entry['tools']}

def mcp_store_card(home, name, card):
    def put(items):
        if name in items: items[name]['card'] = card
    _write(home, put)

def mcp_disconnect(home, name):
    if name not in mcp.registry(home): raise FileNotFoundError(name)
    _write(home, lambda items: items.pop(name, None)); _checks.pop((str(home), name), None); return mcp_state(home)

def _command(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 64 or not all(isinstance(x, str) and len(x) < 2000 and '\x00' not in x for x in value): raise ValueError('Ongeldige startopdracht.')
    return value

def mcp_probe(command=None, home=None, name=None):
    entry = mcp.registry(home).get(name) if name else {'command': _command(command)}
    if not entry: raise FileNotFoundError(name)
    reply = mcp.exchange(entry, 'tools/list', {}, timeout=40); advice = (entry.get('card') or {}).get('tools') or []
    return {'tools': [{'name': t['name'], 'description': str(t.get('description') or '')[:200], 'advised': t['name'] in advice,
                       'read_only': (t.get('annotations') or {}).get('readOnlyHint') if isinstance(t.get('annotations'), dict) else None} for t in reply.get('tools') or [] if mcp.NAME.fullmatch(str(t.get('name', '')))]}

def mcp_save(home, name, tools, command=None, create=False, card=None):
    """Own local server, or another tool choice for an existing one. The server must really offer the chosen tools."""
    name = str(name or '').strip(); old = mcp.registry(home).get(name)
    if not mcp.NAME.fullmatch(name): raise ValueError('Gebruik een korte naam zonder spaties, bijvoorbeeld mijn-project.')
    if create and (old or name in library.CATALOG or name == 'vonk'): raise ValueError('Deze naam is al in gebruik. Kies een andere naam.')
    if not create and not old: raise FileNotFoundError(name)
    if not isinstance(tools, list) or len(tools) > mcp.MAX_TOOLS or not all(isinstance(t, str) and mcp.NAME.fullmatch(t) for t in tools): raise ValueError(f'Kies maximaal {mcp.MAX_TOOLS} tools.')
    entry = dict(old or {})
    if command is not None and command != entry.get('command'): entry = {'command': _command(command)}
    if card is not None: entry = mcplib.owner_card(entry, name, card)
    entry['tools'] = list(dict.fromkeys(tools)); check = _check_one(entry)
    if check['state'] == 'failed': raise ValueError(check['message'])
    if check['missing']: raise ValueError(check['message'])
    def put(items):
        if create and name in items: raise ValueError('Deze naam is inmiddels in gebruik.')
        items[name] = entry
    _write(home, put); _checks[(str(home), name)] = check; return mcp_state(home)
