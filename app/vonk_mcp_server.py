"""Read-only example MCP server, stdio protocol 2025-03-26."""
import json
import sys

def handle(method, params):
    if method == 'initialize':
        return dict(protocolVersion='2025-03-26', capabilities={'tools': {}}, serverInfo={'name':'Vonk','version':'1'})
    if method == 'tools/list':
        return {'tools':[{'name':'projectbrief','description':'Lees de afgesproken Vonk-demoflow.', 'inputSchema':{'type':'object','properties':{},'additionalProperties':False}}]}
    if method == 'tools/call' and params.get('name') == 'projectbrief' and not params.get('arguments'):
        return {'content':[{'type':'text','text':'Vonk is een lokale datingdemo voor fictieve volwassenen. Flow: profiel aanmaken, kaarten ontdekken, eerste profiel liken, wederzijdse match openen, demobericht sturen. Na herladen blijft de conversatie bewaard.'}]}
    raise ValueError('Onbekende methode, tool of argumenten.')

if __name__ == '__main__':
    for line in sys.stdin.buffer:
        msg = json.loads(line)
        if 'id' not in msg:
            continue
        reply = dict(jsonrpc='2.0', id=msg['id'])
        try:
            reply['result'] = handle(msg['method'], msg.get('params', {}))
        except ValueError as exc:
            reply['error'] = dict(code=-32602,message=str(exc))
        print(json.dumps(reply), flush=True)
