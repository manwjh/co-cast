#!/usr/bin/env python3
"""用 CDP 跑 convert.html，等页面把 GLB POST 回来。

用法: run.py <dir> <name> <fbx> [base_url]
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
PORT = int(os.environ.get('RB_PORT', '9333'))


async def run(dir_, name, fbx, base):
    import websockets

    prof = tempfile.mkdtemp(prefix='rbc-')
    url = f'{base}/convert3.html?dir={dir_}&name={name}&fbx={fbx}'
    proc = subprocess.Popen(
        [CHROME, '--headless=new', '--no-sandbox', '--use-angle=swiftshader',
         '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--hide-scrollbars',
         '--user-data-dir=' + prof, '--remote-debugging-port=%d' % PORT, url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    ws_url = None
    for _ in range(40):
        await asyncio.sleep(0.25)
        try:
            targets = json.load(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json'))
            for t in targets:
                if t.get('type') == 'page' and 'convert' in t.get('url', ''):
                    ws_url = t['webSocketDebuggerUrl']
                    break
            if ws_url:
                break
        except Exception:
            continue
    if not ws_url:
        proc.terminate()
        return None, 'no target'

    out = None
    try:
        async with websockets.connect(ws_url, max_size=64 * 1024 * 1024) as ws:
            mid = 0

            async def call(method, params=None):
                nonlocal mid
                mid += 1
                await ws.send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=120))
                    if msg.get('id') == mid:
                        return msg

            async def ev(expr):
                r = await call('Runtime.evaluate', {'expression': expr, 'returnByValue': True, 'awaitPromise': False})
                return r.get('result', {}).get('result', {}).get('value')

            deadline = time.time() + 240
            state = None
            while time.time() < deadline:
                await asyncio.sleep(0.3)
                state = await ev('window.__state || (document.title)')
                if state in ('ready', 'fail'):
                    break
            out = await ev('window.__bytes || null')
            if out is None:
                import os
                out = os.path.exists(os.path.join(os.path.dirname(__file__), '_out') + '/%s.glb' % name) or None
            log = await ev("(document.getElementById('out')||{}).textContent")
            return (out, log) if state == 'ready' else (None, log)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == '__main__':
    dir_, name, fbx = sys.argv[1], sys.argv[2], sys.argv[3]
    base = sys.argv[4] if len(sys.argv) > 4 else 'http://127.0.0.1:8900'
    bytes_, log = asyncio.run(run(dir_, name, fbx, base))
    print(log or '')
    print('OK' if bytes_ else 'FAIL')
