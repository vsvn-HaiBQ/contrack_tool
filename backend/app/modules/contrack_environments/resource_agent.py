"""Authenticated read-only collector. Run on the actual host, outside backend containers."""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import ssl

if __package__:
    from .resource_probe import ProbeError, collect
else:
    from resource_probe import ProbeError, collect


def handler(config_path, token):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(25)
            super().setup()

        def log_message(self, *_args):
            pass  # Never log requests, authentication or database names.

        def do_POST(self):
            self.connection.settimeout(25)
            if not hmac.compare_digest(self.headers.get('Authorization', '').encode('utf-8'), ('Bearer ' + token).encode('utf-8')):
                return self.reply(401, {'message': 'Collector authentication failed.'})
            if self.path != '/collect':
                return self.reply(404, {'message': 'Unknown collector operation.'})
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 4096:
                    raise ValueError()
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict) or set(body) - {'resource', 'database'} or body.get('resource') not in ('server', 'database', 'repository'):
                    raise ValueError()
                if not isinstance(body.get('database', ''), str):
                    raise ValueError()
            except (ValueError, OSError):
                return self.reply(400, {'message': 'Invalid collection request.'})
            try:
                config = json.loads(Path(config_path).read_text(encoding='utf-8-sig'))
                result = collect(config, body['resource'], body.get('database', ''))
                return self.reply(200, result)
            except ProbeError as exc:
                return self.reply(422, {'message': str(exc)})
            except (OSError, ValueError, KeyError, TypeError):
                return self.reply(503, {'message': 'Collector host configuration is unavailable.'})

        def reply(self, status, value):
            data = json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--token-file', required=True)
    parser.add_argument('--listen', default='127.0.0.1')
    parser.add_argument('--port', default=3220, type=int)
    parser.add_argument('--certfile')
    parser.add_argument('--keyfile')
    args = parser.parse_args()
    token = Path(args.token_file).read_text(encoding='utf-8').strip()
    if len(token) < 32 or len(token) > 512 or not token.isascii() or any(c.isspace() for c in token):
        parser.error('Use a random ASCII token of 32-512 characters without whitespace.')
    if bool(args.certfile) != bool(args.keyfile):
        parser.error('certfile and keyfile must be supplied together.')
    server = ThreadingHTTPServer((args.listen, args.port), handler(args.config, token))
    if args.certfile:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.certfile, args.keyfile)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    print(f'Resource collector listening on {args.listen}:{args.port}', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
