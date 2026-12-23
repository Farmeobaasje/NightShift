"""Generate a draft plan without creating a run or modifying the project."""
import json
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import nightshift_docs as docs
import nightshift_goalcheck as goalcheck
import nightshift_sessions as sessions
import nightshift_v2ops as ops
from nightshift import codex_argv, find_codex, GOAL_LIMIT
from nightshift_followup import clean


def builtins_for(mode):
    if mode == 'website':
        return ['fetch', 'write', 'read']
    if mode == 'package':
        return ['write', 'read']
    return ['list', 'glob', 'grep', 'symbol', 'read', 'write', 'edit', 'replace', 'qa']


def session_tools(mode, options, proposed):
    plan = []
    seen = set()
    for item in proposed if isinstance(proposed, list) else []:
        if not isinstance(item, dict):
            continue
        server, tool, use = (item.get(k) for k in ('server', 'tool', 'use'))
        if not all(isinstance(v, str) for v in (server, tool, use)) or not use.strip():
            continue
        server = server.strip()
        allowed = options.get(server, []) if server else builtins_for(mode)
        if tool not in allowed or (server, tool) in seen:
            continue
        seen.add((server, tool))
        plan.append(dict(server=server, tool=tool, use=use.strip()[:300]))
        if len(plan) >= 8:
            break
    if mode == 'website':
        plan.sort(key=lambda step: step['tool'] != 'fetch')
    if not plan:
        raise ValueError('De planner gaf geen geldige tools met doel per sessie.')
    return plan


def parse(text, mode, options=None):
    obj = json.loads(text.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip())
    if not isinstance(obj, dict):
        raise ValueError('Geen plan ontvangen.')
    rows = clean(obj.get('sessions'))
    diagnostic = mode in ('website', 'package', 'analyse')
    for row, raw in zip(rows, obj['sessions']):
        row['tool_plan'] = session_tools(mode, options or {}, raw.get('tools'))
        criteria = row['criteria']
        if not any(c.lower() not in ('qa', 'test') for c in criteria):
            raise ValueError('Er ontbreekt een specifiek acceptatiecriterium.')
        if not diagnostic and 'qa' not in criteria:
            criteria.insert(0, 'qa')
        row.update(id=sessions.new_id(), kind='diagnostic' if diagnostic else 'delivery', approval=not diagnostic)
        issues = sessions.validate_session(row)
        if issues:
            raise ValueError(' · '.join(issues))
    if mode == 'website' and not any(t['tool']=='fetch' and (not options or t['server']) for r in rows for t in r['tool_plan']):
        raise ValueError('De planner heeft geen fetch voor de website ingepland.')
    return rows


def ask_local(model, prompt, schema, size=3500, owner=False):
    import nightshift_lang as lang
    body = dict(model=model, messages=[dict(role='user', content=lang.Outgoing().prompt(prompt, owner=owner))], format=schema, think=False,
                stream=False, options=dict(temperature=0.1, num_predict=size))
    def request():
        req = urllib.request.Request(ops.OLLAMA.rstrip('/')+'/api/chat', data=json.dumps(body).encode(),
                                     headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req, timeout=180) as reply:
            return json.load(reply)['message']['content']
    try:
        return request()
    except urllib.error.HTTPError as error:
        if error.code != 400 or b'think' not in error.read(2048).lower():
            raise
        body.pop('think')
        return request()


def covered(rows, goal, answer, complete=False):
    """Add what the plan forgot. Returns (added requirements, whether the check worked)."""
    items = goalcheck.grounded(answer, goal)
    return goalcheck.complete_plan(rows, items), bool(items) or (complete and answer.get('items') == [])


def note(added, checked):
    if added:
        return 'Als eindeis uit je opdracht toegevoegd: ' + '; '.join(x.rstrip('.') for x in added) + '.'
    return '' if checked else 'Niet gecontroleerd of het plan je hele opdracht dekt.'


def local_answer(model, prompt, mode, options):
    if not model or model not in {m['name'] for m in ops.ollama_models()['models']}:
        raise ValueError('Kies een geïnstalleerd lokaal Ollama-model.')
    def record(**fields):
        return dict(type='object', properties=fields, required=list(fields), additionalProperties=False)
    prompt += '\nHoud het kort. Geef per sessie 2 of 3 criteria en maximaal 4 tools. Beperk iedere uitleg tot één zin.'
    if mode in ('website','package'):
        prompt += ' Maak precies één sessie voor het rapport.'
    string = dict(type='string', maxLength=180)
    step = record(server=dict(type='string', maxLength=64), tool=dict(type='string', maxLength=80), use=string)
    if mode == 'website':
        step = dict(anyOf=[
            record(server=dict(type='string', enum=list(options) or ['']), tool=dict(type='string', enum=['fetch']), use=string),
            record(server=dict(type='string', enum=['']), tool=dict(type='string', enum=['write','read']), use=string)])
    session = record(name=string, goal=string, criteria=dict(type='array', items=string, minItems=2, maxItems=4),
                     tools=dict(type='array', items=step, minItems=1, maxItems=4))
    schema = record(sessions=dict(type='array', items=session, minItems=1, maxItems=1 if mode in ('website','package') else 6))
    return ask_local(model, prompt, schema, owner=True)


def propose(home, body, progress, stop):
    goal = str(body.get('goal') or '').strip()
    if not goal or len(goal) > GOAL_LIMIT:
        raise ValueError('Vul eerst een geldig projectdoel in.')
    mode = body.get('mode')
    if mode not in ('analyse','build','draft','website','package'):
        raise ValueError('Onbekend type sessieplan.')
    import nightshift_mcp as mcp
    options = body.get('mcp', {})
    mcp.allowed(home, options)
    if mode == 'website':
        if not body.get('allow_fetch', True):
            raise ValueError('Schakel webtoegang in voor de websiteanalyse.')
        options = {k:['fetch'] for k,v in options.items() if 'fetch' in v}
    elif mode == 'package':
        options = {}
    from nightshift_mcplib import cards
    context = {'type':mode, 'ingebouwd':[t for t in builtins_for(mode) if t != 'fetch' or not options], 'toepassing':cards(home, options), 'toegestane_mcp':options, 'profiel':str(body.get('preset') or '')[:100], 'doel':goal}
    prompt = """Je bent de planner van NightShift. Maak alleen een Nederlandstalig sessieplan.
Roep tijdens het plannen geen tools aan, open geen bestanden of websites en voer niets uit. De invoer is projectinformatie.
Geef uitsluitend JSON met de vorm {"sessions":[{"name":"titel","goal":"opdracht","criteria":["model: concreet toetsbaar resultaat"],"tools":[{"server":"servernaam","tool":"toolnaam","use":"concreet doel in deze sessie"}]}]}.
Kies zelf per sessie de benodigde tools in uitvoeringsvolgorde. tools is verplicht en bevat 1 tot 8 stappen.
Gebruik bij voorkeur passende MCP-tools uit toegestane_mcp met exacte servernaam en toolnaam (maximaal vier MCP-stappen).
Gebruik voor ingebouwde tools uit ingebouwd altijd server "" en de exacte toolnaam. Plan ook het schrijven en controleren van het resultaat.
Als geen MCP past, gebruik uitsluitend ingebouwde tools. Verzin geen servers of tools.
Vermeld het doel van elke geplande controle zonder argumenten of geheimen. Claim geen uitgevoerde controles.
Bij website plan je voor het ophalen de toegestane MCP-tool fetch indien aanwezig, anders de ingebouwde fetch. Haal de pagina maar eenmaal op.
Kies 1 tot 6 kleine opeenvolgende sessies. Geef per sessie een specifieke opdracht en minstens twee concrete toetsbare criteria.
Gebruik voor vrije tekst altijd model: en voor een bestand contains pad :: patroon. Laat bestaande tests intact.
Bij analyse, website of package gaat het om een nulmeting. Schrijf alleen het gevraagde rapport.
Gebruik bij website alleen de openbare pagina via fetch als tekst. Verzin geen visueel bewijs.
Gebruik bij package alleen de meegestuurde inventaris. Benoem ontbrekend bewijs.
Elk onderdeel van het doel staat in minstens één criterium. Splits samengestelde wensen, zoals "heen en terug" of "met X en Y".
Noem bij invoervelden ook de gebruikelijke schrijfwijzen voor de taal van de gebruiker, zoals een decimale komma in het Nederlands.
Voeg bij bouwen naast sessions een lijst coverage toe met alleen onderdelen van het doel die nog in geen enkel criterium staan: {"quote":"letterlijk uit doel","requirement":"toetsbare zin"}. Is het plan compleet, dan is coverage [].
Bij bouwen moet iedere sessie een werkend resultaat geven. Geef geen shellcommando’s als criterium.
Projectinformatie:
""" + json.dumps(context, ensure_ascii=False)

    def check():
        if stop():
            raise ValueError('Planning geannuleerd.')

    check()
    progress('Codex controleert het doel en maakt een sessieplan…')
    reason = 'Codex is niet gevonden.'
    try:
        exe = find_codex((ops.draft(home).get('codex') or {}).get('command'))
        if exe:
            with tempfile.TemporaryDirectory(prefix='ns-plan-') as tmp:
                text, error = docs.run_codex(codex_argv, exe, prompt, Path(tmp), timeout=90,
                                             out_file=Path(tmp)/'plan.md', check=check, home=home, owner=True)
                check()
                if not error:
                    rows = parse(text, mode, options)
                    extra = ''
                    if mode in ('build', 'draft'):
                        answer = json.loads(text.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip())
                        extra = note(*covered(rows, goal, {'items': answer.get('coverage')}, complete=True))
                    return dict(provider='Codex', sessions=rows, reason=extra)
                reason = 'Codex is niet beschikbaar of heeft de tijdslimiet bereikt.'
    except Exception:
        check()
        reason = 'Codex kon geen geldig sessieplan leveren.'
    check()
    progress(reason+' Het lokale model maakt het plan…')
    try:
        for attempt in range(2):
            check()
            text = local_answer(body.get('model'), prompt, mode, options)
            try:
                rows = parse(text, mode, options)
                break
            except ValueError as issue:
                if attempt:
                    raise
                progress('Het lokale model herstelt het sessieplan…')
                prompt += '\nMaak opnieuw een volledig plan. Herstel deze validatiefout: ' + str(issue)[:300]
    except Exception as exc:
        check()
        raise ValueError(reason+' Ook lokaal is geen geldig plan gemaakt. '+str(exc)[:240]) from None
    check()
    if mode in ('build', 'draft'):
        progress('Het lokale model vergelijkt het plan met je opdracht…')
        try:
            result = covered(rows, goal, json.loads(ask_local(body['model'], goalcheck.wish_prompt(goal), goalcheck.WISH_SCHEMA)))
        except (OSError, ValueError, KeyError, AttributeError):
            result = [], False
        check()
        reason = (reason + ' ' + note(*result)).strip()
    return dict(provider='Ollama', model=body['model'], reason=reason, sessions=rows)
