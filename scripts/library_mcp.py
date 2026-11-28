"""Small stdio MCP adapter to the running app's opt-in Unix socket.

No HTTP listener, account credentials, model SDK or second worker is started.
The desktop UI owns the session authorization. MCP cannot enable itself or raise it.
"""
import json
import os
import re
from pathlib import Path
import socket
import socketserver
import stat
import sys
import threading
from platform_runtime import data_root

DEFAULT_SOCKET = data_root() / 'control.sock'


def schema(properties=None, required=None):
    return dict(type='object', properties=properties or {}, required=required or [], additionalProperties=False)


TOOLS = [
    dict(name='status', description='Read app connection/login state, shared request-workbench settings and supported save destinations. Budget applies to each submitted batch, not an AI currency. Does not expose credentials.', inputSchema=schema()),
    dict(name='list_collections', description='List personal Zotero collections with unique keys and hierarchical names.', inputSchema=schema()),
    dict(name='list_tasks', description='Read current-account tasks, optional current/history/all view, next actions and reconciliation evidence. Omitted view preserves the legacy all-tasks result.',
         inputSchema=schema(dict(view=dict(type='string',enum=['current','history','all'])))),
    dict(name='submit_dois', description='Queue 1–30 DOIs to a chosen destination (app queue limit, not website bulk posting). Set destination_mode=local with destination as an existing writable absolute folder, or destination_mode=zotero with collection as a Zotero collection key. Do not combine destination and collection. Legacy collection-only calls still select Zotero. Local saving does not need Zotero or its extension; Zotero saving requires its dedicated extension. Uses the current request-workbench reward, per-paper/batch caps, waiting, fast-download and minimum-reward options. Free lookup first. Optional budget arguments may only lower GUI settings. Omitted enable_request follows the GUI; false forces free-only. Caps apply to each submitted batch, not a lifetime allowance. Returns task IDs, not completed downloads. Batch paid requests require >1000 current points.',
         inputSchema=schema(dict(dois=dict(type='array', items=dict(type='string'), minItems=1, maxItems=30),
            request_id=dict(type='string', description='Existing AbleSci post ID for one DOI. Validate its owner and DOI and receive the file from this post only.'),
            destination_mode=dict(type='string', enum=['local','zotero']),
            destination=dict(type='string', description='Existing writable absolute folder; local mode only.'),
            collection=dict(type='string', description='Zotero collection key; zotero mode only. Requires the dedicated extension.'),
            enable_request=dict(type='boolean'),
            reward=dict(type='integer', minimum=10, maximum=10000), point_cap=dict(type='integer', minimum=10, maximum=10000),
            batch_cap=dict(type='integer', minimum=10, maximum=10000)), ['dois'])),
    dict(name='cancel_task', description='Stop local follow-up for a task. Does NOT remove Zotero items, withdraw website posts, or refund points.',
         inputSchema=schema(dict(task_id=dict(type='string')), ['task_id'])),
    dict(name='retry_task', description='Explicitly retry one stopped task through its existing account, evidence checks and budget.',
         inputSchema=schema(dict(task_id=dict(type='string')), ['task_id'])),
    dict(name='reconcile_tasks', description='Schedule fact reconciliation for the current account. Observation checks saved files and own website posts; authorized work may continue only after migration observation and original budget checks. observe_only does not enable continuation. Omitted task_ids selects eligible managed tasks, not unrelated website history.',
         inputSchema=schema(dict(task_ids=dict(type='array',items=dict(type='string'),minItems=1,maxItems=30),
                                 observe_only=dict(type='boolean')))),
    dict(name='archive_tasks', description='Archive ended records without deleting PDFs, posts or receipts. Pending acceptance and uncertain writes cannot be hidden. Returns changed and skipped results.',
         inputSchema=schema(dict(task_ids=dict(type='array',items=dict(type='string'),minItems=1,maxItems=30)),['task_ids'])),
    dict(name='restore_tasks', description='Restore archived records without restarting stopped tasks or resetting authorization.',
         inputSchema=schema(dict(task_ids=dict(type='array',items=dict(type='string'),minItems=1,maxItems=30)),['task_ids'])),
    dict(name='set_followup_paused', description='Pause or resume automatic follow-up at a safe checkpoint. Omitted task_ids applies to the current account. Resuming requires completed observation and never revives cancelled/closed work or expands budgets.',
         inputSchema=schema(dict(paused=dict(type='boolean'),task_ids=dict(type='array',items=dict(type='string'),minItems=1,maxItems=30)),['paused']))
]
for tool in TOOLS:
    readonly = tool['name'] in ('status', 'list_tasks', 'list_collections')
    tool['annotations'] = dict(readOnlyHint=readonly, destructiveHint=False,
                               idempotentHint=True, openWorldHint=True)


def submission_destination(arguments):
    """Resolve only an explicit target, with legacy collection calls retained.

    This checks the argument contract, not the filesystem or Zotero. The worker
    validates the selected destination before admitting a job.
    """
    mode = arguments.get('destination_mode')
    if 'destination_mode' not in arguments and 'collection' in arguments:
        mode = 'zotero'
    if mode not in ('local', 'zotero'):
        raise ValueError('invalid_destination_mode')
    if mode == 'local':
        if 'collection' in arguments:
            raise ValueError('invalid_destination_mode')
        folder = arguments.get('destination')
        if not isinstance(folder, str) or not folder.strip():
            raise ValueError('invalid_download_directory')
        return dict(destination_mode='local', destination=folder)
    if 'destination' in arguments:
        raise ValueError('invalid_destination_mode')
    collection = arguments.get('collection')
    if not isinstance(collection, str) or not collection.strip():
        raise ValueError('zotero_collection_required')
    return dict(destination_mode='zotero', zotero_collection=collection)


def validate_tool(name, arguments):
    tool = next((t for t in TOOLS if t['name'] == name), None)
    if not tool or not isinstance(arguments, dict):
        raise ValueError('invalid_tool')
    definition = tool['inputSchema']
    if set(arguments) - set(definition['properties']) or set(definition['required']) - set(arguments):
        raise ValueError('invalid_arguments')
    for key, value in arguments.items():
        field = definition['properties'][key]
        types = {'string':str, 'integer':int, 'boolean':bool, 'array':list}
        if type(value) is not types[field['type']]:
            raise ValueError('invalid_arguments')
        if 'enum' in field and value not in field['enum']:
            raise ValueError('invalid_arguments')
        if isinstance(value, str) and len(value) > 2048:
            raise ValueError('invalid_arguments')
        if type(value) is int and not field['minimum'] <= value <= field['maximum']:
            raise ValueError('invalid_arguments')
        if isinstance(value, list) and (not 1 <= len(value) <= field['maxItems'] or any(type(v) is not str or len(v) > 512 for v in value)):
            raise ValueError('invalid_arguments')
    if name == 'submit_dois':
        submission_destination(arguments)
        if 'request_id' in arguments and (len(arguments['dois'])!=1 or
                not re.fullmatch(r'[A-Za-z0-9]{4,20}',arguments['request_id'])):
            raise ValueError('invalid_arguments')


class LocalServer:
    def __new__(cls, path, callback):
        if os.name == 'nt':
            from windows_control import WindowsServer
            return WindowsServer(path, callback, validate_tool)
        return super().__new__(cls)

    def __init__(self, path, callback):
        self.path = Path(path)
        self.callback = callback
        outer = self
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(90)
                raw = self.rfile.readline(131073)
                if not raw:
                    return  # Connection-liveness probe, not an RPC request.
                try:
                    if len(raw) > 131072 or not raw.endswith(b'\n'):
                        raise ValueError('command_too_large')
                    command = json.loads(raw)
                    validate_tool(command.get('name'), command.get('arguments', {}))
                    response = outer.callback(command)
                except Exception:
                    response = dict(error='request_failed_or_not_authorized')
                try:
                    self.wfile.write(json.dumps(response, ensure_ascii=False).encode()+b'\n')
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Caller may leave after a timeout; never re-execute its command.
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Never unlink a pre-existing socket owned by a running app.
        if self.path.exists():
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(str(self.path))
            except ConnectionRefusedError:
                if stat.S_ISSOCK(self.path.lstat().st_mode) and self.path.lstat().st_uid == os.getuid():
                    self.path.unlink()
                else:
                    raise
            else:
                raise ValueError('control_socket_in_use')
            finally:
                probe.close()
        self.server = socketserver.UnixStreamServer(str(self.path), Handler)
        os.chmod(self.path, 0o600)
        self.thread = threading.Thread(target=lambda:self.server.serve_forever(poll_interval=.05), daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.path.unlink(missing_ok=True)


def call_app(path, name, arguments):
    validate_tool(name, arguments)
    if os.name == 'nt':
        from windows_control import call
        return call(path, name, arguments)
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(90)
        client.connect(str(path))
        client.sendall(json.dumps(dict(name=name, arguments=arguments)).encode()+b'\n')
        with client.makefile('rb') as stream:
            raw = stream.readline(1048577)
        if len(raw) > 1048576:
            raise ValueError('response_too_large')
        return json.loads(raw)


def rpc(message, call):
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
        return dict(jsonrpc='2.0', id=None, error=dict(code=-32600, message='Invalid Request'))
    if 'id' not in message:
        return None
    reply = dict(jsonrpc='2.0', id=message['id'])
    method = message.get('method')
    if method == 'initialize':
        version = message.get('params', {}).get('protocolVersion')
        reply['result'] = dict(protocolVersion=version if version in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25') else '2025-11-25',
                              capabilities=dict(tools={}), serverInfo=dict(name='wenxianqiao', version='0.2.0'))
    elif method == 'ping':
        reply['result'] = {}
    elif method == 'tools/list':
        reply['result'] = dict(tools=TOOLS)
    elif method == 'tools/call':
        params = message.get('params', {})
        try:
            validate_tool(params.get('name'), params.get('arguments', {}))
            result = call(params['name'], params.get('arguments', {}))
        except Exception:
            result = dict(error='app_unavailable_or_command_rejected')
        reply['result'] = dict(content=[dict(type='text', text=json.dumps(result, ensure_ascii=False))], isError=bool(result.get('error')))
    else:
        reply['error'] = dict(code=-32601, message='Method not found')
    return reply


def main(args):
    path = Path(args[0]) if args else DEFAULT_SOCKET
    while True:
        line = sys.stdin.buffer.readline(16385)
        if not line:
            return 0
        if len(line) > 16384:
            return 2
        try:
            reply = rpc(json.loads(line), lambda name, arguments:call_app(path, name, arguments))
        except Exception:
            reply = dict(jsonrpc='2.0', id=None, error=dict(code=-32700, message='Parse error'))
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=False), flush=True)
