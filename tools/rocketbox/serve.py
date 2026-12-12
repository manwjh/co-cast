#!/usr/bin/env python3
"""静态服务 + POST /write 收集浏览器导出的 GLB。"""
import http.server, os, sys, urllib.parse

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, '_out')
os.makedirs(OUT, exist_ok=True)


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=ROOT, **kw)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path != '/write':
            self.send_error(404)
            return
        q = urllib.parse.parse_qs(u.query)
        name = os.path.basename(q.get('name', ['out.glb'])[0])
        n = int(self.headers.get('Content-Length', 0))
        data = self.rfile.read(n)
        with open(os.path.join(OUT, name), 'wb') as f:
            f.write(data)
        self.send_response(200)
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'ok')

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8900
    http.server.ThreadingHTTPServer(('127.0.0.1', port), H).serve_forever()
