import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def call(path, body=None, headers=None, expected=200):
    h = dict(headers or {})
    if body is not None:
        h['Content-Type'] = 'application/json'
    req = Request(f'http://127.0.0.1:{PORT}' + path,
                  data=None if body is None else json.dumps(body).encode(), headers=h)
    try:
        with urlopen(req, timeout=10) as r:
            status, data, trace = r.status, json.load(r), r.headers.get('X-Request-ID')
    except HTTPError as r:
        status, data, trace = r.code, json.load(r), r.headers.get('X-Request-ID')
    assert status == expected, (path, status, data)
    assert trace, path
    return data


def wait_ready(proc, path):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError('Application exited')
        try:
            call(path)
            return
        except (OSError, AssertionError):
            time.sleep(1)
    raise RuntimeError('Readiness timeout')


def main():
    assert os.getuid() == 10001
    setup()
    proc = subprocess.Popen(COMMAND)
    try:
        wait_ready(proc, READY)
        checks()
        print('SMOKE: PASS', flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

PORT = 9991
READY = '/health/ready'
COMMAND = [sys.executable, '-m', 'uvicorn', 'api:app', '--app-dir', 'assistant_api', '--host', '127.0.0.1', '--port', str(PORT)]
KEY = 'ci-only-key'


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/v1/embeddings':
            data = {'object': 'list', 'model': body['model'], 'data': [{'object': 'embedding', 'index': 0, 'embedding': [1.0] + [0.0] * 1535}], 'usage': {'prompt_tokens': 1, 'total_tokens': 1}}
        elif self.path == '/v1/chat/completions':
            data = {'id': 'ci-mock', 'object': 'chat.completion', 'created': 0, 'model': body['model'], 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'Synthetic CI response'}}], 'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}}
        else:
            self.send_error(404)
            return
        raw = json.dumps(data).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def setup():
    import hashlib
    p = Path('/tmp/ci-clients.json')
    p.write_text(json.dumps([{'id': 'ci', 'sha256': hashlib.sha256(KEY.encode()).hexdigest(), 'query': ['support', 'portfolio'], 'retrieve': ['support'], 'generate': []}]))
    os.environ.update(OPENAI_API_KEY='ci-fake-not-a-secret', OPENAI_BASE_URL='http://127.0.0.1:9993/v1', RAG_DB_DIR='/data/db', RAG_CLIENTS_FILE=str(p), RAG_API_AUTH_ENABLED='true', RAG_RATE_LIMIT_ENABLED='false', ANONYMIZED_TELEMETRY='False')
    server = ThreadingHTTPServer(('127.0.0.1', 9993), Provider)
    Thread(target=server.serve_forever, daemon=True).start()


def checks():
    h = {'X-API-Key': KEY}
    body = {'mode': 'portfolio', 'query': 'Сколько проектов в портфолио?'}
    call('/query', body, expected=401)
    data = call('/query', body, h)
    assert data['strategy'] == 'count' and data['total'] == 5, data
    assert all(v == 0 for v in data['usage'].values())
    data = call('/retrieve', {'mode': 'support', 'query': 'RAG', 'sources': ['docs.txt']}, h)
    assert data['chunks'] and all(c['source'] == 'docs.txt' for c in data['chunks'])
    data = call('/query', {'mode': 'support', 'query': 'Как работает RAG Assistant?'}, h)
    assert data['answer'] == 'Synthetic CI response' and data['retrieved_sources'], data


if __name__ == '__main__':
    main()
