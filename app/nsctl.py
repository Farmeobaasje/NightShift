"""nsctl — Night Shift from the command line (same control layer as the UI and the API).

  python nsctl.py runs
  python nsctl.py start bootstraps\\mywebite.nsboot.json [--idea "naam"] [--model qwen3.5:9b] [--hours 8]
  python nsctl.py ideas bootstraps\\mywebite.nsboot.json            (zet basis + alle ideeën in de wachtrij)
  python nsctl.py status RUN | events RUN [--follow] | report RUN | stop RUN | resume RUN
  python nsctl.py approve RUN SESSION [--reject --note "..."]
  python nsctl.py adopt RUN [--yes] [--force] | restore RUN     (overnemen in origineel / terugzetten)
  python nsctl.py queue | pump | validate FILE | presets | bench MODEL [--ctx 8192]
"""
from __future__ import annotations
import argparse, json, sys, time
from pathlib import Path

import nightshift_profiles as pr
from nightshift_control import Control, ControlError

def main(argv=None):
    ap = argparse.ArgumentParser(prog='nsctl', description='Night Shift besturing'); ap.add_argument('--home', help='standaard de gegevensmap uit paths.json (of NIGHTSHIFT_HOME)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('runs'); sub.add_parser('queue'); sub.add_parser('pump'); sub.add_parser('presets')
    for name in ('status', 'report', 'stop', 'resume'): sub.add_parser(name).add_argument('run')
    e = sub.add_parser('events'); e.add_argument('run'); e.add_argument('--follow', action='store_true')
    s = sub.add_parser('start'); s.add_argument('bootstrap'); s.add_argument('--idea'); s.add_argument('--model'); s.add_argument('--hours', type=float); s.add_argument('--no-queue', action='store_true')
    i = sub.add_parser('ideas'); i.add_argument('bootstrap'); i.add_argument('--only', nargs='*')
    a = sub.add_parser('approve'); a.add_argument('run'); a.add_argument('session'); a.add_argument('--reject', action='store_true'); a.add_argument('--note', default='')
    v = sub.add_parser('validate'); v.add_argument('file')
    b = sub.add_parser('bench'); b.add_argument('model'); b.add_argument('--ctx', type=int, default=8192)
    ad_ = sub.add_parser('adopt'); ad_.add_argument('run'); ad_.add_argument('--yes', action='store_true', help='echt uitvoeren (zonder: alleen het plan tonen)'); ad_.add_argument('--force', action='store_true')
    sub.add_parser('restore').add_argument('run')
    args = ap.parse_args(argv); c = Control(args.home)
    def out(x): print(json.dumps(x, indent=2, ensure_ascii=False, default=str) if not isinstance(x, str) else x)
    try:
        if args.cmd == 'runs':
            for r in c.list_runs(): print(f'{r["id"]}  {r["status"]:<18} {r.get("preset") or "":<12} {r.get("model") or "":<22} {(r.get("message") or "")[:70]}')
        elif args.cmd == 'status': out({'state': c.state(args.run), 'sessions': c.session_states(args.run)})
        elif args.cmd == 'report': out(c.report(args.run) or 'Nog geen rapport.')
        elif args.cmd == 'stop': c.stop(args.run); out('Stop aangevraagd.')
        elif args.cmd == 'resume': c.resume(args.run); out('Hervat.')
        elif args.cmd == 'events':
            off = 0
            while True:
                ev, off = c.events(args.run, off)
                for x in ev: print(json.dumps(x, ensure_ascii=False)[:400])
                if not args.follow: break
                time.sleep(2)
        elif args.cmd == 'start':
            boot = pr.load_bootstrap(args.bootstrap); variants = dict(pr.variants(boot)); label = args.idea or 'Basis'
            if label not in variants: raise ControlError(f'idee niet gevonden: {label} (beschikbaar: {", ".join(variants)})')
            over = {k: v for k, v in (('model', args.model), ('hours', args.hours)) if v is not None}
            rid, started, pos = c.start(pr.run_config(variants[label], over), f'{boot["name"]} · {label}', queue_if_busy=not args.no_queue)
            out(f'Gestart: {rid}' if started else f'In de wachtrij op positie {pos} (er draait al een run).')
        elif args.cmd == 'ideas':
            boot = pr.load_bootstrap(args.bootstrap); n = c.enqueue_bootstrap(boot, args.only); started = c.pump()
            out(f'{n} variant(en) in de wachtrij' + (f'; gestart: {started}' if started else '; start zodra de huidige run klaar is (launcher of API moet open zijn, of draai: nsctl pump).'))
        elif args.cmd == 'approve': c.approve(args.run, args.session, 'reject' if args.reject else 'approve', args.note); out('Afgewezen.' if args.reject else 'Goedgekeurd.')
        elif args.cmd == 'queue':
            for n, x in enumerate(c.queue(), 1): print(f'{n}. [{x["id"]}] {x["label"]}  (toegevoegd {x["added"]})')
        elif args.cmd == 'pump': out(f'Gestart: {c.pump() or "niets (actieve run of lege wachtrij)"}')
        elif args.cmd == 'validate':
            try: d = pr.load_bootstrap(args.file); out(f'Geldig: {d["name"]} · profiel {(d.get("project") or {}).get("preset")} · {len(d.get("sessions") or [])} sessies · {len(d.get("ideas") or [])} ideeën')
            except ValueError as e: out(str(e)); return 1
        elif args.cmd == 'presets':
            for k, v in pr.all_presets().items(): print(f'{k:<12} {v.get("label")}')
        elif args.cmd == 'bench':
            import nightshift_perf as perf
            r = perf.benchmark(args.model, args.ctx, progress=lambda m: print('…', m, flush=True)); perf.save_benchmark(c.home, r); out(r)
        elif args.cmd == 'adopt':
            import nightshift_adopt as ad
            info = ad.plan(c, args.run); out(info)
            if info['errors']: return 1
            if not args.yes: out('Alleen het plan getoond. Voer uit met: nsctl adopt ' + args.run + ' --yes' + (' --force' if info['warnings'] else '')); return 0
            out(ad.adopt(c, args.run, force=args.force, log=lambda m: print('…', m, flush=True)))
        elif args.cmd == 'restore':
            import nightshift_adopt as ad
            out(ad.restore(c, args.run, log=lambda m: print('…', m, flush=True)))
    except Exception as e:
        if type(e).__name__ not in ('ControlError', 'ValueError', 'AdoptError'): raise
        print('Fout:', e, file=sys.stderr); return 1
    return 0
if __name__ == '__main__': sys.exit(main())
