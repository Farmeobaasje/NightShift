"""Local MCP adapter for RTK log, accepting text only."""
import json
import subprocess
import sys
from pathlib import Path


def handle(method, params):
    if method == 'initialize':
        return dict(protocolVersion='2025-03-26', capabilities={'tools':{}}, serverInfo={'name':'rtk-log','version':'1'})
    if method == 'tools/list':
        schema = {'type':'object','properties':{'text':{'type':'string','maxLength':100000}},'required':['text'],'additionalProperties':False}
        return {'tools':[{'name':'compact_log','description':'Compact repeated lines in supplied log text with RTK.', 'inputSchema':schema}]}
    if method != 'tools/call' or params.get('name') != 'compact_log':
        raise ValueError('Onbekende tool.')
    args = params.get('arguments',{})
    text = args.get('text')
    if set(args) != {'text'} or not isinstance(text,str) or len(text)>100000:
        raise ValueError('Geef logtekst op van maximaal 100.000 tekens.')
    exe = Path(sys.argv[1])
    run = subprocess.run([str(exe),'log'],cwd=exe.parent,input=text.encode('utf-8'),capture_output=True,timeout=8,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return {'isError':bool(run.returncode),'content':[{'type':'text','text':(run.stderr if run.returncode else run.stdout).decode('utf-8','replace')[:16000]}]}


if __name__ == '__main__':
    for line in sys.stdin.buffer:
        msg = json.loads(line)
        if 'id' not in msg:
            continue
        reply = dict(jsonrpc='2.0',id=msg['id'])
        try:
            reply['result'] = handle(msg['method'],msg.get('params',{}))
        except (ValueError,OSError,subprocess.TimeoutExpired) as exc:
            reply['error'] = dict(code=-32602,message=str(exc))
        print(json.dumps(reply),flush=True)
