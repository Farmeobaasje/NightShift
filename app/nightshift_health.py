"""NightShift Health Engine: diagnosis of a run from measured signals only (events.jsonl, state.json, live.json, qa-runs).

Every finding names its rule, the threshold, the measured value and the events it is based on (event_id or line number).
No model decides anything here. Thresholds can be changed in <home>/health-thresholds.json.
"""
from __future__ import annotations
import collections, json, os, re
from pathlib import Path

SEVERITY = {'ok': 0, 'info': 1, 'warn': 2, 'critical': 3}

# area -> label shown in the UI
AREAS = {'model': 'Modelverbinding', 'tools': 'Tooluitvoering', 'feedback': 'Feedbackverwerking', 'qa': 'QA-omgeving',
         'progress': 'Voortgang', 'tokens': 'Tokenbudget', 'git': 'Git-integriteit', 'runtime': 'Runtime & GPU'}

DEFAULTS = {
    'repeat_read': 3,             # same file read N times in one cycle without an edit to it in between
    'identical_actions': 3,       # same action+target N times in a row
    'requests_without_edit': 10,  # model requests since the last effective edit
    'feedback_discards': 3,       # actions thrown away because of feedback, per cycle
    'same_error': 3,              # same failing result N times in one cycle
    'context_warn_pct': 85,       # context of the last request
    'gpu_min_pct': 90,            # share of the model on the GPU
    'malformed': 3,               # malformed / repetitive model output per cycle
    'stagnant_minutes': 20,       # no effective edit while running
    'regressions': 2,             # criteria passed went down N times
    'overthinking': 2,            # overthinking stops per cycle
    'live_stale_seconds': 300,    # live.json not updated while RUNNING
}

PLAYWRIGHT_MISSING = re.compile(r"Cannot find module '/qa/node_modules/playwright'|playwright (?:is )?not available|ERR_MODULE_NOT_FOUND[^\n]*playwright", re.I)
TESTS_ZERO = re.compile(r'^[#ℹ]\s*tests\s+0\b', re.M)
TESTS_SKIPPED = re.compile(r'^[#ℹ]\s*skipped\s+([1-9]\d*)', re.M)


def thresholds(home=None):
    t = dict(DEFAULTS)
    try:
        import nightshift_paths; p = Path(home or nightshift_paths.home()) / 'health-thresholds.json'
        extra = json.loads(p.read_text(encoding='utf-8'))
        t.update({k: v for k, v in extra.items() if k in DEFAULTS and isinstance(v, (int, float))})
    except (OSError, ValueError): pass
    return t


def _json(p, default=None):
    try: return json.loads(Path(p).read_text(encoding='utf-8'))
    except (OSError, ValueError): return default


def read_events(run):
    out = []
    try:
        with open(Path(run) / 'events.jsonl', encoding='utf-8', errors='replace') as f:
            for n, line in enumerate(f, 1):
                try: e = json.loads(line)
                except ValueError: continue
                if isinstance(e, dict): e['_line'] = n; out.append(e)
    except OSError: pass
    return out


def ref(e):
    return {'line': e.get('_line'), 'event_id': e.get('event_id'), 'type': e.get('type'), 'cycle': e.get('cycle'), 'step': e.get('step'), 't': e.get('t')}


def finding(rule, area, severity, title, explanation, value=None, threshold=None, evidence=(), action=''):
    evidence = list(evidence)
    newest = max(evidence, key=lambda e: (e.get('_line') or 0, e.get('t') or ''), default=None)
    return {'latest': ref(newest) if newest else None, 'rule': rule, 'area': area, 'area_label': AREAS[area], 'severity': severity, 'title': title, 'explanation': explanation,
            'value': value, 'threshold': threshold, 'evidence': [ref(e) for e in (evidence[:1] + evidence[-39:] if len(evidence) > 40 else evidence)], 'evidence_count': len(evidence),
            'action': action}


EDITS = {'write', 'edit', 'replace', 'batch', 'append', 'patch', 'delete', 'move'}


def _by_cycle(events, typ):
    d = collections.defaultdict(list)
    for e in events:
        if e.get('type') == typ: d[e.get('cycle')].append(e)
    return d


def _when(e):
    import datetime
    try: return datetime.datetime.fromisoformat(str(e.get('t'))).timestamp()
    except ValueError: return None


# ---------- rules ----------
def rule_repeat_read(ev, t, **_):
    out = []
    for cyc, acts in _by_cycle(ev, 'action').items():
        reads = collections.defaultdict(list)
        for a in acts:
            path = str(a.get('path') or '')
            if a.get('action') in EDITS and a.get('ok') and not str(a.get('result','')).startswith('NO CHANGE'):
                for key in list(reads):
                    if key[0] == path: reads.pop(key)
                continue
            if a.get('action') == 'read' and path and a.get('ok') is not False:
                reads[path, a.get('read_id')].append(a)
        for (path, read_id), hits in reads.items():
            if len(hits) >= t['repeat_read']:
                label = 'hetzelfde regelbereik' if read_id else 'bestand'
                out.append(finding('repeat_read', 'tools', 'warn', f'{path} {len(hits)}× gelezen in cyclus {cyc} ({label})',
                                   'Het model leest hetzelfde bestand steeds opnieuw zonder het te wijzigen: teken van een lus of van informatie die uit de context valt.',
                                   len(hits), t['repeat_read'], hits, 'Anti-loop-interventie: geef het model de relevante regels in de werkorder of verklein de context.'))
    return out


def rule_identical_actions(ev, t, **_):
    out = []
    for cyc, acts in _by_cycle(ev, 'action').items():
        run = []
        def identity(a):
            return a.get('action'), str(a.get('path') or ''), a.get('read_id') or str(a.get('result') or '')[:80]
        for a in acts + [None]:
            if a and (a.get('malformed') or a.get('action') == 'invalid'): a = None
            key = None if a is None else identity(a)
            if run and key == identity(run[0]): run.append(a); continue
            if len(run) >= t['identical_actions']:
                out.append(finding('identical_actions', 'tools', 'warn', f'{len(run)}× dezelfde actie achter elkaar in cyclus {cyc}: {run[0].get("action")} {run[0].get("path") or ""}'.strip(),
                                   'Dezelfde toolcall met hetzelfde resultaat herhaalt zich; er is geen nieuwe informatie.', len(run), t['identical_actions'], run,
                                   'Acties vergelijken en escaleren (Codex-hersteladvies) als het doorgaat.'))
            run = [a] if a is not None else []
    loops = [e for e in ev if e.get('type') == 'loop' and e.get('action') != 'invalid']
    if loops: out.append(finding('identical_actions', 'tools', 'info', f'Lusdetectie van de controller sloeg {len(loops)}× aan', 'De worker heeft zelf herhaling gedetecteerd en ingegrepen.', len(loops), 1, loops))
    return out


def rule_feedback_discards(ev, t, **_):
    out = []
    for cyc, fbs in _by_cycle(ev, 'feedback').items():
        hits = [e for e in fbs if 'voorstel niet uitgevoerd' in str(e.get('message') or '')]
        if len(hits) >= t['feedback_discards']:
            out.append(finding('feedback_discards', 'feedback', 'critical', f'{len(hits)} modelacties weggegooid door feedback in cyclus {cyc}',
                               'Na nieuwe feedback wordt het lopende voorstel weggegooid. Gebeurt dat herhaaldelijk zonder nieuwe feedback, dan maakt de run geen voortgang (zie de reparatie van 2026-12-11).',
                               len(hits), t['feedback_discards'], hits, 'Checkpoint behouden en gecontroleerd herplannen; controleer of er echt nieuwe feedback binnenkwam.'))
    return out


def rule_tokens_without_progress(ev, t, state=None, **_):
    since = []; out = []; hint = ''
    for e in ev:
        if e.get('type') == 'action' and e.get('action') in EDITS and e.get('ok') and not str(e.get('result', '')).startswith('NO CHANGE'):
            since = []; hint = ''
        elif e.get('type') == 'field_mismatch': hint = e.get('message') or ''
        elif e.get('type') == 'model': since.append(e)
    if len(since) >= t['requests_without_edit']:
        toks = sum(int(e.get('output_tokens') or 0) for e in since); think = sum(int(e.get('thinking_chars') or 0) for e in since)
        out.append(finding('tokens_without_progress', 'tokens', 'warn', f'{len(since)} modelverzoeken sinds de laatste echte wijziging',
                           f'Samen {toks} uitvoertokens en {think} tekens denktekst zonder dat er een bestand is gewijzigd.', len(since), t['requests_without_edit'], since,
                           hint or 'Inefficiëntie: controleer of het model vastloopt op onderzoek; een werkorder met concrete regels helpt.'))
    return out


def rule_same_error(ev, t, **_):
    out = []
    for cyc, acts in _by_cycle(ev, 'action').items():
        errs = collections.defaultdict(list)
        for a in acts:
            if a.get('ok') is False and not a.get('malformed') and a.get('action') != 'invalid': errs[re.sub(r'\d+', '#', str(a.get('result') or ''))[:120]].append(a)
        for msg, hits in errs.items():
            if len(hits) >= t['same_error']:
                out.append(finding('same_error', 'tools', 'warn', f'Zelfde fout {len(hits)}× in cyclus {cyc}', f'Het model loopt herhaaldelijk tegen dezelfde fout aan: “{msg[:100]}”.',
                                   len(hits), t['same_error'], hits, 'Codex inschakelen volgens de ingestelde limieten.'))
    return out


def rule_overthinking(ev, t, **_):
    out = []
    for cyc, hits in _by_cycle(ev, 'model_overthinking').items():
        if len(hits) >= t['overthinking']:
            out.append(finding('overthinking', 'tokens', 'warn', f'Model dacht {len(hits)}× te lang na in cyclus {cyc}', 'De denklimiet greep in; het model plant in plaats van te handelen.', len(hits), t['overthinking'], hits,
                               'Lagere denkstand of kleinere stappen in de werkorder.'))
    return out


def rule_run_limits(ev, t, **_):
    out = []
    credits = [e for e in ev if e.get('type') == 'codex_paused' or
               (e.get('type') in ('workorder','codex') and e.get('ok') is False and
                re.search(r'out of credits|add credits to continue|usage limit', str(e.get('error')), re.I))]
    if credits:
        paused = any(e.get('type') == 'codex_paused' for e in credits)
        out.append(finding('codex_limit', 'model', 'warn', 'Codex niet beschikbaar',
                           'Automatische Codex-vragen zijn uitgeschakeld voor deze run.' if paused else 'De Codex-werkorder mislukte door een gebruikslimiet.',
                           len(credits), 1, credits[:1], 'Controleer je Codex-tegoed en aanmelding voor een volgende run.'))
    timeouts = [e for e in ev if e.get('type') == 'qa_timeout']
    if not timeouts:
        timeouts = [e for e in ev if e.get('type') == 'process' and e.get('interrupted') and
                    str(e.get('label')).endswith(('browser QA','server QA')) and (e.get('seconds') or 0) >= 1500]
    if timeouts:
        out.append(finding('qa_timeout','tools','warn','Tijdslimiet voor de browsercontrole bereikt',
                           'De controle is niet afgemaakt. Gedeeltelijke metingen geven geen goedkeuring.',
                           len(timeouts),1,timeouts,'Bekijk de laatste gemeten pagina en schermgrootte in de QA-map.'))
    return out


def rule_model_connection(ev, t, **_):
    # Not a broken connection: answers the controller itself stopped (repetition/overthinking; older logs only have the
    # separate event just before) and an image request that moved to the main model.
    own = ('model_repetition', 'model_overthinking')
    memory = [e for e in ev if e.get('type') == 'ADAPTIVE_FALLBACK' and
              (e.get('memory') or 'std::bad_alloc' in str(e.get('reason')))]
    memory_ids = {id(e) for e in memory}
    bad = [e for i, e in enumerate(ev) if e.get('type') == 'INFERENCE_COMPLETED' and e.get('completed') is False and not e.get('cancelled') and not e.get('aborted')
           and not (i and ev[i - 1].get('type') in own) and not (i + 1 < len(ev) and (ev[i + 1].get('type') == 'ADAPTIVE_VISION_FALLBACK' or id(ev[i + 1]) in memory_ids))]
    out = []
    if memory:
        out.append(finding('model_memory', 'model', 'warn', 'LoRA-server kon geen geheugen reserveren',
                           'Night Shift schakelde over op Ollama. De melding geeft niet aan of het om RAM of videogeheugen gaat.',
                           len(memory), 1, memory, 'Als dit terugkomt, probeer een kleinere LoRA-context of het basismodel.'))
    if bad:
        sev = 'critical' if len(bad) >= 3 else 'warn'
        out.append(finding('model_connection', 'model', sev, f'{len(bad)} modelverzoek(en) niet afgerond', 'Het model brak af zonder dat de run het vroeg (verbinding, time-out of crash van de server).',
                           len(bad), 1, bad, 'Gecontroleerde recovery: runtime herstarten of terugvallen op Ollama.'))
    return out


def rule_context(ev, t, **_):
    models = [e for e in ev if e.get('type') == 'model' and e.get('context_used')]
    starts = {e.get('correlation_id'): e for e in ev if e.get('type') == 'INFERENCE_STARTED'}
    out = []
    if models:
        last = models[-1]; ctx = int((starts.get(last.get('correlation_id')) or {}).get('configured_context') or 0)
        pct = float(last.get('context_used') or 0)  # the worker writes context_used as a percentage of the context window
        used = int(last.get('prompt_tokens') or 0) + int(last.get('output_tokens') or 0)
        if pct >= t['context_warn_pct']:
            out.append(finding('context', 'tokens', 'warn', f'Context {round(pct)}% vol', f'Laatste verzoek gebruikte {used} van {ctx or "?"} tokens.', round(pct), t['context_warn_pct'], [last],
                               'Context optimaliseren: compacteren of minder bestanden tegelijk lezen.'))
    return out


def rule_gpu(ev, t, state=None, **_):
    s = state or {}; out = []
    size, vram = s.get('runtime_size'), s.get('runtime_vram')
    if size and vram is not None:
        pct = round(100 * vram / size)
        if pct < t['gpu_min_pct']:
            evidence = [e for e in ev if e.get('type') == 'perf' and e.get('what') == 'offload' and e.get('size') == size and e.get('size_vram') == vram]
            out.append(finding('gpu', 'runtime', 'warn', f'{pct}% van het modelgeheugen in VRAM',
                               'Dit is een geheugenmeting van Ollama. Dit percentage zegt niet hoeveel rekenwerk de GPU doet en blokkeert de run niet.',
                               pct, t['gpu_min_pct'], evidence[-1:], 'Als de run traag is, probeer een kleinere context of zet automatisch verlagen aan.'))
    return out


def rule_malformed(ev, t, **_):
    out = []
    actions = _by_cycle(ev, 'action')
    loops = _by_cycle(ev, 'model_repetition')
    for cyc in dict.fromkeys([*actions, *loops]):
        # A stopped stream and its invalid action describe one step, even in older logs.
        def step(e):
            match = re.search(r'\bstap (\d+)/', str(e.get('purpose', '')))
            return str(e.get('step') or (match.group(1) if match else ''))
        seen = {step(a) for a in actions[cyc] if step(a)}
        repeated = {step(e): e for e in loops[cyc] if step(e)}
        bad = [repeated.get(step(a), a) for a in actions[cyc] if a.get('malformed') or a.get('action') == 'invalid']
        bad.extend(e for k, e in repeated.items() if k not in seen)
        bad.extend(e for e in loops[cyc] if not step(e))
        if len(bad) >= t['malformed']:
            n = sum(e.get('type') == 'model_repetition' for e in bad)
            out.append(finding('malformed', 'model', 'warn', f'{len(bad)}× geen geldige modelactie in cyclus {cyc}',
                               f'Bij {n} van deze pogingen stopte Night Shift herhalende tekst. Voor de ongeldige acties is geen tool uitgevoerd.',
                               len(bad), t['malformed'], bad, 'Controleer de volgende stappen. Bij aanhoudende herhaling kun je de denkstand verlagen of een ander model kiezen.'))
    return out


def rule_missing_criteria(ev, t, **_):
    out = []
    for e in ev:
        if e.get('type') == 'session_start' and not e.get('criteria'):
            out.append(finding('missing_criteria', 'progress', 'critical', f'Sessie {e.get("name") or e.get("session")} heeft geen acceptatiecriteria', 'Zonder criteria kan de controller niet vaststellen of het werk af is.', 0, 1, [e],
                               'Controllerinterventie: criteria toevoegen voordat de sessie verder gaat.'))
    return out


def rule_stagnation(ev, t, state=None, **_):
    out = []; s = state or {}
    st = [e for e in ev if e.get('type') == 'STAGNATION_DETECTED']
    if st: out.append(finding('stagnation', 'progress', 'warn', f'Stagnatie {len(st)}× gedetecteerd', 'De controller zag meerdere cycli zonder vooruitgang op de criteria.', len(st), 1, st, 'Stagnatieonderzoek: Codex-hersteladvies of sessie aanpassen.'))
    if s.get('status') == 'RUNNING':
        edits = [e for e in ev if e.get('type') == 'action' and e.get('action') in EDITS and e.get('ok')]
        last = _when(edits[-1]) if edits else _when(ev[0]) if ev else None
        now = _when(ev[-1]) if ev else None
        if last and now and (now - last) / 60 >= t['stagnant_minutes']:
            out.append(finding('stagnation', 'progress', 'warn', f'{round((now - last) / 60)} min geen echte wijziging', 'De run is actief maar wijzigt geen bestanden.', round((now - last) / 60), t['stagnant_minutes'], edits[-1:]))
    return out


def rule_regressions(ev, t, **_):
    crit = [e for e in ev if e.get('type') == 'criteria']
    drops = [b for a, b in zip(crit, crit[1:]) if (b.get('session') == a.get('session')) and int(b.get('passed') or 0) < int(a.get('passed') or 0)]
    if len(drops) >= t['regressions']:
        return [finding('regressions', 'progress', 'warn', f'Criteria gingen {len(drops)}× achteruit', 'Eerder gehaalde criteria vallen weer om: wijzigingen breken bestaand werk.', len(drops), t['regressions'], drops,
                        'Laatste goede checkpoint evalueren.')]
    return []


def rule_qa_environment(ev, t, run=None, **_):
    """Model says its browser test works, the independent check cannot even load Playwright -> verification failure, not a pass."""
    out = []; run = Path(run) if run else None
    if not run: return out
    for d in sorted((run / 'qa-runs').glob('[0-9][0-9][0-9]')) if (run / 'qa-runs').is_dir() else []:
        miss = []; zero = []; skipped = 0
        for log in (d / 'build').glob('*.log'):
            try: txt = log.read_text(encoding='utf-8', errors='replace')[-200000:]
            except OSError: continue
            if PLAYWRIGHT_MISSING.search(txt): miss.append(log.name)
            if TESTS_ZERO.search(txt): zero.append(log.name)
            m = TESTS_SKIPPED.search(txt)
            if m: skipped += int(m.group(1))
        cyc = int(d.name)
        model_ok = [e for e in ev if e.get('type') == 'action' and e.get('cycle') == cyc and e.get('ok') and 'playwright' in (str(e.get('path') or '') + str(e.get('result') or '')).lower()]
        if miss:
            out.append(finding('qa_environment', 'qa', 'critical', f'Cyclus {cyc}: Playwright ontbreekt in de onafhankelijke controle',
                               'De browsertest kon in de controlecontainer Playwright niet laden (' + ', '.join(miss) + '). ' + ('Het model gebruikte Playwright wel in zijn eigen sandbox. ' if model_ok else '') +
                               'Dit is een verificatiefout, geen geslaagde test.', len(miss), 1, model_ok, 'Omgevingsverschil diagnosticeren: /qa-volume in de testcontainer (gerepareerd 2026-12-11 voor nieuwe runs).'))
        if zero or skipped:
            out.append(finding('qa_incomplete', 'qa', 'warn', f'Cyclus {cyc}: verificatie onvolledig', (f'Testbestanden zonder tests: {", ".join(zero)}. ' if zero else '') + (f'{skipped} test(s) overgeslagen. ' if skipped else '') +
                               'Een geslaagde controle zonder uitgevoerde tests bewijst niets.', skipped or len(zero), 1, [], 'Verificatie als onvolledig markeren; overgeslagen tests laten draaien.'))
    return out


def rule_git(ev, t, state=None, run=None, **_):
    s = state or {}; out = []
    cycles = [e for e in ev if e.get('type') == 'cycle']
    if cycles and not any(e.get('commit') for e in cycles):
        out.append(finding('git', 'git', 'warn', 'Geen enkele cyclus heeft een commit opgeleverd', 'Er is nog geen checkpoint om naar terug te gaan.', 0, 1, cycles[-3:]))
    if s.get('last_good') and run:
        try:
            import nightshift as nsw
            if not (nsw.project_workdir(Path(run)) / '.git').is_dir(): out.append(finding('git', 'git', 'critical', 'Kandidaat-repository ontbreekt', 'De laatste goede commit staat in state.json, maar de .git-map van de kandidaat is weg.', 0, 1, []))
        except Exception: pass
    return out


def rule_workers(ev, t, state=None, run=None, home=None, **_):
    """Two live workers at once: refuse to start more (reported, never acted on here)."""
    out = []
    if not run: return out
    runs = Path(run).parent; live = []
    import datetime, time
    for d in runs.glob('*'):
        if not d.is_dir(): continue
        st = _json(d / 'state.json', {}) or {}
        if st.get('status') not in ('RUNNING', 'STARTING'): continue
        try: age = time.time() - (d / 'live.json').stat().st_mtime
        except OSError: continue
        if age < t['live_stale_seconds']: live.append(d.name)
    if len(live) > 1:
        out.append(finding('workers', 'runtime', 'critical', f'{len(live)} runs tegelijk actief: {", ".join(live)}', 'Er hoort maar één worker te draaien; twee workers delen GPU en wachtrij.', len(live), 1, [],
                           'Start blokkeren; stop de run die niet bedoeld is.'))
    st = state or {}
    if st.get('status') == 'RUNNING':
        try:
            import time as _t; age = _t.time() - (Path(run) / 'live.json').stat().st_mtime
            if age > t['live_stale_seconds']:
                out.append(finding('workers', 'runtime', 'warn', f'Run staat op RUNNING maar is {round(age / 60)} min stil', 'live.json wordt niet meer bijgewerkt: de worker kan gecrasht zijn.', round(age), t['live_stale_seconds'], []))
        except OSError: pass
    return out


RULES = (rule_run_limits, rule_feedback_discards, rule_qa_environment, rule_model_connection, rule_missing_criteria, rule_workers, rule_repeat_read, rule_identical_actions,
         rule_tokens_without_progress, rule_same_error, rule_overthinking, rule_context, rule_gpu, rule_malformed, rule_stagnation, rule_regressions, rule_git)


def diagnose(run, events=None, state=None, home=None):
    """Full health report of a run: overall status, per area status, findings (most severe first)."""
    run = Path(run); ev = events if events is not None else read_events(run); st = state if state is not None else (_json(run / 'state.json', {}) or {})
    t = thresholds(home); findings = []
    for rule in RULES:
        try: findings += rule(ev, t, state=st, run=run, home=home)
        except Exception as e:  # a broken rule is itself a finding, never a silent pass
            findings.append(finding(rule.__name__[5:], 'tools', 'info', f'Diagnoseregel {rule.__name__} faalde', f'{type(e).__name__}: {e}'[:300]))
    findings.sort(key=lambda f: -SEVERITY[f['severity']])
    areas = {}
    for key, label in AREAS.items():
        worst = max((f['severity'] for f in findings if f['area'] == key), key=lambda s: SEVERITY[s], default='ok')
        areas[key] = {'label': label, 'status': worst, 'findings': sum(1 for f in findings if f['area'] == key)}
    overall = max((f['severity'] for f in findings), key=lambda s: SEVERITY[s], default='ok')
    summary = {'ok': 'Geen afwijkingen in de gemeten signalen.', 'info': 'Operationeel, met opmerkingen.',
               'warn': 'Aandacht vereist: de uitvoering vertoont inefficiënte patronen.', 'critical': 'Ingrijpen nodig: de run maakt (deels) geen echte voortgang.'}[overall]
    return {'run': run.name, 'status': st.get('status'), 'overall': overall, 'summary': summary, 'areas': areas, 'findings': findings,
            'thresholds': t, 'events': len(ev), 'note': 'Afgeleid uit gemeten signalen (events, state, QA-logs); geen modeloordeel.'}


if __name__ == '__main__':
    import sys
    r = diagnose(sys.argv[1])
    print(r['overall'], '-', r['summary'])
    for f in r['findings']: print(f"  [{f['severity']}] {f['area_label']}: {f['title']} (waarde {f['value']}, drempel {f['threshold']}, bewijs {f['evidence_count']})")
