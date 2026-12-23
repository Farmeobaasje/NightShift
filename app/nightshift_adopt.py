"""Night Shift: adopt the result of a run (chain) into the original project ("Overnemen in origineel").

A run can start from the candidate of an earlier run (e.g. a correction run). The chain is followed back to the
first source outside the Runs folder: the original project. For every run in the chain a patch is made from its own
Git history (baseline -> final commit = exactly the state the next run copied). Then:
  1. back-up of the original (without regenerable folders such as node_modules/dist),
  2. dry run: all patches in order on a scratch copy; on any conflict nothing is touched,
  3. the same patches on the original; if that unexpectedly fails, the back-up is put back,
  4. ADOPTED.json in the last run (prevents adopting twice; used by "Terugzetten").
Deleted files are really deleted (a plain copy would leave them behind); .git, .env, node_modules are never touched.
No tkinter; used by the UI, the API and nsctl."""
from __future__ import annotations
import datetime, json, os, shutil, subprocess, tempfile
from pathlib import Path

from nightshift import json_read, atomic_json, git_env

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# Regenerable folders that Night Shift never copies into a candidate (so patches never touch them): left out of back-up and trial copies.
HEAVY = ('node_modules', 'dist', '.astro', '.cache', '.next', '.svelte-kit', '.output', '.venv', 'venv', '__pycache__', '.pytest_cache', 'coverage')

class AdoptError(Exception): pass

def _git(cwd, *args, env_extra=None, check=True):
    env = git_env(Path(cwd)); env.update(env_extra or {})
    r = subprocess.run(['git', '-c', 'core.autocrlf=false', '-c', 'core.safecrlf=false', '-c', 'core.hooksPath=' + str(Path(cwd) / '.nightshift-no-hooks'), *args], cwd=str(cwd), env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300, creationflags=NO_WINDOW)
    out = r.stdout.decode('utf-8', 'replace')
    if check and r.returncode: raise AdoptError(f'git {" ".join(args[:2])} mislukt: {out[-1500:]}')
    return r.returncode, out

def _candidate_run(runs, project):
    """If project is the candidate folder of a run in runs: that run's folder, else None."""
    try: p = Path(project).resolve()
    except (OSError, TypeError): return None
    if p.name == 'candidate' and p.parent.parent == Path(runs).resolve() and (p.parent / 'config.json').is_file(): return p.parent
    return None

def chain(control, run_id):
    """[(run_dir, config, state)] oldest first, plus the original project folder."""
    out = []; d = control.run_dir(run_id); seen = set()
    while d is not None:
        if d in seen: raise AdoptError('kringverwijzing in de runketen')
        seen.add(d); cfg = json_read(d / 'config.json')
        if cfg.get('direct_work'): raise AdoptError('Deze run schrijft direct in de projectmap; overnemen is niet nodig.')
        try: st = json_read(d / 'state.json')
        except (OSError, ValueError): st = {}
        out.append((d, cfg, st)); prev = _candidate_run(control.runs, cfg.get('project') or '')
        if prev is None:
            origin = cfg.get('project')
            if not origin: raise AdoptError('Deze keten begon zonder bronmap (scaffold): er is geen origineel om in over te nemen. Kopieer de kandidaat naar een nieuwe map.')
            return list(reversed(out)), Path(origin)
        d = prev

def plan(control, run_id):
    """What adopting would do, without changing anything."""
    runs, origin = chain(control, run_id); steps = []; errors = []; warnings = []
    for i, (d, cfg, st) in enumerate(runs):
        last = i == len(runs) - 1
        base, final = st.get('baseline'), st.get('final_commit')
        if not (d / 'candidate' / '.git').is_dir() or not base or not final: errors.append(f'{d.name}: kandidaat of Git-geschiedenis ontbreekt (run niet afgerond?)'); continue
        diff = (st.get('patch_diff') or {}) if st.get('patch_target') == final else {}
        steps.append({'run': d.name, 'status': st.get('status'), 'baseline': base, 'final': final, 'label': cfg.get('bootstrap') or cfg.get('idea') or '', 'files': diff.get('files'), 'finished': st.get('finished')})
        if last and st.get('status') != 'CANDIDATE_READY': warnings.append(f'De laatste run ({d.name}) heeft status {st.get("status") or "onbekend"} en niet CANDIDATE_READY: niet alles is geverifieerd of goedgekeurd.')
        if not last and st.get('final_commit') != st.get('patch_target') and st.get('patch_target'): warnings.append(f'{d.name}: de volgende run startte vanaf de laatste stand (ook niet-geverifieerde wijzigingen na de laatste geslaagde verificatie); die stand wordt overgenomen.')
    if not origin.is_dir(): errors.append(f'Origineel niet gevonden: {origin}')
    adopted = runs[-1][0] / 'ADOPTED.json'
    if adopted.is_file():
        try: a = json_read(adopted); warnings.append(f'Deze run is al overgenomen op {a.get("at")} (back-up {a.get("backup")}).')
        except (OSError, ValueError): pass
    return {'origin': str(origin), 'steps': steps, 'errors': errors, 'warnings': warnings, 'already': adopted.is_file(), 'ready': not errors}

def _patches(runs, folder):
    out = []
    for n, (d, cfg, st) in enumerate(runs, 1):
        cand = d / 'candidate'; p = folder / f'{n:02d}-{d.name}.patch'
        env = {}; r = subprocess.run(['git', '-c', 'core.hooksPath=' + str(cand / '.git' / 'nightshift-disabled-hooks'), 'diff', '--binary', '--no-ext-diff', '--no-textconv', '--no-renames', st['baseline'], st['final_commit']],
                                     cwd=str(cand), env=git_env(cand), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300, creationflags=NO_WINDOW)
        if r.returncode: raise AdoptError(f'{d.name}: patch maken mislukt: {r.stderr.decode("utf-8", "replace")[-800:]}')
        p.write_bytes(r.stdout); out.append(p)
    return out

def _apply(target, patches):
    """git apply in target as a plain folder (no repository discovery above it), in order."""
    target = Path(target); env = {'GIT_CEILING_DIRECTORIES': str(target.parent)}
    for p in patches:
        if p.stat().st_size == 0: continue
        _git(target, 'apply', '--whitespace=nowarn', '--binary', str(p), env_extra=env)

def _copy(src, dest):
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(*HEAVY), symlinks=True)

def adopt(control, run_id, force=False, log=None):
    say = log or (lambda m: None)
    info = plan(control, run_id)
    if info['errors']: raise AdoptError('Niet overgenomen:\n- ' + '\n- '.join(info['errors']))
    runs, origin = chain(control, run_id)
    if info['already'] and not force: raise AdoptError('Deze run is al overgenomen. Gebruik Terugzetten als je opnieuw wilt overnemen.')
    if runs[-1][2].get('status') != 'CANDIDATE_READY' and not force: raise AdoptError('De laatste run is niet CANDIDATE_READY. Bevestig expliciet als je toch wilt overnemen.')
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    with tempfile.TemporaryDirectory(prefix='nightshift-adopt-') as tmp:
        tmp = Path(tmp); say('Patches maken uit de Git-geschiedenis van ' + ', '.join(d.name for d, _, _ in runs))
        patches = _patches(runs, tmp)
        say('Proefrun op een kopie van het origineel'); trial = tmp / 'trial'; _copy(origin, trial)
        try: _apply(trial, patches)
        except AdoptError as e: raise AdoptError('Proefrun mislukt: het origineel is sinds de run gewijzigd of de patches passen niet. Er is niets veranderd.\n' + str(e)[-1200:])
        backup = origin.parent / f'{origin.name}-backup-{stamp}'
        say(f'Back-up maken: {backup}'); _copy(origin, backup)
        say('Patches toepassen op het origineel')
        try: _apply(origin, patches)
        except AdoptError as e:
            try: _restore_from(backup, origin, stamp, say)
            except OSError as e2: raise AdoptError(f'Toepassen mislukt en terugzetten ook ({e2}). Je originele stand staat veilig in de back-up: {backup}\n' + str(e)[-800:])
            raise AdoptError('Toepassen mislukt; de back-up is teruggezet. ' + str(e)[-800:])
        kept = runs[-1][0] / 'adopted-patches'; kept.mkdir(exist_ok=True)
        for p in patches: shutil.copyfile(p, kept / p.name)
    rec = {'at': datetime.datetime.now().astimezone().isoformat(timespec='seconds'), 'origin': str(origin), 'backup': str(backup), 'runs': [d.name for d, _, _ in runs], 'patches': [p.name for p in patches], 'forced': bool(force)}
    atomic_json(runs[-1][0] / 'ADOPTED.json', rec); say('Overgenomen.')
    return rec

def _restore_from(backup, origin, stamp, say):
    """Put the back-up back. The current folder is renamed (not deleted); heavy folders (node_modules…) move back along."""
    aside = origin.parent / f'{origin.name}-na-overname-{stamp}'; staging = origin.parent / f'{origin.name}-terugzetten-{stamp}'
    say(f'Back-up klaarzetten: {staging}')
    try: shutil.copytree(backup, staging, symlinks=True)
    except OSError:
        shutil.rmtree(staging, ignore_errors=True); raise
    say(f'Huidige map opzij zetten: {aside}')
    try: origin.rename(aside)
    except OSError:
        shutil.rmtree(staging, ignore_errors=True); raise
    try: staging.rename(origin)
    except OSError:
        aside.rename(origin); shutil.rmtree(staging, ignore_errors=True); raise
    for name in HEAVY:
        if (aside / name).exists() and not (origin / name).exists():
            try: (aside / name).rename(origin / name)
            except OSError: pass
    return aside

def restore(control, run_id, log=None):
    say = log or (lambda m: None)
    d = control.run_dir(run_id); f = d / 'ADOPTED.json'
    if not f.is_file(): raise AdoptError('Deze run is niet overgenomen; er is niets terug te zetten.')
    rec = json_read(f); backup, origin = Path(rec['backup']), Path(rec['origin'])
    if not backup.is_dir(): raise AdoptError(f'Back-up niet gevonden: {backup}')
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    try: aside = _restore_from(backup, origin, stamp, say)
    except OSError as e: raise AdoptError(f'Terugzetten mislukt (is de map nog open in een editor of draait er een dev-server?): {e}')
    f.replace(d / f'ADOPTED-teruggezet-{stamp}.json')
    return {'origin': str(origin), 'backup': str(backup), 'aside': str(aside)}
