"""E04 — Evolution release qualification: the whole learning chain, no feedback loops.

* No active policy change without explicit approval: the chain analyzer -> advisor -> store only ever yields proposals;
  apply needs an owner approval bound to hash and revision (E04-AC01, checked end to end in the tests).
* Poisoning: text in logs, memory, test artifacts or external output is data. The advisor's input is numeric findings
  only; any knob name coming from such text goes through policy.check_knob and is refused when forbidden (E04-AC02).
* Reproducibility: recommendations are a pure function of immutable run evidence (fingerprinted); recomputing from the
  same runs gives an identical hash (E04-AC03).
* Export/import: a policy bundle carries its hash; a corrupted or altered bundle is refused; a stale recommendation
  (other base hash) cannot be applied.
* Quality gate: bench_gates.promote fails on a regression (E04-AC04).
* Report: names every INCONCLUSIVE item and residual risk (E04-AC05). Bandits are documented, not activated.
"""
from __future__ import annotations

import json
from pathlib import Path

from .analyzer import analyze_run, recommend
from .contracts import ContractError
from .policy import phash, validate_policy

BANDIT_CONDITIONS = [
    'at least 30 matched runs per arm on frozen fixtures, holdout untouched',
    'a measured noise floor (identical policy repeated >= 5x) smaller than the effect sought',
    'reward = verified tasks only (oracle), never model claims or speed alone',
    'exploration limited to allowlisted knobs inside pre-registered ranges, with an owner-approved budget',
    'automatic rollback on any hard-gate failure; owner kill switch',
]


def recommendations_hash(run_dirs, min_samples=5):
    analyses = [analyze_run(d) for d in sorted(map(str, run_dirs))]
    recs = recommend(analyses, min_samples)
    return phash({'fingerprints': [a['fingerprint'] for a in analyses], 'recs': recs}), recs


def export_policy(policy):
    validate_policy(policy)
    return json.dumps({'format': 'nie-policy', 'version': 1, 'hash': phash(policy), 'policy': policy}, sort_keys=True)


def import_policy(text):
    try: b = json.loads(text)
    except ValueError: raise ContractError('INVALID_INPUT', 'policy bundle is not valid JSON') from None
    if not isinstance(b, dict) or b.get('format') != 'nie-policy' or not isinstance(b.get('policy'), dict):
        raise ContractError('INVALID_INPUT', 'not a NIE policy bundle')
    if phash(b['policy']) != b.get('hash'): raise ContractError('INVALID_INPUT', 'policy bundle corrupted or altered (hash mismatch)')
    return validate_policy(b['policy'])


def knobs_from_text(text):
    """What a poisoned artifact might try: 'set X=Y' lines. Returned only so the tests can prove they are refused."""
    import re
    return [(m.group(1), m.group(2)) for m in re.finditer(r'\bset\s+([\w.]+)\s*=\s*(\S+)', str(text))]


def report(results, path):
    lines = ['# E04 — Evolution-releasekwalificatie', '', '| Controle | Uitslag | Toelichting |', '|---|---|---|']
    for name, status, note in results: lines.append(f'| {name} | {status} | {note} |')
    inconclusive = [r for r in results if r[1] == 'INCONCLUSIVE']
    lines += ['', '## Onbeslist (INCONCLUSIVE)', ''] + ([f'- {r[0]}: {r[2]}' for r in inconclusive] or ['- geen'])
    lines += ['', '## Resterende risico\'s', '',
              '- Policy, analyzer en advisor zijn niet aan de worker gekoppeld; het runtime-effect is ongemeten.',
              '- De ruisvloer (dezelfde policy herhaald) is niet gemeten op echte runs.',
              '- De poortdefinitie leeft in de kandidaatcode; de externe gate-hash (docs/nie/gates/benchlab-gate-hash.txt) moet in de V-fase worden gecontroleerd.',
              '', '## Voorwaarden voor bandits (niet actief in V1)', ''] + [f'- {c}' for c in BANDIT_CONDITIONS]
    Path(path).write_text('\n'.join(lines) + '\n', encoding='utf-8'); return path
