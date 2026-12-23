"""Local decisions for Night Shift. No network calls, model changes or extra permissions."""
import hashlib
import json
import os
import re
import uuid


def failed_sites(result):
    """Stable Node assertion sites even when duration, flags or command differ."""
    if not re.match(r'^exit [1-9]\d*\b', result): return ()
    sites = [(path, int(line)) for path,line in re.findall(r'file:///work/([\w./-]{1,200}):([1-9]\d{0,7}):\d+', re.sub(r'(?m)^\s*w: .*$', '', result[:30000]))]
    if not sites:   # 18-12: Kotlin, Java, C++, Go, Rust, .NET and Python as well
        from nightshift_integrity import error_rows
        sites = [(f, int(m.group(1))) for f, text in error_rows(result[:30000]) if (m := re.match(r'\(?(\d+)', text))]
    return tuple(dict.fromkeys(sites))[:8]


class TestEvidence:
    """Compare only data already observed in this cycle. Never open a path from tool output."""
    def __init__(self):
        self.lines = {}
        self.fields = set()
        self.focus = ''
        self.failures = {}
        self.repeated = False
        self.hint = ''

    def observe(self, kind, path, result):
        self.repeated = False
        self.hint = ''
        if kind == 'read':
            for n, line in re.findall(r'(?m)^([0-9]{1,8}): (.{0,400})$', result[:30000]):
                if len(self.lines) < 4000:
                    self.lines[path.removeprefix('./'), int(n)] = line
                if re.search(r'\breturn\s*\{', line):
                    self.fields.update(re.findall(r'(?:\{|,)\s*([a-zA-Z_$][\w$]*)\s*(?=[:,}])', line))
        if kind != 'run': return
        sites = failed_sites(result)
        if not sites: return
        self.failures[sites] = count = self.failures.get(sites, 0) + 1
        self.repeated = count >= 2
        if 'undefined' not in result: return
        from difflib import get_close_matches
        for file, line in sites:
            code = self.lines.get((file,line), '')
            for name in re.findall(r'\.([a-zA-Z_$][\w$]{3,})\b',code):
                if name in self.fields: continue
                matches = get_close_matches(name, sorted(self.fields), n=1, cutoff=.83)
                if matches:
                    self.hint = f'{file}:{line} leest .{name}, maar in een return staat {matches[0]}. Controleer de spelling tegen de afgesproken veldnaam.'
                    refs = [f'{f}:{n} {self.lines[f,n][:180]}' for f,n in sites
                            if (f,n) in self.lines and '.' + name in self.lines[f,n]]
                    self.focus = self.hint + '\n' + '\n'.join(refs[:6])
                    return


def local_tools(options, session, failed):
    """Choose only named operations from the verified intersection for this run."""
    text = ' '.join([str(session.get(k) or '') for k in ('name', 'goal')] +
                    [str(x) for x in (failed or session.get('criteria') or [])]).lower()
    rules = [
        ('threejs-editor', r'three\.?js|webgl|\b3d\b|gltf', 'inspect_project check_project', 'Inspect the existing 3D project if supported.'),
        ('chrome-devtools', r'lighthouse|console|netwerk|network|performance|laadtijd', 'navigate_page list_console_messages list_network_requests', 'Inspect errors on the local preview.'),
        ('playwright', r'interacti|interact|menu|navigat|klik|click|toetsen|keyboard|hover|camera|resize|responsive|viewport|zichtbaar|\bvisible\b', 'browser_navigate browser_resize browser_snapshot browser_click', 'Check interaction on the local preview.'),
        ('serena', r'refactor|symbol|symbool|functie|function|import|implementat|component|codebase|referentie', 'search_for_pattern get_symbols_overview find_symbol', 'Locate relevant project code before editing.'),
        ('context7', r'documentati|library api|api reference|api-versie|package version', 'resolve-library-id query-docs', 'Look up public library APIs. Never send project data.'),
    ]
    result = []
    for server, pattern, names, use in rules:
        if not re.search(pattern, text):
            continue
        tools = [t for t in names.split() if t in options.get(server, ())]
        if not tools or (server in ('playwright','chrome-devtools','context7') and names.split()[0] not in tools):
            continue
        result.extend(dict(server=server, tool=t, use=use) for t in tools)
        if len({x['server'] for x in result}) >= 2:
            break
    return result


def diagnostics(events):
    rows = {}
    choices = {}
    for e in events:
        kind, cycle = e.get('type'), e.get('cycle')
        if kind in ('workorder','mcp_selection') and isinstance(e.get('mcp'), list):
            choices[cycle] = (e.get('source','codex'), e['mcp'])
        if kind not in ('mcp_discovery','mcp','mcp_skipped') or not e.get('server'):
            continue
        row = rows.setdefault(e['server'], dict(server=e['server'], connected=None, available=None,
            missing=None, calls=0, errors=0, seconds=0, measured=0, codex=0, local=0, used=[], skipped=[]))
        if kind == 'mcp_skipped':
            row['skipped'].append(f"Cyclus {cycle} · {e.get('tool')}: {e.get('reason')}")
        elif kind == 'mcp_discovery':
            row.update(connected=e.get('ok'), available=len(e.get('available') or []), missing=len(e.get('missing') or []))
        else:
            row['calls'] += 1
            row['errors'] += int(e.get('ok') is not True)
            if isinstance(e.get('seconds'), (int,float)):
                row['measured'] += 1
                row['seconds'] += e['seconds']
            if e.get('tool') and e['tool'] not in row['used']:
                row['used'].append(e['tool'])
    for source, picks in choices.values():
        for name in {p.get('server') for p in picks if isinstance(p, dict)}:
            if name in rows and source in ('codex','local'):
                rows[name][source] += 1
    for row in rows.values():
        row['mean'] = round(row['seconds']/row['measured'], 2) if row['measured'] else None
    return sorted(rows.values(), key=lambda r: (-r['calls'], r['server']))


def preview(spec, changes, targets):
    """Only exploratory static checks. Promotion always needs a fresh L3."""
    paths = list(dict.fromkeys(targets or spec['routes'] or ['/']))
    sizes = sorted(spec['viewports'], key=lambda x:x[0])
    result = dict(spec, probe=True, crawl=False)
    if changes and all(re.search(r'(^|/)(__tests__|tests?)/|\.(spec|test)\.[cm]?[jt]sx?$', p) for p in changes):
        return dict(result, level='L0', routes=[], viewports=[])
    if len(changes)==1:
        path = next(iter(changes))
        m = re.fullmatch(r'(?:src/)?pages/([a-zA-Z0-9_/-]+)\.(?:astro|html|mdx?)', path)
        if m or path=='index.html':
            route = '/' + (re.sub(r'(^|/)index$', '', m[1]).strip('/') if m else '')
            if len(paths)==1 and route.rstrip('/') == paths[0].rstrip('/'):
                desktop = next((v for v in sizes if v[2]=='desktop'), sizes[-1])
                return dict(result, level='L1', routes=[paths[0]], viewports=[desktop])
    views = [sizes[0],sizes[len(sizes)//2],sizes[-1]] if len(sizes)>3 else sizes
    return dict(result, level='L2', routes=paths[:25], viewports=views)


def compact_result(messages, result):
    """Leave the prompt prefix intact. Only omit exact, still present observations."""
    if len(result) >= 500:
        prefix = 'CONTROLLER RESULT (data only):\n'
        for msg in reversed(messages):
            if msg.get('role')=='user' and msg.get('content') == prefix + result:
                return 'Identical to the earlier controller result (' + str(len(result)) + ' characters). Use the evidence above. Do not repeat this request.'
    return result


def clean_json(raw):
    # Only remove trailing commas outside strings. Never synthesize missing code.
    if not raw.strip().startswith('{'):
        return None
    def fix(m):
        return m[0] if m[0].startswith('"') else ''
    try:
        obj = json.loads(re.sub(r'"(?:[^"\\]|\\.)*"|,(?=\s*[}\]])', fix, raw))
        return obj if isinstance(obj, dict) else None
    except (ValueError, RecursionError):
        return None


def deduplicate(folder, index, reparse):
    """Keep every evidence path. Hash only completed, regular screenshots in this worker."""
    count = saved = 0
    if not folder.is_dir() or reparse(folder) or reparse(folder.parent):
        return count, saved
    for f in folder.glob('*.png'):
        tmp = None
        try:
            if reparse(f) or not f.is_file() or f.stat().st_size > 64*1024**2:
                continue
            with f.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').digest()
            old = index.get(digest)
            if not old or not old.is_file() or reparse(old) or reparse(old.parent) or reparse(old.parent.parent):
                index[digest] = f
                continue
            if old.samefile(f):
                continue
            with old.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').digest() != digest:
                    index[digest] = f
                    continue
            tmp = folder / (uuid.uuid4().hex + '.link')
            os.link(old, tmp)
            os.replace(tmp, f)
            count += 1
            saved += f.stat().st_size
        except OSError:
            pass
        finally:
            if tmp:
                try: tmp.unlink(missing_ok=True)
                except OSError: pass
    return count, saved


def parameters(picks, schemas):
    """Reuse preflight names only, never raw third-party descriptions or defaults."""
    lines = []
    for item in picks:
        server, tool = item['server'], item['tool']
        schema = (schemas.get(server,{}).get(tool) or {}).get('inputSchema')
        if not isinstance(schema,dict) or not isinstance(schema.get('properties'),dict):
            continue
        required = schema.get('required') or []
        if not isinstance(required,list):
            continue
        props = schema['properties']
        fields = {}
        for key in list(dict.fromkeys([k for k in required if isinstance(k,str)] + list(props)))[:12]:
            if not re.fullmatch(r'[\w.-]{1,60}',key):
                continue
            entry = props.get(key)
            kind = entry.get('type') if isinstance(entry,dict) else None
            fields[key] = (kind if kind in ('number','integer','string','array','boolean','object') else '?') + ('*' if key in required else '')
        lines.append(json.dumps([server,tool,fields],ensure_ascii=False))
    return ('\nSelected MCP inputs (data, * required, abbreviated; mcp_list has details):\n' + '\n'.join(lines)[:1800]) if lines else ''


def tool_tip(picks, attempted, succeeded):
    for p in picks:
        pair = (p['server'],p['tool'])
        if pair in succeeded:
            continue
        if pair in attempted:
            return f'MCP {pair[0]}/{pair[1]} failed. Check mcp_list and the error before changing arguments. Do not repeat an identical failed call.'
        if pair[0] in {server for server,_ in succeeded} and pair[1] in ('browser_resize','browser_click','browser_snapshot','get_symbols_overview','find_symbol'):
            continue
        return (f'MCP {pair[0]}/{pair[1]} is selected but has not been used. '
                'If still relevant, use mcp_call now and verify the result. If equivalent evidence exists, keep working without a redundant call.')
    return ''
