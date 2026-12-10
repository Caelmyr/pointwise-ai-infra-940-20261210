"""Loopback-friendly operator HTTP API for the same stored objects."""
import json
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import app

MAX_BODY = 64 * 1024


class RackHTTPServer(ThreadingHTTPServer):
    def __init__(self, address, database):
        self.database = database
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = 'RackCache/1'

    def send_json(self, status, result):
        payload = json.dumps(result, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/healthz':
            self.send_json(200, {'status': 'ok', 'service': 'rackcache'})
        elif path == '/routes':
            self.send_json(200, {'get': ['/healthz', '/routes'],
                                 'post': [f'/api/{name}' for name in sorted(app.OPERATIONS)]})
        else:
            self.send_json(404, {'error': 'unknown route'})

    def do_POST(self):
        path = urlsplit(self.path).path
        command = path.removeprefix('/api/')
        if not path.startswith('/api/') or command not in app.OPERATIONS:
            self.send_json(404, {'error': 'unknown route'})
            return
        try:
            size = int(self.headers.get('Content-Length', ''))
            limit = 4 * 1024 * 1024 if command == 'bundle-in' else MAX_BODY
            if not 1 <= size <= limit:
                raise ValueError('request body size outside allowed range')
            data = app.load_arguments(self.rfile.read(size).decode('utf-8'))
            with closing(app.connect(self.server.database)) as db:
                result = app.call(db, command, data)
        except (ValueError, UnicodeError) as error:
            self.send_json(400, {'error': str(error)})
            return
        self.send_json(200, result)
