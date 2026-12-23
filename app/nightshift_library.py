"""Install pinned vendor releases in the local Night Shift library."""
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from nightshift_mcp import exchange

CATALOG = {
    'kindly': ('Kindly · zoeken en lezen', 'Zoek met een provider en ontvang de inhoud van de gevonden pagina’s.', '0.1.9',
               None, None, ['web_search']),
    'playwright': ('Playwright · website bedienen', 'Open, lees en bedien een website in een eigen browsersessie.', '0.0.86', None, None,
                   ['browser_navigate','browser_snapshot','browser_click','browser_type','browser_press_key','browser_fill_form']),
    'fetch': ('Fetch · webpagina lezen', 'Lees de tekst van een webpagina via de URL.', '2026.12.5', None, None, ['fetch']),
    'rtk': ('RTK · Rust Token Killer', 'Filter herhalingen uit logtekst.', '1.3.0',
            'https://github.com/rtk-ai/rtk/releases/download/v1.3.0/rtk-x86_64-pc-windows-msvc.zip',
            '350863b6a2ad31f6a359b4ce63a644e3fe859be6fd070dd0ea971b2bd4c0b971',
            ['compact_log']),
    'caveman': ('Caveman · geheugen', 'Bewaar projectnotities en zoek ze later terug.', '5.1.0',
                'https://github.com/JuliusBrussee/caveman/releases/download/bin-v5.1.0/cavemem_win32_amd64',
                '8c00de1ed9963c30fc8378a32dd92426810bbfdf3a415008a92311c2c013157e',
                ['cavemem_remember', 'cavemem_recall']),
    'context7': ('Context7 · actuele documentatie', 'Zoek de documentatie van een JavaScript- of Python-pakket op, voor de juiste versie.', '4.9.9', None, None, ['resolve-library-id', 'query-docs']),
    'chrome-devtools': ('Chrome DevTools · snelheid en fouten', 'Meet laadtijd, netwerk, console en Lighthouse-scores van de gebouwde pagina in Chrome.', '1.16.0', None, None,
                        ['new_page', 'navigate_page', 'resize_page', 'performance_start_trace', 'performance_stop_trace', 'performance_analyze_insight',
                         'lighthouse_audit', 'list_network_requests', 'list_console_messages', 'evaluate_script']),
    'serena': ('Serena · code begrijpen', 'Vind functies en klassen en elke plek waar ze worden gebruikt, zonder hele bestanden te lezen.', '2.1.0', None, None,
               ['get_symbols_overview', 'find_symbol', 'find_referencing_symbols', 'find_implementations', 'find_declaration', 'search_for_pattern', 'get_diagnostics_for_file']),
    'github': ('GitHub · alleen lezen', 'Zoek in openbare code en lees bestanden, issues en pull requests. Deze server kan niets wijzigen.', '2.3.0',
               'https://github.com/github/github-mcp-server/releases/download/v2.3.0/github-mcp-server_Windows_x86_64.zip',
               '15b658171f82622975f9d72037c7ad1ce8a5124cd1d516925c19c908a5b646d8',
               ['search_code', 'get_file_contents', 'search_repositories', 'issue_read', 'list_issues', 'pull_request_read', 'list_commits']),
    # 16-12 owner: REA also as MCP server, with ALL its tools ("nee alle tools"). It uses the REA that Analyse-engine installed and
    # checked (no download); the version shown is the active one. The list below is only the connection test.
    'rea': ('REA · programma’s onderzoeken', 'Onderzoek programma’s, apps en bestanden zonder broncode: functies, pseudocode, strings, imports en bewijs. Alle REA-tools.', 'actief',
            None, None, ['inspect_artifact', 'open_binary', 'binary_overview', 'procedure_pseudo_code', 'search_guidance']),
}

# Until Codex (or the owner) files a server, these cards say what it is for. Both the screen and the work order use them.
CARDS = {
    'kindly': dict(phase='research', does='Zoekt op het web en leest de gevonden pagina’s.', use_when='Een feit, API of versie ontbreekt in het project en er is geen exact adres bekend.', avoid='Dingen die al in het project of de werkorder staan.'),
    'fetch': dict(phase='research', does='Leest één webpagina als tekst.', use_when='Het exacte webadres is bekend.', avoid='Zoeken zonder adres, of de eigen site openen.'),
    'playwright': dict(phase='browser', does='Opent en bedient de gebouwde pagina in een browser.', use_when='Klikken, formulieren, menu’s of toetsenbordbediening moeten echt worden geprobeerd.', avoid='Schermafbeeldingen, die maakt Night Shift al zelf.'),
    'rtk': dict(phase='logs', does='Maakt een lang logboek korter door herhaling weg te halen.', use_when='Een bouw- of testlog is te lang om te lezen.', avoid='Korte logs of gewone bestanden.'),
    'caveman': dict(phase='memory', does='Bewaart projectnotities en vindt ze terug.', use_when='Een besluit moet een latere sessie halen.', avoid='Tijdelijke details van deze cyclus.'),
    'vonk': dict(phase='data', does='Geeft de projectbrief van de voorbeeldapp Vonk.', use_when='Er wordt aan Vonk gewerkt.', avoid='Elk ander project.'),
    'context7': dict(phase='research', does='Haalt actuele documentatie en voorbeelden van een pakket op.', use_when='Code gebruikt een pakket zoals Three.js, Vite, React of GSAP en de juiste API of versie is onzeker.', avoid='Vragen over de eigen code of over onderwerpen zonder softwarepakket.'),
    'chrome-devtools': dict(phase='performance', does='Meet laadtijd, netwerkverkeer, consolefouten en Lighthouse-scores in Chrome.', use_when='De pagina is traag, een laadtijd of score is een eis, of een consolefout is onverklaard.', avoid='Gewone stijl- of tekstwijzigingen, en klikken testen.'),
    'serena': dict(phase='code', does='Vindt functies en klassen en alle plekken waar ze worden gebruikt.', use_when='Een wijziging raakt code die op meerdere plekken wordt gebruikt, of een groot project moet worden begrepen.', avoid='Kleine projecten, of alleen HTML, CSS en tekst.'),
    'rea': dict(phase='code', does='Onderzoekt gecompileerde programma’s, apps en bestanden: functies, pseudocode, strings, imports, met bewijs.', use_when='Het project moet een bestaand programma, ROM, app of bestandsformaat begrijpen waarvan geen broncode is.', avoid='Gewone eigen broncode lezen; die staat al in het project.'),
    'github': dict(phase='repo', does='Zoekt en leest code, issues en pull requests op GitHub.', use_when='Het antwoord staat in een bepaald GitHub-project, een issue of een voorbeeld daar.', avoid='Iets wijzigen of publiceren, dat kan niet.'),
}

# What a server needs besides its files. `secrets` are names of Windows variables; the values are never stored or shown.
SETUP = {
    'context7': dict(npm='@upstash/context7-mcp', secrets=['CONTEXT7_API_KEY'], note='Stuurt de zoekvraag naar context7.com. Werkt zonder sleutel, met een lagere limiet.'),
    'chrome-devtools': dict(npm='chrome-devtools-mcp', secrets=[], chrome=True, note='Start een aparte, onzichtbare Chrome. Gebruiksstatistieken van Google staan uit.',
                            args=['--headless', '--isolated', '--no-usage-statistics', '--no-performance-crux', '--no-file-navigations', '--filesystemRoot', '{work}']),
    'serena': dict(pypi='serena-agent', source=['proxy-tools'], script='serena', secrets=[], note='Leest het project van de run, schrijft er niets in. Haalt per run eenmalig ±26 MB aan taalondersteuning op.',
                   args=['start-mcp-server', '--project', '{project}', '--context', 'agent'], env={'SERENA_HOME': '{work}'},
                   files={'serena_config.yml': 'language_backend: LSP\nagent_interface: tools\ngui_log_window: false\nweb_dashboard: false\nweb_dashboard_open_on_launch: false\n'
                          'fixed_tools: [get_symbols_overview, find_symbol, find_referencing_symbols, find_implementations, find_declaration, search_for_pattern, get_diagnostics_for_file]\n'
                          'project_serena_folder_location: "{work}/project-index"\nprojects: []\n'}),
    'rea': dict(secrets=[], note='Gebruikt de REA van Analyse-engine. Alle tools, ook starten en debuggen; dat draait op deze pc. Paden alleen binnen de projectmap van de run.'),
    'github': dict(secrets=['GITHUB_PERSONAL_ACCESS_TOKEN'], required=['GITHUB_PERSONAL_ACCESS_TOKEN'], note='Heeft een GitHub-token nodig. Maak er een die alleen mag lezen.'),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def install(home, key):
    if os.name != 'nt' or platform.machine().lower() not in ('amd64','x86_64'):
        raise ValueError('Dit bibliotheekpakket vereist Windows x64.')
    title, _, version, url, checksum, selected = CATALOG[key]
    folder = Path(home)/'library'/key/version
    folder.mkdir(parents=True, exist_ok=True)
    if SETUP.get(key, {}).get('npm') or SETUP.get(key, {}).get('pypi'):
        s = SETUP[key]
        kind = 'npm' if 'npm' in s else 'pypi'
        entry = install_package(folder, kind, s[kind], version, s.get('args') or [], s.get('env') or {}, s['secrets'], s.get('source') or (), s.get('script'))
        entry.update(tools=list(selected), package=key, **({'files': s['files']} if 'files' in s else {}))
        return verified(entry, selected, title)
    if key == 'rea':
        return install_rea(home, selected, title)
    if key in ('fetch', 'playwright', 'kindly'):
        return install_web(folder, key, version, selected)
    artifact = folder/Path(url).name
    data = artifact.read_bytes() if artifact.exists() else b''
    if digest(data) != checksum:
        with urllib.request.urlopen(url, timeout=45) as response:
            data = response.read(64*1024*1024 + 1)
        if digest(data) != checksum:
            raise ValueError(f'Controle van de download voor {title} mislukt.')
        write_atomic(artifact, data)
    if key == 'rtk':
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            member = next(m for m in archive.infolist() if Path(m.filename).name.lower() == 'rtk.exe')
            exe = folder/'rtk.exe'
            payload = archive.read(member)
            if not exe.exists() or digest(exe.read_bytes()) != digest(payload):
                write_atomic(exe, payload)
        python = Path(sys.executable)
        if python.name.lower() == 'pythonw.exe':
            python = python.with_name('python.exe')
        command = [str(python), str(Path(__file__).with_name('rtk_mcp_server.py').resolve()), str(exe)]
    elif key == 'github':
        exe = folder/'github-mcp-server.exe'
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            payload = archive.read('github-mcp-server.exe')
        if not exe.exists() or digest(exe.read_bytes()) != digest(payload):
            write_atomic(exe, payload)
        return verified(dict(command=[str(exe), 'stdio', '--read-only', '--toolsets', 'repos,issues,pull_requests'], tools=list(selected), package=key, version=version,
                             secrets=list(SETUP[key]['secrets'])), selected, title)
    else:
        exe = folder/'cavemem.exe'
        if not exe.exists() or digest(exe.read_bytes()) != checksum:
            write_atomic(exe, data)
        command = [str(exe)]
    entry = dict(command=command, tools=list(selected), package=key, version=version)
    names = {t['name'] for t in exchange(entry,'tools/list',{})['tools']}
    if not set(selected) <= names:
        raise ValueError(f'{title} biedt de verwachte tools niet aan.')
    return entry


def install_rea(home, selected, title):
    """The active, checked REA of Analyse-engine as MCP server; every tool it offers is allowed (owner, 16-12)."""
    import nightshift_mcp as mcp, nightshift_rea as rea
    data = rea._load(home); version = data.get('active')
    # cwd: outside a run the connection test gets a trial folder next to REA; in a run NightShift gives it mcp-work/rea.
    entry = dict(command=rea.command(home) + ['mcp'], cwd=str(rea.root(home) / version), secrets=[], package='rea', version=version,
                 env=dict(rea.provider_env(home), REA_LOG_LEVEL='warn', HOME='{work}'))
    names = [t['name'] for t in exchange(entry, 'tools/list', {}, timeout=120)['tools'] if mcp.NAME.fullmatch(str(t.get('name', '')))]
    if not set(selected) <= set(names): raise ValueError(f'{title} biedt de verwachte tools niet aan.')
    entry['tools'] = names
    return entry


def verified(entry, selected, title):
    names = {t['name'] for t in exchange(entry, 'tools/list', {}, timeout=60)['tools']}
    if not set(selected) <= names:
        raise ValueError(f'{title} biedt de verwachte tools niet aan.')
    return entry


def npm_tools():
    node = shutil.which('node.exe')
    npm = shutil.which('npm.cmd')
    if not node or not npm:
        raise ValueError('Installeer Node.js 20 of hoger inclusief npm en start de service opnieuw.')
    npm_cli = Path(npm).parent/'node_modules/npm/bin/npm-cli.js'
    if not npm_cli.is_file():
        raise ValueError('De npm-cli.js van de lokale Node-installatie ontbreekt.')
    return node, str(npm_cli)


def install_package(folder, kind, name, version, args, env, secrets, source=(), script=None):
    """One exact version from npm or PyPI in its own folder. Install scripts and source builds stay off (`source`: vetted exceptions)."""
    folder.mkdir(parents=True, exist_ok=True)
    if kind == 'npm':
        node, npm_cli = npm_tools()
        setup_command([node, npm_cli, 'install', '--no-audit', '--no-fund', '--ignore-scripts', '--registry', 'https://registry.npmjs.org/',
                       '--prefix', str(folder), f'{name}@{version}'], folder)
        root = (folder/'node_modules'/name).resolve()
        bins = json.loads((root/'package.json').read_text(encoding='utf-8')).get('bin') or {}
        short = name.split('/')[-1]
        target = bins if isinstance(bins, str) else bins.get(short) or next(iter(bins.values()), None)
        main = (root/target).resolve() if target else None
        if not main or not main.is_relative_to(root) or not main.is_file():
            raise ValueError('Dit pakket bevat geen programma om te starten.')
        command = [node, str(main)]
    else:
        python = Path(sys.executable)
        if python.name.lower() == 'pythonw.exe':
            python = python.with_name('python.exe')
        if not (folder/'venv/Scripts/python.exe').is_file():
            setup_command([str(python), '-m', 'venv', str(folder/'venv')], folder)
        runtime = str(folder/'venv/Scripts/python.exe')
        setup_command([runtime, '-m', 'pip', '--disable-pip-version-check', '--no-input', 'install', '--index-url', 'https://pypi.org/simple', '--only-binary', ':all:']
                      + [x for s in source for x in ('--no-binary', s)] + [f'{name}=={version}'], folder)
        found = json.loads(subprocess.check_output([runtime, '-I', '-c', 'import json,sys;from importlib.metadata import distribution as d;'
                           'print(json.dumps([e.name for e in d(sys.argv[1]).entry_points if e.group=="console_scripts"]))', name],
                           text=True, timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)))
        pick = script or (name if name in found else next(iter(found), None))
        exe = folder/'venv/Scripts'/f'{pick}.exe'
        if pick not in found or not exe.is_file():
            raise ValueError('Dit pakket bevat geen programma om te starten.')
        command = [str(exe)]
    return dict(command=command + list(args), tools=[], version=version, cwd=str(folder), env=dict(env), secrets=list(secrets), source=dict(kind=kind, name=name, version=version))


def write_atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def setup_command(args, folder):
    run = subprocess.run(args, cwd=folder, capture_output=True, timeout=360,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if run.returncode:
        reason = (run.stderr or run.stdout).decode('utf-8', 'replace').strip()
        raise ValueError('Installeren mislukt. ' + reason[-450:])


def install_web(folder, key, version, selected):
    if key == 'kindly':
        uv = shutil.which('uv.exe')
        if not uv:
            setup_command([sys.executable, '-m', 'venv', str(folder/'installer')], folder)
            installer = folder/'installer/Scripts'
            setup_command([str(installer/'python.exe'), '-m', 'pip', 'install', 'uv==0.9.9'],folder)
            uv = str(installer/'uv.exe')
        setup_command([uv, 'venv', '--allow-existing', '--python', '3.13', '--managed-python', str(folder/'venv')], folder)
        runtime = folder/'venv/Scripts/python.exe'
        source = 'https://github.com/Shelpuk-AI-Technology-Consulting/kindly-web-search-mcp-server/archive/4ba9adc6578f4469cade7d1de60085730bac64e2.zip'
        setup_command([uv,'pip','install','--python',str(runtime),source], folder)
        command = [str(folder/'venv/Scripts/mcp-web-search.exe')]
    elif key == 'fetch':
        python = Path(sys.executable)
        if python.name.lower() == 'pythonw.exe':
            python = python.with_name('python.exe')
        env = folder/'venv'
        setup_command([str(python), '-m', 'venv', str(env)], folder)
        runtime = str(env/'Scripts'/'python.exe')
        setup_command([runtime, '-m', 'pip', '--disable-pip-version-check', 'install',
                       'mcp-server-fetch==' + version], folder)
        command = [runtime, '-m', 'mcp_server_fetch']
    else:
        node = shutil.which('node.exe')
        npm = shutil.which('npm.cmd')
        if not node or not npm:
            raise ValueError('Installeer Node.js 20 of hoger inclusief npm en heropen de launcher.')
        npm_cli = Path(npm).parent/'node_modules/npm/bin/npm-cli.js'
        if not npm_cli.is_file():
            raise ValueError('De npm-cli.js van de lokale Node-installatie ontbreekt.')
        setup_command([node, str(npm_cli), 'install', '--no-audit', '--no-fund', '--ignore-scripts',
                       '--prefix', str(folder), '@playwright/mcp@' + version], folder)
        command = [node, str(folder/'node_modules/@playwright/mcp/cli.js'), '--isolated', '--headless']
        if any((Path(os.environ[root])/'Microsoft/Edge/Application/msedge.exe').is_file()
               for root in ('ProgramFiles(x86)','ProgramFiles','LOCALAPPDATA') if root in os.environ):
            command += ['--browser', 'msedge']
        else:
            setup_command([node, str(folder/'node_modules/playwright/cli.js'), 'install', 'chromium'],folder)
            browser_path = subprocess.check_output(
                [node, '-p', "require('playwright').chromium.executablePath()"], cwd=folder,
                text=True, timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).strip()
            command += ['--executable-path', browser_path]
    entry = dict(command=command, tools=list(selected), package=key, version=version, cwd=str(folder))
    names = {t['name'] for t in exchange(entry, 'tools/list', {}, timeout=30)['tools']}
    if not set(selected) <= names:
        raise ValueError('De geïnstalleerde server biedt de verwachte tools niet aan.')
    return entry
