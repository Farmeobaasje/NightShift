"""Night Shift V1.0 profiles and bootstrap files (.nsboot.json).

A profile says what "working" means for a project: runtime image, dependency kind, build,
tests, server, browser/HTTP checks, services, file policy and prompt facts. The engine contains
no project-specific knowledge; presets are only starting points that a bootstrap can override.
Pure data + validation: no tkinter, no Docker, unit-testable.
"""
from __future__ import annotations
from nightshift_mcp import selection_errors
import copy, json, re
from pathlib import Path

import nightshift_sessions as sess

BOOT_VERSION = 1
SCHEMA_VERSION = 1
QA_IMAGE = 'mcr.microsoft.com/playwright:v1.64.1-noble'
PLAYWRIGHT = '1.64.1'
MODEL_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}')
IMAGE_RE = re.compile(r'[a-z0-9][a-z0-9._/:@-]{0,250}')
SERVICE_RE = re.compile(r'[a-z][a-z0-9-]{0,30}')
CHECK_ID_RE = re.compile(r'[a-z][a-z0-9_-]{0,40}')
ENV_KEY_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,80}')
DIR_RE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_./-]{0,120}')

PYTEST_OR_UNITTEST = ('if python -c "import pytest" >/dev/null 2>&1; then python -m pytest -q; '
                      'else python -m unittest discover -v; fi')
NPM_TYPECHECK_AUTO = 'auto'

# Dependency kinds. 'npm' keeps the proven V0.6 layout (node_modules in a volume at /app, candidate at /app/work).
DEPS = {
    'npm': {
        'label': 'npm (package.json + package-lock.json)', 'deps_mount': '/app', 'workdir': '/app/work',
        'manifests': ['package.json', 'package-lock.json'], 'protected': ['package.json', 'package-lock.json'],
        'env': {'CI': 'true', 'npm_config_update_notifier': 'false', 'ASTRO_TELEMETRY_DISABLED': '1', 'NEXT_TELEMETRY_DISABLED': '1'},
        'offline_env': {},
        'prepare_work': 'cp -a /deps/node_modules node_modules 2>/dev/null || true',
        'tool': 'npm',
    },
    'pip': {
        'label': 'pip (requirements*.txt of pyproject.toml)', 'deps_mount': '/deps', 'workdir': '/work',
        'manifests': ['requirements.txt', 'requirements-dev.txt', 'requirements-test.txt', 'pyproject.toml'], 'protected': [],
        'env': {'VIRTUAL_ENV': '/deps/venv', 'PATH': '/deps/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
                'PYTHONDONTWRITEBYTECODE': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'PYTHONUNBUFFERED': '1'},
        'offline_env': {'PIP_NO_INDEX': '1'},
        'install': ('set -eu; [ -x /deps/venv/bin/python ] || python -m venv /deps/venv; . /deps/venv/bin/activate; '
                    'for f in /manifest/requirements*.txt /manifest/_pyproject-requirements.txt; do if [ -f "$f" ] && grep -qvE "^[[:space:]]*(#|$)" "$f"; then pip install --no-input -r "$f"; fi; done; true'),
        'add': '. /deps/venv/bin/activate && pip install --no-input {spec}',
        'prepare_work': '', 'tool': 'pip',
    },
    'go': {
        'label': 'Go modules (go.mod)', 'deps_mount': '/deps', 'workdir': '/work',
        'manifests': ['go.mod', 'go.sum'], 'protected': [],
        'env': {'GOPATH': '/deps/go', 'GOMODCACHE': '/deps/go/pkg/mod', 'GOCACHE': '/deps/gocache', 'GOFLAGS': '-mod=mod', 'GOTOOLCHAIN': 'local'},
        'offline_env': {'GOPROXY': 'off'},
        'install': 'set -eu; cd /manifest; if [ -f go.mod ]; then go mod download; fi',
        'add': 'go get {spec}', 'prepare_work': '', 'tool': 'go',
    },
    'cargo': {
        'label': 'Cargo (Cargo.toml)', 'deps_mount': '/deps', 'workdir': '/work',
        'manifests': ['Cargo.toml', 'Cargo.lock'], 'protected': [],
        'env': {'CARGO_HOME': '/deps/cargo', 'CARGO_TARGET_DIR': '/deps/target'},
        'offline_env': {'CARGO_NET_OFFLINE': 'true'},
        'install': ('set -eu; cd /manifest; if [ -f Cargo.toml ]; then mkdir -p src; '
                    '[ -f src/main.rs ] || [ -f src/lib.rs ] || echo "fn main() {}" > src/main.rs; cargo fetch; fi'),
        'add': 'cargo add {spec}', 'prepare_work': '', 'tool': 'cargo',
    },
    'dotnet': {
        'label': '.NET (NuGet)', 'deps_mount': '/deps', 'workdir': '/work',
        'manifests': ['*.sln', '**/*.csproj', '**/*.fsproj', '**/Directory.Build.props', 'global.json', 'nuget.config', 'NuGet.config'], 'protected': [],
        'env': {'NUGET_PACKAGES': '/deps/nuget', 'DOTNET_CLI_TELEMETRY_OPTOUT': '1', 'DOTNET_NOLOGO': '1', 'DOTNET_SKIP_FIRST_TIME_EXPERIENCE': '1'},
        'offline_env': {},
        'install': ('set -eu; cd /manifest; for p in $(find . -name "*.sln" -o -name "*.csproj" -o -name "*.fsproj" | head -20); '
                    'do dotnet restore "$p"; done; true'),
        'add': 'dotnet add package {spec}', 'prepare_work': '', 'tool': 'dotnet',
    },
    'none': {
        'label': 'geen dependency-beheer', 'deps_mount': '/deps', 'workdir': '/work', 'manifests': [], 'protected': [],
        'env': {}, 'offline_env': {}, 'install': '', 'prepare_work': '', 'tool': None,
    },
}
SPEC_RE = {
    'npm': re.compile(r'(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*(?:@(?:latest|[\^~]?[0-9]+(?:\.[0-9]+){0,2}(?:-[0-9A-Za-z.]+)?))?'),
    'pip': re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}(?:\[[A-Za-z0-9,._-]{1,80}\])?(?:(?:==|>=|<=|~=|>|<|!=)[A-Za-z0-9.*+!-]{1,40})?'),
    'go': re.compile(r'[a-z0-9.-]+\.[a-z]{2,}(?:/[A-Za-z0-9._~-]+){1,8}(?:@[A-Za-z0-9._+-]{1,60})?'),
    'cargo': re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}(?:@[0-9A-Za-z.^~=*<>-]{1,40})?'),
    'dotnet': re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}(?: --version [0-9][0-9A-Za-z.*+-]{0,40})?'),
}

def deep_merge(a, b):
    """b wins; dicts merge recursively; lists and scalars are replaced."""
    if not isinstance(a, dict) or not isinstance(b, dict): return copy.deepcopy(b)
    out = copy.deepcopy(a)
    for k, v in b.items():
        out[k] = deep_merge(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else copy.deepcopy(v)
    return out

def _base(**kw):
    p = {
        'label': '', 'description': '',
        'runtime': {'image': QA_IMAGE, 'env': {}},
        'deps': {'kind': 'npm', 'preinstall': []},
        'build': None, 'typecheck': None, 'tests': [], 'server': None,
        'qa': {'mode': 'none', 'routes': ['/'], 'html_checks': True, 'crawl': True,
               'viewports': [[1440, 900, 'desktop'], [390, 844, 'mobile']]},
        'http': [], 'services': [], 'env': {},
        'files': {'dirs': None, 'exclude': [], 'protected': [], 'readonly': ['AGENTS.md']},
        'acceptance': None, 'scaffold': None,
        'prompt': {'role': 'software engineer', 'facts': []},
    }
    for k, v in kw.items():
        p[k] = deep_merge(p[k], v) if isinstance(p.get(k), dict) and isinstance(v, dict) else v
    return p

WEB_FACTS = [
    'Browser QA runs headless Chromium without a GPU (software rendering): WebGL code must catch failures and keep an HTML fallback working without uncaught errors.',
]
STATIC_FACTS = WEB_FACTS + [
    'In Vite/Astro projects files under a root assets/ folder are not served automatically: import them (e.g. `import url from "../../assets/x.glb?url"`) or use astro:assets; public/ is served as-is.',
]
PRESETS = {
    'static-site': _base(
        label='Website, statisch met build (Node: Astro, Vite, Eleventy …)',
        description='npm-project met een build die statische HTML in een outputmap zet; browser-QA op die output.',
        deps={'kind': 'npm'}, build={'command': 'npm run build', 'output': 'dist', 'require': 'index.html'},
        typecheck=NPM_TYPECHECK_AUTO,
        qa={'mode': 'static', 'routes': ['/'], 'html_checks': True, 'crawl': True},
        files={'exclude': ['dist', '.astro', '.vercel', '.netlify']},
        prompt={'role': 'website engineer', 'facts': STATIC_FACTS}),
    'static-html': _base(
        label='Website, losse HTML/CSS/JS zonder build',
        description='Statische bestanden worden direct getest; geen dependencies.',
        deps={'kind': 'none'}, build=None,
        qa={'mode': 'static', 'output': '.', 'routes': ['/'], 'html_checks': True, 'crawl': True},
        prompt={'role': 'website engineer', 'facts': WEB_FACTS}),
    'node-app': _base(
        label='Webapp met Node-server (Next.js, Express, SvelteKit, Remix …)',
        description='Build (indien aanwezig), tests, server starten, HTTP- en browsercontroles tegen de draaiende app.',
        deps={'kind': 'npm'}, build={'command': 'npm run build --if-present'}, typecheck=NPM_TYPECHECK_AUTO,
        tests=[{'id': 'test', 'command': 'npm test --if-present', 'kind': 'test', 'timeout': 900}],
        server={'start': 'npm run start', 'port': 3000, 'ready': '/', 'timeout': 120},
        qa={'mode': 'server', 'routes': ['/'], 'html_checks': True, 'crawl': True},
        files={'exclude': ['dist', '.next', 'build', '.svelte-kit', '.output', '.vercel']},
        prompt={'role': 'full-stack web engineer', 'facts': WEB_FACTS}),
    'node-lib': _base(
        label='Node/TypeScript-library of CLI',
        description='Build (indien aanwezig), typecheck en npm test.',
        deps={'kind': 'npm'}, build={'command': 'npm run build --if-present'}, typecheck=NPM_TYPECHECK_AUTO,
        tests=[{'id': 'test', 'command': 'npm test', 'kind': 'test', 'timeout': 900}],
        files={'exclude': ['dist', 'build', 'coverage']},
        prompt={'role': 'TypeScript/Node.js engineer', 'facts': []}),
    'python': _base(
        label='Python (package, CLI, scripts)',
        description='Virtuele omgeving in een volume; pytest of unittest.',
        runtime={'image': 'python:3.12-slim'}, deps={'kind': 'pip'},
        typecheck='python -m compileall -q -x "(^|/)(\\.|venv|build|dist)" .',
        tests=[{'id': 'test', 'command': PYTEST_OR_UNITTEST, 'kind': 'test', 'timeout': 900}],
        env={'PYTHONPATH': '{workdir}:{workdir}/src'},
        files={'exclude': ['build', 'dist', '.venv', 'venv', 'htmlcov', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.tox']},
        prompt={'role': 'Python engineer', 'facts': ['Local packages import from the project root and src/ (PYTHONPATH is set).']}),
    'python-web': _base(
        label='Webapp/API in Python (FastAPI, Flask, Django)',
        description='Tests, server starten, HTTP-controles (en optioneel browser) tegen de draaiende app.',
        runtime={'image': 'python:3.12-slim'}, deps={'kind': 'pip'},
        typecheck='python -m compileall -q -x "(^|/)(\\.|venv|build|dist)" .',
        tests=[{'id': 'test', 'command': PYTEST_OR_UNITTEST, 'kind': 'test', 'timeout': 900}],
        server={'start': 'python -m uvicorn main:app --host 0.0.0.0 --port 8000', 'port': 8000, 'ready': '/', 'timeout': 90},
        qa={'mode': 'server', 'routes': [], 'html_checks': False, 'crawl': False},
        env={'PYTHONPATH': '{workdir}:{workdir}/src'},
        files={'exclude': ['build', 'dist', '.venv', 'venv', 'htmlcov', '.pytest_cache', '.mypy_cache', '.ruff_cache', 'staticfiles']},
        prompt={'role': 'Python web/API engineer', 'facts': ['The server must listen on 0.0.0.0 and the configured port so the controller can test it.']}),
    'go': _base(
        label='Go (CLI, service, library)', description='go build, go vet, go test.',
        runtime={'image': 'golang:1-bookworm'}, deps={'kind': 'go'},
        build={'command': 'go build ./...'}, typecheck='go vet ./...',
        tests=[{'id': 'test', 'command': 'go test ./...', 'kind': 'test', 'timeout': 900}],
        files={'exclude': ['bin', 'vendor']}, prompt={'role': 'Go engineer', 'facts': []}),
    'rust': _base(
        label='Rust (CLI, service, library)', description='cargo build en cargo test.',
        runtime={'image': 'rust:1-bookworm'}, deps={'kind': 'cargo'},
        build={'command': 'cargo build'}, typecheck='cargo check',
        tests=[{'id': 'test', 'command': 'cargo test', 'kind': 'test', 'timeout': 1200}],
        files={'exclude': ['target']}, prompt={'role': 'Rust engineer', 'facts': []}),
    'dotnet': _base(
        label='.NET (C#/F#: console, web-API, library)', description='dotnet build en dotnet test.',
        runtime={'image': 'mcr.microsoft.com/dotnet/sdk:8.0'}, deps={'kind': 'dotnet'},
        build={'command': 'dotnet build -nologo'}, typecheck='dotnet build -nologo -clp:ErrorsOnly',
        tests=[{'id': 'test', 'command': 'dotnet test -nologo', 'kind': 'test', 'timeout': 1200}],
        env={'HOME': '/tmp/home'},
        files={'exclude': ['bin', 'obj', 'TestResults']}, prompt={'role': '.NET engineer', 'facts': []}),
    'custom': _base(
        label='Eigen profiel (alles uit de bootstrap)', description='Leeg profiel: geef image, dependencies, build, tests en controles zelf op.',
        deps={'kind': 'none'}),
}
PLUGIN_PRESETS = {}   # filled by nightshift_sdk when plugins are enabled

def all_presets():
    return {**PRESETS, **PLUGIN_PRESETS}
def preset_names():
    return list(all_presets())

def deps_info(profile):
    return DEPS.get(((profile or {}).get('deps') or {}).get('kind') or 'none', DEPS['none'])

def resolve_profile(preset='static-site', overrides=None, routes=None):
    """Preset + overrides -> complete profile. Raises ValueError when invalid."""
    presets = all_presets()
    if preset not in presets: raise ValueError(f'Onbekend profiel: {preset}')
    p = deep_merge(presets[preset], overrides or {})
    p['preset'] = preset
    if routes is not None: p['qa']['routes'] = list(routes)
    d = deps_info(p)
    p['runtime'].setdefault('deps_mount', d['deps_mount']); p['runtime'].setdefault('workdir', d['workdir'])
    errs = validate_profile(p)
    if errs: raise ValueError('Ongeldig profiel: ' + '; '.join(errs[:8]))
    return p

def starter_files(preset):
    """Minimal runnable sources for the built-in profiles. No owner input is executable."""
    if preset in ('static-html', 'static-site'):
        prefix = 'src/' if preset == 'static-site' else ''
        files = {
            prefix+'index.html': ('<!doctype html>\n<html lang="nl"><head><meta charset="utf-8">\n'
                                  '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
                                  '<title>Nieuw project</title><link rel="stylesheet" href="./style.css">\n'
                                  '<script type="module" src="./app.js"></script></head>\n'
                                  '<body><main id="app"><h1>Nieuw project</h1></main></body></html>'),
            prefix+'style.css': 'body { margin: 0; font-family: system-ui, sans-serif; }',
            prefix+'app.js': '// Startpunt voor de applicatie.',
        }
        if prefix:
            files['package.json'] = json.dumps(dict(private=True, scripts={'build':'mkdir -p dist && cp -R src/. dist/'}))
        return files
    if preset == 'node-app':
        return {
            'package.json': json.dumps(dict(private=True, scripts={'start':'node src/server.js', 'test':'node --test'})),
            'src/server.js': ('const http = require("node:http");\n'
                              'http.createServer((request, response) => {\n'
                              '  response.setHeader("Content-Type", "application/json");\n'
                              '  response.end(JSON.stringify({ready: true}));\n'
                              '}).listen(Number(process.env.PORT || 3000), "0.0.0.0");'),
        }
    if preset == 'node-lib':
        return {'package.json':json.dumps(dict(private=True, main='src/index.js', scripts={'test':'node --test'})),
                'src/index.js':'module.exports = {};'}
    if preset == 'python':
        return {'main.py':'def main():\n    pass\n\nif __name__ == "__main__":\n    main()', 'requirements.txt':'# Python dependencies'}
    if preset == 'python-web':
        return {'requirements.txt':'uvicorn==0.34.3',
                'main.py':('async def app(scope, receive, send):\n'
                           '    if scope["type"] != "http":\n        raise NotImplementedError\n'
                           '    await send({"type":"http.response.start","status":200,"headers":[(b"content-type",b"text/plain")]})\n'
                           '    await send({"type":"http.response.body","body":b"Ready"})')}
    if preset == 'go':
        return {'go.mod':'module project\n\ngo 1.21', 'main.go':'package main\n\nfunc main() {}'}
    if preset == 'rust':
        return {'Cargo.toml':'[package]\nname = "project"\nversion = "0.1.0"\nedition = "2021"', 'src/main.rs':'fn main() {}'}
    if preset == 'dotnet':
        return {'Project.csproj':'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
                'Program.cs':'System.Console.WriteLine("Ready");'}
    return {}


def starter_command(preset):
    import shlex
    files = starter_files(preset)
    if not files:
        return None
    commands = ['set -euC']
    if any(path.startswith('src/') for path in files):
        commands.append('mkdir src')
    commands.extend("printf '%s\\n' " + shlex.quote(data) + ' > ' + shlex.quote(path) for path, data in files.items())
    return ' && '.join(commands)


def _cmd_ok(c, n=4000): return isinstance(c, str) and 0 < len(c.strip()) <= n and '\x00' not in c
def _cmd_error(where, d):
    c = d.get('command') if isinstance(d, dict) else None
    return f'{where} is {len(c)} tekens lang; hoogstens 4000. Zet er alleen een minimaal begin in, de sessies maken de rest' if isinstance(c, str) and len(c.strip()) > 4000 else f'{where} ontbreekt'

def validate_profile(p):
    errs = []
    if not isinstance(p, dict): return ['profiel is geen object']
    rt = p.get('runtime') or {}
    if not isinstance(rt.get('image'), str) or not IMAGE_RE.fullmatch(rt['image']): errs.append('runtime.image ongeldig')
    for key in ('deps_mount', 'workdir'):
        v = rt.get(key)
        if v is not None and (not isinstance(v, str) or not re.fullmatch(r'/[a-z0-9_/-]{1,60}', v) or v in ('/', '/qa', '/proc', '/sys', '/dev', '/etc')): errs.append(f'runtime.{key} ongeldig')
    if (p.get('deps') or {}).get('kind') not in DEPS: errs.append('deps.kind moet een van ' + ', '.join(DEPS) + ' zijn')
    import nightshift_hints; errs += nightshift_hints.validate(p.get('hints'))
    kind = (p.get('deps') or {}).get('kind')
    for spec in (p.get('deps') or {}).get('preinstall') or []:
        if kind not in SPEC_RE or not SPEC_RE[kind].fullmatch(str(spec)): errs.append(f'deps.preinstall: ongeldige packagenaam {str(spec)[:60]}')
    b = p.get('build')
    if b is not None:
        if not isinstance(b, dict) or not _cmd_ok(b.get('command')): errs.append('build.command ontbreekt of is ongeldig')
        elif b.get('output') is not None and (not isinstance(b['output'], str) or '..' in b['output'] or b['output'].startswith('/')): errs.append('build.output moet een relatieve map zijn')
    if p.get('typecheck') is not None and not _cmd_ok(p['typecheck']): errs.append('typecheck ongeldig')
    ids = set()
    for t in p.get('tests') or []:
        if not isinstance(t, dict) or not CHECK_ID_RE.fullmatch(str(t.get('id') or '')) or not _cmd_ok(t.get('command')): errs.append('tests: elk item heeft een id (a-z0-9_-) en command nodig'); continue
        if t['id'] in ids or t['id'] in ('build', 'typecheck', 'acceptance', 'browser', 'http'): errs.append(f'tests: dubbele of gereserveerde id {t["id"]}')
        ids.add(t['id'])
        if t.get('timeout') is not None and not (isinstance(t['timeout'], int) and 10 <= t['timeout'] <= 3600): errs.append(f'tests.{t["id"]}.timeout: 10–3600 s')
    s = p.get('server')
    if s is not None:
        if not isinstance(s, dict) or not _cmd_ok(s.get('start')): errs.append('server.start ontbreekt')
        elif not isinstance(s.get('port'), int) or not 1 <= s['port'] <= 65535: errs.append('server.port ongeldig')
        elif not isinstance(s.get('ready', '/'), str) or not str(s.get('ready', '/')).startswith('/'): errs.append('server.ready moet een pad zijn')
    qa = p.get('qa') or {}
    if qa.get('mode') not in ('static', 'server', 'none'): errs.append('qa.mode moet static, server of none zijn')
    if qa.get('mode') == 'server' and not s: errs.append('qa.mode server vereist een server-blok')
    if qa.get('mode') == 'static' and not (p.get('build') and (p['build'] or {}).get('output')) and not qa.get('output'): errs.append('qa.mode static vereist build.output of qa.output')
    routes = qa.get('routes') or []
    if not isinstance(routes, list) or len(routes) > 25: errs.append('qa.routes: een lijst met maximaal 25 paden')
    else:
        wrong = [str(r)[:80] for r in routes if not isinstance(r, str) or not re.fullmatch(r'/[A-Za-z0-9/_.-]*', r) or '//' in r]
        if wrong: errs.append(f'qa.routes: "{wrong[0]}" mag niet; alleen lokale pagina-paden zoals "/" of "/over/", zonder vraagteken of domein')
    for vp in qa.get('viewports') or []:
        if not (isinstance(vp, list) and len(vp) == 3 and all(isinstance(x, int) and 200 <= x <= 4000 for x in vp[:2]) and re.fullmatch(r'[a-z0-9-]{1,20}', str(vp[2]))): errs.append('qa.viewports: [breedte, hoogte, naam]'); break
    for h in p.get('http') or []:
        if not isinstance(h, dict) or str(h.get('method', 'GET')).upper() not in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD') or not str(h.get('path', '')).startswith('/'): errs.append('http: elk item {method, path, status}'); break
    if p.get('http') and not s: errs.append('http-controles vereisen een server-blok')
    names = set()
    for sv in p.get('services') or []:
        if not isinstance(sv, dict) or not SERVICE_RE.fullmatch(str(sv.get('name') or '')) or not IMAGE_RE.fullmatch(str(sv.get('image') or '')): errs.append('services: elk item heeft name (a-z0-9-) en image nodig'); continue
        if sv['name'] in names or sv['name'] in ('app', 'qa', 'shell', 'nightshift-app'): errs.append(f'services: dubbele of gereserveerde naam {sv["name"]}')
        names.add(sv['name'])
        if sv.get('ready') is not None and not _cmd_ok(sv['ready'], 1000): errs.append(f'services.{sv["name"]}.ready ongeldig')
        if not isinstance(sv.get('env') or {}, dict) or any(not ENV_KEY_RE.fullmatch(str(k)) for k in (sv.get('env') or {})): errs.append(f'services.{sv["name"]}.env ongeldig')
    for envd in (p.get('env') or {}, rt.get('env') or {}):
        if not isinstance(envd, dict) or any(not ENV_KEY_RE.fullmatch(str(k)) or not isinstance(v, str) or len(v) > 2000 for k, v in envd.items()): errs.append('env: sleutels A-Z0-9_ en tekstwaarden'); break
    f = p.get('files') or {}
    if 'evidence_dirs' in f:
        import nightshift_evidence as proof
        try: proof.roots(f)
        except ValueError as exc: errs.append(str(exc))
    for key in ('exclude', 'protected', 'readonly'):
        if not isinstance(f.get(key) or [], list) or any(not isinstance(x, str) or '..' in x or x.startswith('/') or '\\' in x for x in f.get(key) or []): errs.append(f'files.{key}: relatieve namen')
    if f.get('dirs') is not None and (not isinstance(f['dirs'], list) or any(not isinstance(x, str) or '/' in x or x.startswith('.') for x in f['dirs'])): errs.append('files.dirs: mapnamen op het hoogste niveau')
    a = p.get('acceptance')
    if a is not None:
        if not isinstance(a, dict) or not DIR_RE.fullmatch(str(a.get('dir') or '')) or '..' in str(a.get('dir')): errs.append('acceptance.dir: relatieve map, bijv. acceptance')
        elif not _cmd_ok(a.get('command')): errs.append('acceptance.command ontbreekt (bijv. python -m pytest -q acceptance)')
    sc = p.get('scaffold')
    if sc is not None and (not isinstance(sc, dict) or not _cmd_ok(sc.get('command'))): errs.append(_cmd_error('scaffold.command', sc))
    pr = p.get('prompt') or {}
    if not isinstance(pr.get('role', ''), str) or len(pr.get('role', '')) > 80 or not isinstance(pr.get('facts') or [], list): errs.append('prompt: role (tekst) en facts (lijst)')
    return errs

def detect_preset(path):
    """Best guess for an existing project folder. Returns (preset, reason)."""
    p = Path(path)
    if not p.is_dir(): return 'static-site', 'map bestaat (nog) niet; standaard'
    def has(n): return (p / n).is_file()
    if has('package.json'):
        try: pkg = json.loads((p / 'package.json').read_text(encoding='utf-8'))
        except (OSError, ValueError): pkg = {}
        deps = set((pkg.get('dependencies') or {})) | set((pkg.get('devDependencies') or {}))
        scripts = pkg.get('scripts') or {}
        if scripts.get('start') == 'node src/server.js' and (p / 'src' / 'server.js').is_file(): return 'node-app', 'Node-server met startscript'
        if deps & {'next', 'express', '@sveltejs/kit', 'fastify', 'koa', 'nuxt', '@remix-run/node', 'hono', '@nestjs/core'}: return 'node-app', 'server-framework in package.json'
        if deps & {'astro', 'vite', '@11ty/eleventy', 'gatsby', '@docusaurus/core', 'vitepress'}: return 'static-site', 'statische site-generator in package.json'
        if scripts.get('build') and (has('index.html') or (p / 'src' / 'pages').is_dir()): return 'static-site', 'build-script met pagina’s'
        if pkg.get('bin') or pkg.get('main') or pkg.get('exports'): return 'node-lib', 'library/CLI in package.json'
        return ('static-site', 'build-script') if scripts.get('build') else ('node-lib', 'npm-project zonder build')
    if has('pyproject.toml') or has('requirements.txt') or has('setup.py'):
        text = ''
        for n in ('pyproject.toml', 'requirements.txt', 'setup.py'):
            try: text += (p / n).read_text(encoding='utf-8', errors='replace').lower()
            except OSError: pass
        return ('python-web', 'webframework in Python-dependencies') if re.search(r'\b(fastapi|flask|django|uvicorn|starlette|aiohttp)\b', text) else ('python', 'Python-project')
    if has('go.mod'): return 'go', 'go.mod'
    if has('Cargo.toml'): return 'rust', 'Cargo.toml'
    if any(p.glob('*.sln')) or any(p.glob('*.csproj')) or any(p.glob('*/*.csproj')) or any(p.glob('*.fsproj')): return 'dotnet', '.sln/.csproj'
    if has('index.html'): return 'static-html', 'index.html zonder build'
    return 'custom', 'geen herkenbaar projecttype'

# ---------- bootstrap files ----------
AGENT_DEFAULTS = {'model': '', 'num_ctx': 131072, 'actions': 40, 'auto_compact': 75, 'hours': 12, 'cycles': 0, 'think': False,
                  'allow': {'commands': True, 'network': True, 'packages': True, 'fetch': True, 'plugins': False},
                  'models': {'reviewer': '', 'escalation': '', 'escalation_after': 3, 'escalation_cycles': 2, 'vision': ''},
                  'perf': {'auto_ctx': False}}

# What a bootstrap may ask of Codex. Permission ('enabled') and the program path ('command') always come from this pc, never from a shared file.
CODEX_KEYS = {'workorder': bool, 'proactive': bool, 'workorder_max': (1, 200), 'max_runs': (1, 10)}
def codex_settings(agent):
    return {k: v for k, v in (agent.get('codex') or {}).items() if k in CODEX_KEYS}

def validate_agent(a):
    errs = []
    if not isinstance(a, dict): return ['agent is geen object']
    if a.get('model') and not MODEL_RE.fullmatch(str(a['model'])): errs.append('agent.model ongeldig')
    for key, lo, hi in (('num_ctx', 2048, 1048576), ('actions', 5, 200), ('cycles', 0, 500)):
        if a.get(key) is not None and (not isinstance(a[key], int) or not lo <= a[key] <= hi): errs.append(f'agent.{key}: {lo}–{hi}')
    if a.get('hours') is not None and (not isinstance(a['hours'], (int, float)) or not 0.1 <= a['hours'] <= 72): errs.append('agent.hours: 0,1–72')
    ac = a.get('auto_compact')
    if ac is not None and (not isinstance(ac, int) or not (ac == 0 or 30 <= ac <= 95)): errs.append('agent.auto_compact: 0 of 30–95')
    cx = a.get('codex') or {}
    if not isinstance(cx, dict): errs.append('agent.codex is geen object'); cx = {}
    for k, v in cx.items():
        rule = CODEX_KEYS.get(k)
        if k in ('enabled', 'command'): errs.append(f'agent.codex.{k}: dit stel je op deze pc in, niet in een bootstrap')
        elif rule is None: errs.append(f'agent.codex.{str(k)[:30]}: onbekend (kies uit {", ".join(CODEX_KEYS)})')
        elif rule is bool and not isinstance(v, bool): errs.append(f'agent.codex.{k} moet true of false zijn')
        elif rule is not bool and (isinstance(v, bool) or not isinstance(v, int) or not rule[0] <= v <= rule[1]): errs.append(f'agent.codex.{k}: {rule[0]}–{rule[1]}')
    pc = a.get('park_cycles')
    if pc is not None and (isinstance(pc, bool) or not isinstance(pc, int) or not 0 <= pc <= 50): errs.append('agent.park_cycles: 0–50 (0 = niet parkeren)')
    m = a.get('models') or {}
    if not isinstance(m, dict): errs.append('agent.models is geen object')
    else:
        for role in ('reviewer', 'escalation', 'vision'):
            if m.get(role) and not MODEL_RE.fullmatch(str(m[role])): errs.append(f'agent.models.{role} ongeldig')
        for key, lo, hi in (('escalation_after', 1, 50), ('escalation_cycles', 1, 50)):
            if m.get(key) is not None and (not isinstance(m[key], int) or not lo <= m[key] <= hi): errs.append(f'agent.models.{key}: {lo}–{hi}')
    if not isinstance(a.get('allow') or {}, dict): errs.append('agent.allow is geen object')
    return errs

def validate_bootstrap(d):
    errs = []
    if not isinstance(d, dict): return ['bootstrap is geen JSON-object']
    if d.get('nsboot') != BOOT_VERSION: errs.append(f'"nsboot": {BOOT_VERSION} ontbreekt (bootstrap-formaatversie)')
    if not str(d.get('name') or '').strip() or len(str(d.get('name'))) > 120: errs.append('name ontbreekt (max. 120 tekens)')
    proj = d.get('project') or {}
    if not isinstance(proj, dict): errs.append('project is geen object'); proj = {}
    preset = proj.get('preset') or 'static-site'
    if preset not in all_presets(): errs.append(f'project.preset onbekend: {preset}')
    if proj.get('source') is not None and not isinstance(proj['source'], str): errs.append('project.source moet een pad zijn')
    if not proj.get('source') and not ((d.get('profile') or {}).get('scaffold') or (all_presets().get(preset) or {}).get('scaffold')): errs.append('project.source ontbreekt (of geef profile.scaffold om vanaf nul te beginnen)')
    if 'compact_output' in d and not isinstance(d['compact_output'], bool): errs.append('compact_output moet true of false zijn')
    errs += selection_errors(d.get('mcp', {}))
    if d.get('profile') is not None and not isinstance(d['profile'], dict): errs.append('profile moet een object zijn')
    elif preset in all_presets():
        try: resolve_profile(preset, d.get('profile') or {})
        except ValueError as e: errs.append(str(e))
    if not (str(d.get('goal') or '').strip() or d.get('goal_file')): errs.append('goal of goal_file ontbreekt')
    if d.get('goal') and len(str(d['goal'])) > 60000: errs.append('goal langer dan 60.000 tekens')
    errs += validate_agent(deep_merge(AGENT_DEFAULTS, d.get('agent') or {}))
    for s in d.get('sessions') or []:
        e = sess.validate_session(s)
        if e: errs.append(f'sessie "{str((s or {}).get("name"))[:50]}": ' + '; '.join(e)[:300])
    names = set()
    for idea in d.get('ideas') or []:
        if not isinstance(idea, dict) or not str(idea.get('name') or '').strip(): errs.append('ideas: elk idee heeft een name nodig'); continue
        if idea['name'] in names: errs.append(f'ideas: dubbele naam {idea["name"]}')
        names.add(idea['name'])
        for s in idea.get('sessions') or []:
            e = sess.validate_session(s)
            if e: errs.append(f'idee "{idea["name"][:40]}", sessie "{str((s or {}).get("name"))[:40]}": ' + '; '.join(e)[:200])
        if idea.get('agent'): errs += [f'idee "{idea["name"][:40]}": {x}' for x in validate_agent(deep_merge(AGENT_DEFAULTS, idea['agent']))]
        if idea.get('profile') is not None and preset in all_presets():
            try: resolve_profile(preset, deep_merge(d.get('profile') or {}, idea['profile']))
            except ValueError as e: errs.append(f'idee "{idea["name"][:40]}": {e}')
    return errs

def load_bootstrap(path):
    """Read + validate a .nsboot.json; resolves goal_file and relative paths against the bootstrap folder."""
    path = Path(path)
    try: d = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as e: raise ValueError(f'Bootstrap niet leesbaar: {e}')
    base = path.resolve().parent
    if isinstance(d, dict) and d.get('goal_file') and not d.get('goal'):
        gf = Path(d['goal_file']); gf = gf if gf.is_absolute() else base / gf
        try: d['goal'] = gf.read_text(encoding='utf-8-sig')
        except OSError as e: raise ValueError(f'goal_file niet leesbaar: {gf} ({e})')
    if isinstance(d, dict):
        proj = d.get('project') or {}
        if proj.get('source') and not Path(proj['source']).is_absolute() and not re.match(r'^[A-Za-z]:[\\/]', proj['source']):
            proj['source'] = str((base / proj['source']).resolve())
        acc = (d.get('profile') or {}).get('acceptance') or {}
        if acc.get('source') and not Path(acc['source']).is_absolute() and not re.match(r'^[A-Za-z]:[\\/]', acc['source']):
            acc['source'] = str((base / acc['source']).resolve())
        for group in [d] + [i for i in d.get('ideas') or [] if isinstance(i, dict)]:  # reference images next to the bootstrap
            for s in group.get('sessions') or []:
                for r in (s.get('references') or []) if isinstance(s, dict) and isinstance(s.get('references'), list) else []:
                    src = r.get('source') if isinstance(r, dict) else None
                    if isinstance(src, str) and src and not Path(src).is_absolute() and not re.match(r'^[A-Za-z]:[\\/]', src): r['source'] = str((base / src).resolve())
    errs = validate_bootstrap(d)
    if errs: raise ValueError('Bootstrap ongeldig:\n- ' + '\n- '.join(errs[:20]))
    d['_path'] = str(path.resolve())
    return d

def variants(boot):
    """The base plan plus one variant per idea: [(label, bootstrap-like dict)]."""
    out = [('Basis', boot)]
    for idea in boot.get('ideas') or []:
        v = copy.deepcopy(boot); v.pop('ideas', None)
        if idea.get('goal'): v['goal'] = idea['goal']
        if idea.get('goal_append'): v['goal'] = (v.get('goal') or '') + f'\n\nIDEE / VARIANT "{idea["name"]}":\n' + idea['goal_append']
        if idea.get('sessions'): v['sessions'] = idea['sessions']
        if idea.get('agent'): v['agent'] = deep_merge(v.get('agent') or {}, idea['agent'])
        if idea.get('profile'): v['profile'] = deep_merge(v.get('profile') or {}, idea['profile'])
        v['idea'] = idea['name']
        out.append((idea['name'], v))
    return out

def run_config(boot, overrides=None, codex=None):
    """Bootstrap (or one variant) -> config.json content for a run (without run-specific paths).
    codex: the owner's Codex settings on this pc (permission and program path); the bootstrap only adds its wishes."""
    agent = deep_merge(AGENT_DEFAULTS, boot.get('agent') or {})
    if overrides: agent = deep_merge(agent, overrides)
    proj = boot.get('project') or {}
    preset = proj.get('preset') or 'static-site'
    profile = resolve_profile(preset, boot.get('profile') or {})
    allow = agent.get('allow') or {}
    sessions = []
    for s in boot.get('sessions') or []:
        s = dict(s); s.setdefault('id', sess.new_id()); sessions.append(s)
    return {
        'compact_output': boot.get('compact_output', False), 'mcp': copy.deepcopy(boot.get('mcp', {})), 'schema_version': SCHEMA_VERSION, 'bootstrap': boot.get('name'), 'bootstrap_path': boot.get('_path'), 'idea': boot.get('idea'),
        'final_check': True, 'project': proj.get('source') or '', 'preset': preset, 'profile': profile,
        'model': agent.get('model') or '', 'num_ctx': agent['num_ctx'], 'hours': agent['hours'], 'cycles': agent['cycles'], 'actions': agent['actions'],
        'auto_compact': agent['auto_compact'], 'think': bool(agent.get('think')), 'goal': boot.get('goal') or '',
        'routes': list(profile['qa'].get('routes') or []), 'sessions': sessions,
        'packages': list((profile.get('deps') or {}).get('preinstall') or []),
        'allow_commands': bool(allow.get('commands', True)), 'command_network': bool(allow.get('network', True)),
        'allow_model_packages': bool(allow.get('packages', True)), 'allow_fetch': bool(allow.get('fetch', True)), 'plugins': bool(allow.get('plugins', False)),
        'models': agent.get('models') or {}, 'perf': agent.get('perf') or {}, 'visual_review': False,
        'codex': dict(codex or {}, **codex_settings(agent), enabled=bool((codex or {}).get('enabled')) and (agent.get('models') or {}).get('escalation') == 'codex'),
        'intelligence': {'park_cycles': agent['park_cycles']} if agent.get('park_cycles') is not None else {},
    }

def export_bootstrap(cfg, name=None):
    """Settings from the UI/run config -> bootstrap dict (round-trips through run_config)."""
    prof = copy.deepcopy(cfg.get('profile') or {})
    preset = cfg.get('preset') or prof.get('preset') or 'static-site'
    base = all_presets().get(preset) or {}
    overrides = {k: v for k, v in prof.items() if k not in ('preset', 'label', 'description') and base.get(k) != v}
    if cfg.get('routes') is not None:
        overrides.setdefault('qa', copy.deepcopy(prof.get('qa') or base.get('qa') or {}))['routes'] = list(cfg['routes'])
    if cfg.get('packages'): overrides.setdefault('deps', copy.deepcopy(prof.get('deps') or base.get('deps') or {}))['preinstall'] = list(cfg['packages'])
    return {
        'compact_output': cfg.get('compact_output', False), 'mcp': copy.deepcopy(cfg.get('mcp', {})), 'nsboot': BOOT_VERSION, 'name': name or cfg.get('bootstrap') or Path(str(cfg.get('project') or 'project')).name or 'project',
        'project': {'source': cfg.get('project') or '', 'preset': preset}, 'profile': overrides, 'goal': cfg.get('goal') or '',
        'agent': {'model': cfg.get('model') or '', 'num_ctx': int(cfg.get('num_ctx') or 131072), 'actions': int(cfg.get('actions') or 40),
                  'auto_compact': int(cfg.get('auto_compact', 75) or 0), 'hours': float(cfg.get('hours') or 12), 'cycles': int(cfg.get('cycles') or 0),
                  'think': bool(cfg.get('think')),
                  'allow': {'commands': bool(cfg.get('allow_commands', True)), 'network': bool(cfg.get('command_network', True)),
                            'packages': bool(cfg.get('allow_model_packages', True)), 'fetch': bool(cfg.get('allow_fetch', True)), 'plugins': bool(cfg.get('plugins', False))},
                  'models': cfg.get('models') or {}, 'perf': cfg.get('perf') or {}, 'codex': {k: v for k, v in codex_settings(cfg).items() if k in ('workorder', 'proactive')},
                  **({'park_cycles': cfg['intelligence']['park_cycles']} if 'park_cycles' in (cfg.get('intelligence') or {}) else {})},
        'sessions': [{k: v for k, v in s.items() if k != 'id'} for s in cfg.get('sessions') or []],
        'ideas': [],
    }
