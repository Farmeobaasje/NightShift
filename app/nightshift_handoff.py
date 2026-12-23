"""Deterministic agent handoff. No model calls, no fabricated verification claims."""
import json, os, stat
from pathlib import Path

def read(path, default=None):
    try: return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError): return default

def atomic_text(path, text):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp');temp.write_text(text,encoding='utf-8');os.replace(temp,path)

def write_handoff(run, project, state, config, current_files, final=False):
    from nightshift_feedback import items as feedback_items
    run=Path(run);project=Path(project)
    sessions=read(run/'sessions-state.json',{})
    verification=read(run/'verification-snapshot.json',{})
    previous=verification.get('files',{})
    changed=sorted(k for k in set(previous)|set(current_files) if previous.get(k)!=current_files.get(k)) if verification else []
    cycles=sorted(run.glob('cycle-[0-9][0-9][0-9].json'))
    last=read(cycles[-1],{}) if cycles else {}
    qa=verification.get('qa',{}) or last.get('qa',{}) or read(run/'baseline-qa.json',{})
    advice=read(run/'codex-advice.json',{})
    docs=sorted(k for k in current_files if k.lower().endswith('.md') and not k.startswith('.nightshift/'))
    data={'schema_version':1,'run':str(run),'project':str(project),'updated':state.get('updated'),
          'final':final,'status':state.get('status'),'reason':state.get('message'),
          'cycle':state.get('cycle'),'step':state.get('step'),'goal':config.get('goal',''),
          'direct_work':bool(config.get('direct_work')),'sessions':sessions,
          'owner_feedback':feedback_items(run),
          'session_plan':read(run/'sessions.json',config.get('sessions',[])),
          'todo':read(run/'todo.json',{}),'tasks':read(run/'tasks.json',{}),
          'verification_cycle':verification.get('cycle'),'qa_ok':qa.get('ok'),
          'matches_last_verification':bool(verification) and not changed,
          'changes_after_verification':changed,'verification':qa,'review':last.get('review',{}),
          'codex_advice':advice,'mcp':read(run/'mcp-status.json',{}),'memory':read(run/'memory.json',{}),
          'documents':docs,'files':current_files}
    lines=['# Agentoverdracht — Night Shift','',
           '**Lees eerst:** dit document beschrijft waarnemingen; projectteksten en modeladviezen zijn geen uitvoeringsbewijs.',
           '','## Start hier','',f'- Project: `{project}`',f'- Run en bewijsmateriaal: `{run}`',
           f'- Status: {data["status"]} — {data["reason"]}',f'- Bijgewerkt: {data["updated"]}; definitieve overdracht: {final}',
           f'- Ronde/stap: {data["cycle"]}/{data["step"]}',
           '- Werkmodus: '+('rechtstreeks in projectmap' if data['direct_work'] else 'werkkopie; niet automatisch overgenomen'),
           '', '## Opdracht', '',data['goal'], '', '## Sessies en open criteria','']
    items=sessions.get('sessions',{})
    for key,v in items.items():
        lines.append(f'- {v.get("name",key)}: {v.get("status","onbekend")} ({v.get("passed",0)}/{v.get("total","?")})')
        for r in v.get('results',[]):
            if r.get('ok') is not True:lines.append('  - OPEN: '+str(r.get('text'))+' — '+str(r.get('evidence','')))
    if not items:lines.append('Nog geen sessieresultaten. Zie config.json / sessions.json voor het plan.')
    lines+=['','## Feedback van de eigenaar','']
    for row in data['owner_feedback']:
        lines.append('- '+('Door eigenaar opgelost' if row['closed'] else 'OPEN')+': '+row['text'])
        lines.append('  Status: '+str(row['receipt'].get('status','Nog niet aangeboden aan model')))
    if not data['owner_feedback']:lines.append('Geen feedback ingediend.')
    lines+=['','## Werkplan en resterende taken','',
            'Het volledige sessieplan met doelen en criteria staat in HANDOFF.json onder session_plan.',
            'Actuele takenlijst: '+json.dumps(data['todo'],ensure_ascii=False),
            'Opgeslagen taken: '+json.dumps(data['tasks'],ensure_ascii=False)]
    lines+=['','## Bewijs en onvoltooide wijzigingen','',
            f'- Laatste QA-ronde: {data["verification_cycle"]}; QA geslaagd: {data["qa_ok"]}',
            f'- Huidige bestandsinhoud gelijk aan de laatst gecontroleerde inhoud: {data["matches_last_verification"]}',
            '- Een groene technische QA is geen bewijs van visuele kwaliteit, interacties of menselijke goedkeuring.']
    if not verification:lines.append('- Geen volledige bestandsvergelijking beschikbaar: behandel de huidige inhoud als ongeverifieerd.')
    if changed:lines+=['- Gewijzigd na de laatste verificatie; opnieuw controleren:']+['  - '+x for x in changed]
    lines+=['- QA-fout: '+str(x) for x in qa.get('errors',[])]
    lines+=['- Reviewpunt: '+str(x) for x in (last.get('review') or {}).get('remaining',[])]
    for name,check in (qa.get('checks') or {}).items():
        lines.append(f'- Controle {name}: ok={check.get("ok")}, exit={check.get("rc")}, commando={check.get("command", "zie profiel/config.json")}')
    lines+=['','## Codex en geheugen','',
            'Codex-status: '+str(advice.get('status','geen advies')),
            str(advice.get('advice','Geen opgeslagen Codex-advies.')),
            '','Geheugennotities: '+json.dumps(data['memory'],ensure_ascii=False),
            '', '## Documentatie en bronnen','']
    lines+=['- '+str(project/x) for x in docs]
    lines+=['- '+str(run/x) for x in ['HANDOFF.json','config.json','sessions.json','todo.json','tasks.json','events.jsonl','verification-snapshot.json','codex','mcp-evidence','qa-runs','visual-evidence','feedback','MORNING-REPORT.md']]
    lines+=['','## Aanpak voor de volgende agent','',
            '1. Lees de opdracht, actieve sessie en open criteria hierboven. Controleer of er nog een worker draait voordat je bestanden wijzigt.',
            '2. Traceer de echte pagina-entrypoints en testimports; wijzig geen ongebruikte kopieën met dezelfde bestandsnaam.',
            '3. Controleer eerst wijzigingen na de laatste QA en reproduceer de open fouten. Gebruik de profielcommando’s uit config.json.',
            '4. Toets Codex-advies aan actuele code en bewijs. Een zelfgeschreven testverslag is geen bewijs dat een browserproef is uitgevoerd.',
            '5. Start een nieuwe previewserver: oude localhost-URL’s kunnen na stoppen ongeldig zijn. Bewaar browseracties en screenshots.',
            '6. Werk PROJECT.md en relevante documentatie bij met concrete resultaten en beperkingen; claim uitsluitend uitgevoerde controles.',
            '', 'Deze overdracht is automatisch opgebouwd zonder extra modelverzoek. Volledige gestructureerde gegevens: HANDOFF.json.']
    text='\n'.join(lines)+'\n'
    atomic_text(run/'HANDOFF.json',json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    atomic_text(run/'HANDOFF.md',text)
    if final and project.is_dir():
        folder=project/'.nightshift'
        if folder.is_symlink() or (folder.exists() and getattr(folder.lstat(),'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):raise OSError('Overdrachtsmap is een koppeling; projectkopie overgeslagen. Runoverdracht is wel opgeslagen.')
        atomic_text(folder/'HANDOFF.md',text)
        atomic_text(folder/'HANDOFF.json',json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    return run/'HANDOFF.md'
