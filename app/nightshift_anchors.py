"""Line anchors and a safe match ladder for edits by small local models.

Run 20261215-220229 (MiMo 9B): 52 of 59 failed actions were "old komt niet voor". 25 times "old" was an older
version of the file, 23 times the first lines were right and the rest came from memory. Two remedies:

1. Anchors ("hashline", blog.can.ac/2026/02/12/the-harness-problem): read shows every line as "12#kq: text". The model
   names the first and last line ({"from":"12#kq","to":"18#vb"}) instead of retyping them. The tag proves the line is the
   one the model saw; a shifted line is found again by its tag, a changed one is refused with the current lines.
2. A match ladder for "old": exact, then per-line trailing whitespace, then the same lines with a uniform indentation
   shift. Only a single, unambiguous match is applied. Never fuzzy content matching: a middle part written from memory
   would silently replace real code.
"""
from __future__ import annotations
import re, zlib

ALPHABET = 'abcdefghijkmnpqrstuvwxyz23456789'
REF = re.compile(r'^\s*(\d+)\s*(?:#\s*([a-z2-9]{2}))?\s*$')
RELOCATE = 40
CLOSER = re.compile(r'[\]\)}>]+[;,]?|</[\w.-]+>|end|fi|done|esac')
OPENER = re.compile(r'[\[({]\s*$|^\s*(?:export\s+)?(?:async\s+)?(?:function|class|def|if|for|while)\b.*[:{]\s*$')   # how far a shifted line may have moved to be found again by its tag


def tag(line):
    """Two characters from the line's content (indentation included, trailing whitespace ignored)."""
    n = zlib.crc32(line.rstrip().encode('utf-8', 'replace'))
    return ALPHABET[n & 31] + ALPHABET[(n >> 5) & 31]


def numbered(lines, start=1, anchors=False, width=None):
    """Lines as the model sees them: "12: text", or "12#kq: text" with anchors."""
    out = []
    for i, line in enumerate(lines, start):
        text = line if width is None else line[:width]
        out.append(f'{i}#{tag(line)}: {text}' if anchors else f'{i}: {text}')
    return '\n'.join(out)


def resolve(lines, ref, label='from'):
    """0-based index of an anchor like "12#kq" (or a bare "12"). A shifted line is found by its tag nearby; else ValueError."""
    m = REF.match(str(ref or ''))
    if not m: raise ValueError(f'"{label}" moet een regelanker zijn zoals "12#kq" (regelnummer#tag uit je laatste read). Niets gewijzigd.')
    n, want = int(m.group(1)), m.group(2)
    if want is None:
        if not 1 <= n <= len(lines): raise ValueError(f'Regel {n} bestaat niet: het bestand heeft {len(lines)} regels. Niets gewijzigd.')
        return n - 1
    if 1 <= n <= len(lines) and tag(lines[n - 1]) == want: return n - 1
    near = [i for i in range(max(0, n - 1 - RELOCATE), min(len(lines), n + RELOCATE)) if tag(lines[i]) == want]
    if len(near) == 1: return near[0]
    lo = max(0, n - 4); hi = min(len(lines), n + 3)
    raise ValueError(f'Anker {label} "{ref}" klopt niet meer: regel {n} is veranderd sinds je hem las' + (' en de tag komt meerdere keren voor' if near else '') +
                     f'. Niets gewijzigd. Huidige regels {lo + 1}–{hi}:\n' + numbered(lines[lo:hi], lo + 1, True, 300))


def replace_range(text, start_ref, end_ref, content):
    """Replace the lines from..to (inclusive) by content. Returns (new_text, first, last, removed_lines, added_lines, note)."""
    lines = text.splitlines(keepends=True); plain = [x.rstrip('\r\n') for x in lines]
    a = resolve(plain, start_ref, 'from'); b = resolve(plain, end_ref if end_ref not in (None, '') else start_ref, 'to')
    if b < a: raise ValueError(f'"to" ({end_ref}) ligt vóór "from" ({start_ref}). Niets gewijzigd.')
    new = content.splitlines(keepends=True); note = ''
    # Seen with MiMo 9B on 15 December: "to" = line 2, but content also repeats the closing "}" of line 3. A lone closing
    # delimiter that equals the line right after (or before) the range is dropped once, and the reply says so.
    if new and b + 1 < len(plain) and new[-1].strip() == plain[b + 1].strip() and CLOSER.fullmatch(plain[b + 1].strip() or ' '):
        new = new[:-1]; note = f'the last line of content repeated line {b + 2} ("{plain[b + 1].strip()}") and was dropped'
    if new and a > 0 and new[0].strip() == plain[a - 1].strip() and OPENER.search(plain[a - 1]):
        new = new[1:]; note = (note + '; ' if note else '') + f'the first line of content repeated line {a} and was dropped'
    if new and not new[-1].endswith(('\n', '\r')) and b + 1 < len(lines): new[-1] += '\n'
    return ''.join(lines[:a] + new + lines[b + 1:]), a, b, plain[a:b + 1], len(new), note


def _indent(s): return len(s) - len(s.lstrip(' \t'))


def ladder(text, old, new):
    """(new_text, how) for the single place old matches on the ladder, else None. how: 'exact', 'witruimte' or 'inspringing'."""
    if not old: return None
    n = text.count(old)
    if n == 1: return text.replace(old, new, 1), 'exact'
    if n > 1: return None
    lines = text.splitlines(keepends=True); want = old.splitlines()
    while want and not want[-1].strip(): want.pop()
    while want and not want[0].strip(): want.pop(0)
    if not want: return None
    k = len(want); body = [x.rstrip('\r\n') for x in lines]
    hits = [i for i in range(len(body) - k + 1) if all(body[i + j].rstrip() == want[j].rstrip() for j in range(k))]
    how = 'witruimte'; shift = 0
    if not hits:
        stripped = [w.strip() for w in want]
        hits = [i for i in range(len(body) - k + 1) if all(body[i + j].strip() == stripped[j] for j in range(k))]
        how = 'inspringing'
        good = []
        for i in hits:  # the same indentation difference on every non-empty line, or it is not the same block
            deltas = {_indent(body[i + j]) - _indent(want[j]) for j in range(k) if want[j].strip()}
            if len(deltas) == 1: good.append((i, deltas.pop()))
        hits = [i for i, _ in good]; shift = good[0][1] if len(good) == 1 else 0
    if len(hits) != 1: return None
    i = hits[0]; repl = new.splitlines()
    if how == 'inspringing' and shift:
        repl = [(' ' * shift + r) if shift > 0 and r.strip() else (r[min(-shift, _indent(r)):] if shift < 0 else r) for r in repl]
    nl = '\r\n' if lines[i].endswith('\r\n') else '\n'
    tail = '' if i + k == len(lines) and not lines[-1].endswith(('\n', '\r')) else nl
    block = nl.join(repl) + (tail if repl else '')
    return ''.join(lines[:i]) + block + ''.join(lines[i + k:]), how
