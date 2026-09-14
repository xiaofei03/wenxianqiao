"""Authenticated Windows loopback IPC. Descriptor protected by user DPAPI + ACL.

Not HTTP, no browser Origin, public listener, pickle, credentials or arbitrary code.
The existing application callback still enforces current GUI authorization/budget.
"""
import hmac
import json
from pathlib import Path
import secrets
import socket
import socketserver
import threading
from platform_runtime import lock_file, load_private_json, save_private_json


class WindowsServer:
    def __init__(self, path, callback, validate):
        self.path = Path(str(path) + '.dpapi')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = Path(str(path) + '.lock').open('a')
        self.server = None
        try:
            lock_file(self.lock)
            token = secrets.token_hex(32)
            class Handler(socketserver.StreamRequestHandler):
                def handle(self):
                    self.request.settimeout(2)
                    try:
                        raw = self.rfile.readline(131073)
                        if len(raw) > 131072 or not raw.endswith(b'\n'):
                            return
                        command = json.loads(raw)
                        given = command.pop('token', None)
                        if type(given) is not str or not hmac.compare_digest(given, token):
                            return
                        if set(command) != {'name', 'arguments'}:
                            return
                        validate(command['name'], command['arguments'])
                        self.request.settimeout(90)
                        response = callback(command)
                        body = json.dumps(response, ensure_ascii=False).encode('utf-8')
                        if len(body) > 1048576:
                            body = b'{"error":"response_too_large"}'
                        self.wfile.write(body + b'\n')
                    except Exception:
                        # Never expose callback exceptions or raw incoming data.
                        return
            self.server = socketserver.TCPServer(('127.0.0.1', 0), Handler)
            save_private_json(self.path, dict(port=self.server.server_address[1], token=token), encrypted=True)
            self.thread = threading.Thread(target=lambda:self.server.serve_forever(poll_interval=.05), daemon=True)
            self.thread.start()
        except Exception:
            if self.server:
                self.server.server_close()
            self.lock.close()
            raise

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.path.unlink(missing_ok=True)
        self.lock.close()


def call(path, name, arguments):
    info = load_private_json(Path(str(path) + '.dpapi'), encrypted=True)
    if (type(info.get('port')) is not int or not 1 <= info['port'] <= 65535
            or type(info.get('token')) is not str or len(info['token']) != 64):
        raise ValueError('invalid_control_descriptor')
    with socket.create_connection(('127.0.0.1', info['port']), timeout=90) as client:
        client.sendall(json.dumps(dict(token=info['token'], name=name, arguments=arguments)).encode('utf-8')+b'\n')
        with client.makefile('rb') as stream:
            raw = stream.readline(1048577)
        if not raw.endswith(b'\n') or len(raw) > 1048576:
            raise ValueError('invalid_control_response')
        return json.loads(raw)
