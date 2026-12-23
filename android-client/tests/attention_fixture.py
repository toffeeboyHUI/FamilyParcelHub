"""Synthetic loopback only for explicit per-account query contract. No platform calls."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import json

state = {'case': 'normal', 'posts': 0, 'bad_hops': 0, 'auth': [], 'origins': [], 'paths': []}


def feed():
    return {'schema_version': 1, 'generated_at': '2026-10-24T06:00:00Z', 'interval': 900,
            'parcels': [{'id': 'synthetic-pending', 'title': '合成取件包裹', 'status': 'pending', 'pickup_code': '73341010', 'events': []}],
            'accounts': [{'id': 'synthetic-retry', 'provider': 'jd', 'phone_id': 'synthetic-phone', 'has_credentials': True,
                          'status': 'upstream', 'login_state': {'kind': 'authenticated'}}],
            'phones': [{'id': 'synthetic-phone', 'owner': '合成家人', 'phone': '19900000001'}]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, payload, headers=None):
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == '/qa/reset':
            state.update(case=parse_qs(url.query).get('case', ['normal'])[0], posts=0, bad_hops=0, auth=[], origins=[], paths=[])
            return self.reply(200, {'ok': True})
        if url.path == '/qa/state':
            return self.reply(200, state)
        if url.path == '/feed':
            return self.reply(200, feed())
        if url.path == '/bad-hop':
            state['bad_hops'] += 1
            return self.reply(200, {'ok': True})
        return self.reply(404, {'detail': 'synthetic only'})

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length', '0')))
        state['posts'] += 1
        state['auth'].append(self.headers.get('Authorization', ''))
        state['origins'].append(self.headers.get('Origin', ''))
        state['paths'].append(self.path)
        mode = state['case']
        if mode == 'redirect':
            return self.reply(302, {}, {'Location': '/bad-hop'})
        if mode == 'forbidden':
            return self.reply(403, {'detail': 'synthetic denied'})
        if mode == 'auth':
            return self.reply(409, {'detail': 'synthetic verification'})
        if mode == 'invalid':
            return self.reply(200, {'ok': True, 'status': 'completed', 'accepted': True})
        if mode == 'false_accept':
            return self.reply(200, {'ok': True, 'status': 'started', 'accepted': False})
        result = mode if mode in ('queued', 'coalesced', 'cooldown') else 'started'
        return self.reply(200, {'ok': True, 'status': result, 'accepted': result in ('started', 'queued'),
                               'retry_after_seconds': 60 if result == 'cooldown' else 0})


ThreadingHTTPServer(('127.0.0.1', 18810), Handler).serve_forever()
