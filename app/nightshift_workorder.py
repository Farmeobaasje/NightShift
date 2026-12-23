"""Codex work order per cycle: Codex (read-only) chooses the files, line ranges and concrete steps; the controller copies the
real lines from disk (never Codex's own rendering of the code) and the local model starts editing instead of exploring."""
from __future__ import annotations
import nightshift_anchors as anchors
import json, re
from pathlib import Path, PurePosixPath

MAX_FILES = 8
MAX_RANGES = 6
LIMIT = 20000
SKIP = {'.git', 'node_modules', 'dist', '.astro', '.cache', '.next', '.svelte-kit', '.output', '.venv', 'venv', '__pycache__', 'coverage', 'build'}

RULES = '''You prepare the next work cycle for "Night Shift", a small local coding model that edits this project. You do not edit files: the local model writes ALL code, you do the thinking.
It is a small model that cannot find things out well, so hand it RICH DATA instead of general advice. Explore the project as needed (read files, grep, list), then answer with ONE JSON object in a ```json fence and nothing after it:
{"summary": "one or two sentences: what is wrong or missing now and the approach",
 "files": [{"path": "relative/path", "ranges": [[first_line, last_line]], "why": "what in these lines matters"}],
 "steps": [{"file": "relative/path", "where": "exact place: line numbers, selector, function or 'end of file'", "change": "concrete change to make", "data": ["facts the model needs for this step"], "code": "signatures or key lines (optional)", "test": "existing test file that checks this step (optional)", "after": [1]}],
 "facts": ["root cause and facts that hold for every step"],
 "pitfalls": ["what went or can go wrong here, and how to see it"],
 "verify": ["how to check the result, e.g. npm run build, a selector that must exist, what the screenshot must show"]}
Rules:
- files: at most 8, only what the model needs to read for these steps; use tight line ranges (whole small files are fine, never a whole large file). Use paths that exist; a file that must be created goes only in steps.
- steps are MICROTASKS: NightShift runs them one at a time, checks each change (diff guard, review, the step's "test") and rolls back only that step when it fails. Make each step one small change in ONE file; give "test" when an existing test file checks it, and "after" (step numbers) when it needs an earlier step.
- steps: 2 to 8, in order, concrete enough to execute without further exploring. Prefer edit/append over rewriting whole files. Name exact class names, ids and functions.
- The OWNER GOAL is leading. Do only the part that belongs to the CURRENT SESSION, but never instruct the model to keep, restore or add something the owner goal removes, replaces or forbids.
- Screenshots of the current page may be attached. Look at them yourself before you plan. A failing verdict can be wrong: when the images contradict it, say so in "summary" and plan what really improves the page.
- When the work is visual, plan like a senior designer: composition, hierarchy, spacing, type scale, contrast and finish, with concrete values (px, colours, easing). Fix MEASURED DESIGN DEFECTS first; they are exact.
- Work on the CURRENT SESSION and its failing criteria only. Respect the owner's facts; never invent content.
- Completed sessions are closed. Fix code from an earlier session only when a failing criterion of THIS session needs it; then make it the last step, start its "change" with "(earlier session, needed because …)", and keep it to the smallest change. Step 1 is always work of the current session goal.
- "data": 2 to 8 short facts per step that you looked up: exact names, types, signatures of what is called and who calls it, units, sizes, order of calls, threads and lifecycle, error values, the exact expectation of the test that checks it, the compiler message this step solves.
- "code": only what is easy to get wrong: declarations, signatures, an API call in the right form, a tricky condition. At most 25 lines per step and never a complete file or function body: writing those is the local model's work.
- "facts": 2 to 8 facts, the root cause first, with file and line. "pitfalls": 1 to 5 concrete ones.
- Line numbers must be the real current line numbers of the files on disk.'''
BRIEF_LIMIT = 11000   # characters for facts, data and code of all steps together, next to the copied source lines


def details(step, limit=2600):
    """The looked-up data and key lines of one step, as the local model sees them."""
    data = step.get('data'); data = data if isinstance(data, list) else [data] if data else []
    rows = [f'- {" ".join(str(x).split())[:400]}' for x in data[:8] if str(x).strip()]
    code = '\n'.join(str(step.get('code') or '').strip('\n').splitlines()[:40]).rstrip()
    out = '\n'.join(rows) + (('\n' if rows else '') + 'Key lines (write the rest yourself):\n' + code if code else '')
    return out[:limit]


def _works(a):
    if not a.get('fits'): return ''
    return '; works with: ' + ', '.join(f'"{f["model"]}" (' + ('trained for this model' if f['relation'] == 'trained' else 'its layers fit, but this model was trained further: effect on quality unknown') + (', load test passed' if f.get('check') == 'ok' else '') + ')' for f in a['fits'])

def adapter_fits(label, model, adapters):
    """May this LoRA run on this model? Without measured pairs only the main model counts."""
    a = next((x for x in adapters or [] if x['label'] == label), None)
    return bool(a) and any(f['model'] == (model or 'main') for f in a.get('fits') or [{'model': 'main'}])

def adapter_text(adapters):
    """The local model's LoRA adapters, for Codex to choose from (label, what it is good at, where it comes from)."""
    if not adapters: return ''
    def about(a):
        c = a.get('card') or {}
        return (f'[{c.get("category") or "no category"}] {c["does"]} Use when: {c["use_when"]}' + (f' Not for: {c["avoid"]}' if c.get('avoid') else '') + f' Keywords: {a.get("good_at") or "-"}' if c.get('does') and c.get('use_when')
                else f'good at {a.get("good_at") or "unknown"}')
    rows = [f'- "{a["label"]}": {about(a)}; source {a.get("source") or "?"}' + (f'; changes {", ".join(a["targets"])}' if a.get('targets') else '') + _works(a) for a in adapters]
    return ('LOCAL MODEL ADAPTERS (LoRA; at most one is active per cycle, and only on a model listed under "works with"):\n' + '\n'.join(rows) +
            '\nAdd to your JSON: "adapter": {"name": "<one label above, or base>", "why": "one sentence"} — the adapter that best fits THIS cycle\'s steps '
            '(e.g. agent/tool use vs. frontend code vs. writing) and that works with the model you choose. Use "base" when none fits, or when the effect on the chosen model is unknown and you see no clear benefit. Night Shift routes this cycle\'s model requests to it.')


def model_text(models, main='', main_ok=True):
    """Larger specialist models on this PC, next to the LoRA adapters of the main model."""
    if not models: return ''
    def measured(m):
        got = m.get('measured') or {}
        if not got: return ' (not qualified yet)'
        return ' (measured: ' + ', '.join(f'{k.replace("_", " ")} {"yes" if v else "NO"}' for k, v in got.items()) + ')'
    rows = [f'- "{m["name"]}": {m.get("good_at") or "general"}' + ('' if m.get('vision') else ' (cannot see images)') + measured(m) for m in models]
    if not main_ok:
        return ('LOCAL MODELS (one is active per cycle):\n' + '\n'.join(rows) + f'\nThe owner switched the main model "{main}" off: never choose it. Add to your JSON: "model": {{"name": "<one name above>", "task": "3d | app | architecture | other", "why": "one sentence"}}. '
                'Pick the model that fits THIS cycle\'s steps best, also when they are ordinary HTML, CSS or text.')
    return (f'LOCAL MODELS (one is active per cycle; main model: "{main}"):\n' + '\n'.join(rows) + '\nAdd to your JSON: "model": {"name": "<one name above, or main>", "task": "3d | app | architecture | other", "why": "one sentence"}. Owner\'s rule: '
            'Three.js, GLSL, WebGL, shaders and procedural geometry go to the 3D coder; application work to the main model with its Codex-adapted LoRA; architecture to the main model. '
            'You may combine a specialist with an adapter, but only when that adapter lists the specialist under "works with". Choose for THIS cycle\'s steps: use "main" when they are mostly ordinary HTML, CSS or text.')


def mcp_text(mcp, preview='', cards=None):
    """Tools the owner allowed for this run. Codex decides which of them this cycle really needs, from the card of each server."""
    if not mcp: return ''
    from nightshift_library import CARDS
    def row(server, tools):
        c = (cards or {}).get(server) or CARDS.get(server) or {}
        text = ' '.join(x for x in (c.get('does'), f'Use when: {c["use_when"]}' if c.get('use_when') else '', f'Not for: {c["avoid"]}' if c.get('avoid') else '') if x)
        return f'- "{server}": ' + (f'{text} Tools: ' if text else '') + ', '.join(tools)
    return ('MCP TOOLS (allowed by the owner for this run):\n' + '\n'.join(row(s, t) for s, t in mcp.items()) +
            (f'\nThe browser tools can only open the preview of this project: {preview} (add the route); no other address or port works.' if preview else '') +
            '\nAdd to your JSON: "mcp": [{"server": "<name above>", "tool": "<tool>", "use": "what to do with it in this cycle, with the concrete arguments, e.g. the exact search question or URL"}] — at most 4, or [] when this cycle needs none. '
            'A server the run goal names (such as rea in a REA project) stays open for the model in every cycle; still list it with concrete arguments when a step needs it, so NightShift calls it first. '
            'Choose only tools needed for a concrete step now. Never repeat a check already covered by QA. For each browser task select all necessary actions, including observation or resizing when needed and allowed. Do not promise unavailable actions. Other tools are blocked.')


def pick_mcp(order, mcp):
    """[{server, tool, use}] chosen by Codex from the allowed tools, or None when Codex did not choose."""
    v = order.get('mcp') if isinstance(order, dict) else None
    if not isinstance(v, list) or len(v) > 4: return None
    out = []; seen = set()
    for x in v:
        if not isinstance(x, dict): return None
        server, tool = x.get('server'), x.get('tool')
        if not isinstance(server, str) or not isinstance(tool, str) or tool not in (mcp or {}).get(server, ()): return None
        if (server, tool) not in seen:
            out.append(dict(server=server, tool=tool, use=str(x.get('use') or x.get('why') or '')[:500]))
            seen.add((server, tool))
    return out


def missing_choices(order, adapters, models, mcp, main_ok=True):
    """Which of the choices that belong to Codex it did not (validly) make."""
    model = pick_model(order, models, main_ok)[0]; label, _why, note = pick_adapter(order, adapters); out = []
    if models and model is None: out.append('model')
    if adapters and not label and note != 'base' and model in (None, 'main'): out.append('adapter')
    if mcp and pick_mcp(order, mcp) is None: out.append('mcp')
    return out


def choice_prompt(session, order, adapters, models, main, mcp, missing, preview='', main_ok=True, cards=None):
    """Short second question: only the choices, for the steps Codex already wrote."""
    steps = '\n'.join(f'- {str(s.get("file", ""))[:120]}: {str(s.get("change", ""))[:300]}' for s in (order.get('steps') or [])[:4] if isinstance(s, dict)) or '- (no steps)'
    parts = [f'You wrote a work order for the local model but did not make a valid choice for: {", ".join(missing)}. Do not explore the project. Answer with ONE JSON object in a ```json fence with exactly these keys: {", ".join(missing)}.',
             f'SESSION: {session.get("name", "")}', 'STEPS:', steps]
    if 'model' in missing: parts.append(model_text(models, main, main_ok))
    if 'adapter' in missing: parts.append(adapter_text(adapters))
    if 'mcp' in missing:
        parts.append('Goal: ' + str(session.get('goal') or '')[:450])
        parts.append(mcp_text(mcp, preview, {s: {'does': str(((cards or {}).get(s) or {}).get('does') or s)[:100]} for s in mcp}))
    return '\n\n'.join(parts)


def pick_model(order, models, main_ok=True):
    """(name | 'main' | None, why, note): None means Codex made no usable choice and the table decides."""
    m = order.get('model') if isinstance(order, dict) else None
    if isinstance(m, str): m = {'name': m}
    if not isinstance(m, dict) or not m.get('name'): return None, '', ''
    name = str(m['name']).strip().strip('"'); why = str(m.get('why') or '')[:300]
    if name.lower() in ('main', 'base', 'hoofdmodel', 'none'): return ('main', why, '') if main_ok else (None, why, 'het hoofdmodel staat uit')
    hit = next((x['name'] for x in models or [] if x['name'].lower() == name.lower()), None)
    return (hit, why, '') if hit else (None, why, f'unknown model "{name[:120]}" ignored')


def pick_adapter(order, adapters):
    """(label or None, why, note) from Codex's choice; unknown names are ignored with a note."""
    a = order.get('adapter') if isinstance(order, dict) else None
    if isinstance(a, str): a = {'name': a}
    if not isinstance(a, dict) or not a.get('name'): return None, '', ''
    name = str(a['name']).strip().strip('"'); why = str(a.get('why') or '')[:300]
    if name.lower() in ('base', 'none', 'basismodel', 'geen'): return None, why, 'base'
    hit = next((x['label'] for x in adapters or [] if x['label'].lower() == name.lower()), None)
    return (hit, why, '') if hit else (None, why, f'unknown adapter "{name[:80]}" ignored')


def prompt(session, failing, context, docs_text='', note='', adapters=None, goal='', images=(), models=None, main='', mcp=None, preview='', main_ok=True, cards=None):
    crit = '\n'.join(f'- {c}' for c in (session.get('criteria') or []))
    parts = [RULES, '', f'CURRENT SESSION: {session.get("name", "")}', 'SESSION GOAL:', str(session.get('goal') or '')[:6000], '', 'CRITERIA:', crit or '- (none)']
    import nightshift_sessions as sess
    if sess.has_model_criteria(session): parts += ['', sess.MODEL_CLAIM_RULE + ' Put writing or extending that test in the work order steps.']
    if goal: parts += ['', 'OWNER GOAL (the whole assignment; later sessions do the rest):', goal]
    if images: parts += ['', 'ATTACHED IMAGES, in order: ' + '; '.join(images)]
    if failing: parts += ['', 'STILL FAILING AFTER THE LAST VERIFICATION (controller evidence):'] + [f'- {f}' for f in failing[:20]]
    if note: parts += ['', 'LAST CYCLE NOTE (from the local model and the controller):', note[:3000]]
    if context: parts += ['', context[:6000]]
    if docs_text: parts += ['', docs_text[:9000]]
    if adapters: parts += ['', adapter_text(adapters)]
    if models: parts += ['', model_text(models, main, main_ok)]
    if mcp: parts += ['', mcp_text(mcp, preview, cards)]
    return '\n'.join(parts)


def loads(text):
    """json.loads that also accepts an answer with a wrong, missing or surplus closing bracket (12 December: one `]` for a `}` threw away
    a complete work order) or a trailing comma. Only structure outside strings is repaired, never content."""
    try: return json.loads(text)
    except ValueError: pass
    out = []; stack = []; quoted = escaped = False; pair = {'{': '}', '[': ']'}
    def close(mark):
        while out and out[-1].isspace(): out.pop()
        if out and out[-1] == ',': out.pop()
        out.append(mark)
    for ch in text:
        if quoted:
            out.append(ch); quoted = escaped or ch != '"'; escaped = ch == '\\' and not escaped; continue
        if ch == '"': quoted = True; out.append(ch)
        elif ch in pair: stack.append(pair[ch]); out.append(ch)
        elif ch in '}]':
            if not stack: continue
            close(stack.pop())   # what was opened last is what closes here
        else: out.append(ch)
    while stack: close(stack.pop())
    return json.loads(''.join(out))

def parse(text, choices=False):
    """The JSON object from Codex's answer (fenced or bare); None when there is none."""
    if not text: return None
    blocks = re.findall(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.S) or [text[text.find('{'):text.rfind('}') + 1]] if '{' in text else []
    for b in reversed(blocks):
        try: v = loads(b)
        except ValueError: continue
        if isinstance(v, dict) and (v.get('files') or v.get('steps') or (choices and any(k in v for k in ('model', 'adapter', 'mcp')))): return v
    return None


def _safe(base, rel):
    rel = str(rel or '').strip().replace('\\', '/')
    while rel.startswith('./'): rel = rel[2:]
    if not rel or rel.startswith('/') or '..' in PurePosixPath(rel).parts or PurePosixPath(rel).parts[0] in SKIP: return None
    p = (Path(base) / rel).resolve()
    try: p.relative_to(Path(base).resolve())
    except ValueError: return None
    return rel, p


def _merge(ranges, n):
    out = []
    for r in ranges[:MAX_RANGES]:
        try: a, b = int(r[0]), int(r[1])
        except (TypeError, ValueError, IndexError): continue
        a, b = max(1, min(a, b)), min(n, max(a, b))
        if a > n: continue
        if out and a <= out[-1][1] + 3: out[-1] = (out[-1][0], max(out[-1][1], b))
        else: out.append((a, b))
    return sorted(out)


def code_limit(num_ctx):
    """Characters of copied code in a work order: about 12% of the model's context (7864 at 65536), between 6000 and LIMIT.
    15 December: work orders of 26,000-28,000 characters filled a 65k context; the local model compacted 60 times in 29 cycles and then
    read the same files again (scherm.mjs 112 times)."""
    try: n = int(num_ctx)
    except (TypeError, ValueError): return LIMIT
    return LIMIT if n <= 0 else max(6000, min(LIMIT, int(n * 0.12)))


def build(base, order, limit=LIMIT, adapter_line='', anchored=False):
    """Prompt text with the real lines plus {path: [(first, last)]} of what was included."""
    included = {}; chunks = []; used = 0; skipped = []
    for f in (order.get('files') or [])[:MAX_FILES]:
        if not isinstance(f, dict): continue
        hit = _safe(base, f.get('path'))
        if not hit or not hit[1].is_file(): skipped.append(str(f.get('path'))); continue
        rel, p = hit
        try: lines = p.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError: skipped.append(rel); continue
        ranges = _merge(f.get('ranges') or ([[1, len(lines)]] if len(lines) <= 120 else [[1, 60]]), len(lines))
        for a, b in ranges:
            body = anchors.numbered(lines[a - 1:b], a, anchored)
            head = f'--- {rel} lines {a}–{b} of {len(lines)}' + (f' ({str(f.get("why"))[:160]})' if f.get('why') else '') + ' ---'
            if used + len(body) + len(head) > limit:
                room = limit - used - len(head) - 80
                if room < 400: skipped.append(f'{rel}:{a}-{b}'); continue
                cut = body[:room].rsplit('\n', 1)[0]; last = int(cut.rsplit('\n', 1)[-1].split(':', 1)[0].split('#', 1)[0]) if cut else a
                body = cut + f'\n… (rest of this range not included; read {rel} from line {last + 1} if you need it)'; b = last
            chunks.append(head + '\n' + body); used += len(head) + len(body); included.setdefault(rel, []).append((a, b))
    steps = [s for s in (order.get('steps') or []) if isinstance(s, dict)][:8]
    verify = [str(v)[:300] for v in (order.get('verify') or []) if v][:6]
    text = ['WORK ORDER FOR THIS CYCLE (prepared by Codex; the code below is copied by the controller from the files on disk right now).',
            'Start with step 1. The lines below are copied from disk at the start of this cycle: do not read them again while that file is unchanged. '
            'Once you have changed a file, its lines here are OUTDATED: never copy "old" for that file from this work order again; read the lines you need again first.',
            '', 'SUMMARY: ' + str(order.get('summary') or '')[:600]] + ([adapter_line] if adapter_line else []) + ['', 'STEPS:']
    room = BRIEF_LIMIT
    for n, s in enumerate(steps, 1):
        text.append(f'{n}. {str(s.get("file", ""))[:120]} @ {str(s.get("where", ""))[:200]}: {str(s.get("change", ""))[:1500]}')
        if (more := details(s, min(2600, room))): text.append('\n'.join('   ' + l for l in more.splitlines())); room -= len(more)
    listed = lambda key, n: [str(x)[:500] for x in (order.get(key) if isinstance(order.get(key), list) else []) if str(x).strip()][:n]
    if (facts := listed('facts', 8)): text[text.index('STEPS:') - 1:text.index('STEPS:') - 1] = ['', 'FACTS (looked up by Codex):'] + [f'- {x}' for x in facts]
    if (pits := listed('pitfalls', 5)): text += ['', 'PITFALLS:'] + [f'- {x}' for x in pits]
    if verify: text += ['', 'VERIFY:'] + [f'- {v}' for v in verify]
    if chunks: text += ['', 'CODE (real current lines):'] + chunks
    if skipped: text += ['', 'Not included (missing or over budget): ' + ', '.join(skipped[:10])]
    return '\n'.join(text), included


def covered(included, rel, start, count):
    """True when a read of rel from start (count lines) lies fully inside what the work order already showed."""
    if rel not in included: return False
    start = max(1, int(start or 1)); end = start + max(1, int(count or 200)) - 1
    return any(a <= start and end <= b for a, b in included[rel])
