"""Voorbeeldplugin voor Night Shift V1.0. Kopieer naar <hoofdmap>\\NightShift\\plugins\\ en zet "Plugins laden" aan.
Plugins draaien als jouw eigen Python-code op de host (niet in de sandbox): gebruik alleen code die je vertrouwt."""
import re


def register(sdk):
    # 1. Extra sessiecriterium: "maxlines <glob> <aantal>"  bijv.  maxlines src/**/*.py 400
    def maxlines(rest, ctx):
        try:
            pattern, limit = rest.rsplit(' ', 1); limit = int(limit)
        except ValueError:
            return False, 'gebruik: maxlines <glob> <max regels>'
        rx = re.compile(pattern.replace('.', r'\.').replace('**/', '(.*/)?').replace('*', '[^/]*') + '$')
        too_long = [f'{p.relative_to(ctx.candidate)} ({n})' for p in ctx.candidate.rglob('*') if p.is_file() and rx.match(p.relative_to(ctx.candidate).as_posix())
                    for n in [sum(1 for _ in p.open(encoding='utf-8', errors='replace'))] if n > limit]
        return not too_long, ('te lang: ' + ', '.join(too_long[:5])) if too_long else f'alle bestanden ≤ {limit} regels'
    sdk.add_criterion('maxlines', maxlines)

    # 2. Extra controle na elke verificatie: geen achtergebleven debug-prints in Python-bestanden
    def no_debug(ctx, verification):
        hits = [str(p.relative_to(ctx.candidate)) for p in ctx.candidate.rglob('*.py') if 'breakpoint()' in p.read_text(encoding='utf-8', errors='replace')]
        return not hits, ('breakpoint() in ' + ', '.join(hits[:5])) if hits else 'geen breakpoint()'
    sdk.add_check('no-breakpoint', no_debug)

    # 3. Extra modelactie: telt TODO/FIXME-markeringen
    def count_todos(ctx, action):
        n = 0; where = []
        for p in ctx.candidate.rglob('*'):
            if p.is_file() and p.suffix in ('.py', '.ts', '.js', '.astro', '.go', '.rs', '.cs', '.md'):
                k = len(re.findall(r'\b(TODO|FIXME)\b', p.read_text(encoding='utf-8', errors='replace')))
                if k: n += k; where.append(f'{p.relative_to(ctx.candidate)}: {k}')
        return f'{n} TODO/FIXME-markeringen' + ('\n' + '\n'.join(where[:40]) if where else '')
    sdk.add_tool('count_todos', '{"action":"count_todos","reasoning":"..."}  -> telt TODO/FIXME-markeringen per bestand', count_todos)
