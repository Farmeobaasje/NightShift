"""Code index: where things are inside a file, with line numbers (and line anchors when the run edits with anchors).

The project map only says which files exist and what they export. In a 600-line module the model then reads chunk after
chunk to find one handler. This index lists functions, classes, methods and event handlers with their line, so the model
can read exactly that range or edit it with anchors right away. Regex only: nothing is executed, nothing is parsed for real."""
import re
from pathlib import PurePosixPath
import nightshift_anchors as anchors

MIN_LINES = 60          # smaller files are cheap to read whole
PER_FILE = 40           # entries per file
CONTEXT_CHARS = 14000   # session context files shown in full, together
CONTEXT_LINES = 400     # a context file longer than this gets its index instead

JS = ('.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx', '.mts', '.cts', '.astro', '.vue', '.svelte')
KEYWORDS = {'if', 'for', 'while', 'switch', 'catch', 'return', 'function', 'else', 'do', 'try', 'with', 'super', 'constructor'}
PATTERNS = {
    'js': [
        (re.compile(r'^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\('), 'fn'),
        (re.compile(r'^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)'), 'fn'),
        (re.compile(r'^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)'), 'class'),
        (re.compile(r'^\s+(?:static\s+|async\s+|get\s+|set\s+|#)*([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{\s*$'), 'method'),
        (re.compile(r'''\.addEventListener\(\s*['"]([\w:-]+)['"]'''), 'on'),
    ],
    'py': [(re.compile(r'^\s*(?:async\s+)?def\s+(\w+)'), 'def'), (re.compile(r'^\s*class\s+(\w+)'), 'class')],
    'css': [(re.compile(r'^(@media[^{]{0,70}?)\s*\{'), 'media'), (re.compile(r'^([.#:\w\[][^{};/]{0,70}?)\s*\{'), 'rule')],
    'html': [(re.compile(r'''<(section|main|header|footer|nav|aside|form|dialog|svg|canvas|template)\b[^>]*\bid=["']([\w-]+)["']''', re.I), 'el')],
}
BLOCKS = {'fn', 'class', 'def', 'method'}

def family(rel):
    ext = PurePosixPath(rel).suffix.lower()
    if ext in JS: return 'js'
    if ext == '.py': return 'py'
    if ext in ('.css', '.scss', '.less'): return 'css'
    if ext in ('.html', '.htm'): return 'html'
    return None

def symbols(text, rel):
    """[(line, kind, name, end)] in file order; end is the line before the next block at the same or lower indentation."""
    fam = family(rel)
    if not fam: return []
    lines = text.splitlines(); out = []
    for n, line in enumerate(lines, 1):
        for rx, kind in PATTERNS[fam]:
            m = rx.search(line)
            if not m: continue
            name = m.group(m.lastindex) if kind == 'el' else m.group(1)
            if kind == 'el': name = f'<{m.group(1).lower()} id="{m.group(2)}">'
            if kind == 'method' and name in KEYWORDS or not name.strip(): continue
            out.append([n, kind, name.strip(), None, len(line) - len(line.lstrip())]); break
    for i, s in enumerate(out):
        if s[1] not in BLOCKS: continue
        nxt = next((t[0] for t in out[i + 1:] if t[1] in BLOCKS and t[4] <= s[4]), len(lines) + 1)
        end = nxt - 1
        while end > s[0] and not lines[end - 1].strip(): end -= 1
        s[3] = end
    return [tuple(s[:4]) for s in out]

def index(text, rel, anchored=False, per_file=PER_FILE):
    """Index lines for one file ('' when there is nothing worth listing)."""
    found = symbols(text, rel)
    if not found: return ''
    lines = text.splitlines(); rows = []
    blocks = [s for s in found if s[1] != 'on']; events = {}
    for line, kind, name, _ in found:
        if kind == 'on': events.setdefault(name, []).append(str(line))
    if len(blocks) > per_file:  # keep the top-level ones first; methods and css rules are the most numerous
        top = [s for s in blocks if s[1] in ('fn', 'class', 'def', 'media', 'el')]
        blocks = (top + [s for s in blocks if s not in top])[:per_file]; blocks.sort()
    for line, kind, name, end in blocks:
        at = f'{line}#{anchors.tag(lines[line - 1])}' if anchored else str(line)
        span = f'–{end}' if end and end > line else ''
        rows.append(f'    {at}{span} {kind} {name}')
    if events: rows.append('    event listeners: ' + '; '.join(f'{k} at {",".join(v[:8])}' + ('…' if len(v) > 8 else '') for k, v in list(events.items())[:10]))
    more = len([s for s in found if s[1] != 'on']) - len(blocks)
    if more > 0: rows.append(f'    … {more} more (grep for the name)')
    return '\n'.join(rows)

def file_index(base, rel, anchored=False, min_lines=MIN_LINES):
    try: text = (base / rel).read_text(encoding='utf-8', errors='replace')[:400000]
    except OSError: return ''
    if text.count('\n') + 1 < min_lines: return ''
    return index(text, rel, anchored)

def session_context(base, paths, anchored=False, budget=CONTEXT_CHARS):
    """The files a session names as context, in full (numbered) while they fit, else their index. Missing files are said."""
    parts = []; left = budget
    for rel in paths or []:
        rel = str(rel).replace('\\', '/').lstrip('/')
        p = base / rel
        if '..' in PurePosixPath(rel).parts or not p.is_file(): parts.append(f'--- {rel}: does not exist yet'); continue
        try: text = p.read_text(encoding='utf-8', errors='replace')
        except OSError: parts.append(f'--- {rel}: could not be read'); continue
        lines = text.splitlines()
        body = anchors.numbered(lines, 1, anchored) if lines else '(empty)'
        if len(lines) <= CONTEXT_LINES and len(body) + 80 <= left:
            parts.append(f'--- {rel} ({len(lines)} lines, complete; read it again only after you changed it):\n{body}'); left -= len(body) + 80
        else:
            idx = index(text, rel, anchored) or '    (no functions found)'
            parts.append(f'--- {rel} ({len(lines)} lines, too long to include; read the range you need):\n{idx}'); left -= len(idx) + 80
    return '\n'.join(parts)

def over_limit(base, paths, max_lines):
    """[(rel, lines)] of the given files that grew past max_lines."""
    out = []
    for rel in paths or []:
        try: n = (base / rel).read_text(encoding='utf-8', errors='replace').count('\n') + 1
        except OSError: continue
        if n > max_lines: out.append((rel, n))
    return out

def compact_paths(paths):
    """A long file list per folder ("src/core/: a.mjs, b.mjs"), patterns as they are; a short list stays plain."""
    paths = [str(x).replace('\\', '/').strip() for x in paths or [] if str(x).strip()]
    if len(paths) <= 8: return ', '.join(paths)
    groups = {}
    for rel in paths:
        folder, _, name = rel.rpartition('/')
        groups.setdefault(folder, []).append(name)
    return '; '.join((f'{folder}/: ' if folder else '') + ', '.join(names) for folder, names in groups.items())

def matches(rel, patterns):
    """Whether rel is one of the paths or falls under a pattern (src/core/*.mjs, src/**)."""
    import fnmatch
    rel = str(rel).replace('\\', '/').lstrip('./')
    for p in patterns or []:
        p = str(p).replace('\\', '/').lstrip('./')
        if rel == p or ('*' in p and (fnmatch.fnmatchcase(rel, p) or (p.endswith('/**') and rel.startswith(p[:-2])))): return True
    return False

