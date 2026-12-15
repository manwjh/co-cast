#!/usr/bin/env python3
"""把所有 Rocketbox 角色转成舞台可用的 GLB。"""
import concurrent.futures as cf
import os
import re
import shutil
import subprocess
import sys
import threading
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
ZIP = os.environ.get('ROCKETBOX_ZIP', os.path.expanduser('~/Downloads/Microsoft-Rocketbox-master.zip'))
WORK, OUT = os.path.join(BASE, '_work'), os.path.join(BASE, '_out')
os.makedirs(OUT, exist_ok=True)
_local, _ports = threading.local(), iter([9401, 9402, 9403, 9404])


def chars():
    z = zipfile.ZipFile(ZIP)
    seen = {}
    for n in z.namelist():
        p = n.split('/')
        if len(p) > 6 and p[1] == 'Assets' and p[2] == 'Avatars' and p[5] == 'Export' and n.endswith('_facial.fbx'):
            seen[(p[3], p[4])] = n[len(f'Microsoft-Rocketbox-master/Assets/Avatars/{p[3]}/{p[4]}/'):]
    return sorted(seen.items())


def slug(cat, name):
    return ('rb-' + re.sub(r'[^a-z0-9]+', '-', name.lower())).strip('-')


def one(item):
    (cat, name), fbx = item
    sid = slug(cat, name)
    dest = os.path.join(WORK, sid)
    if os.path.exists(os.path.join(OUT, sid + '.glb')):
        return sid, 'skip'
    subprocess.run([sys.executable, 'prep.py', ZIP, f'{cat}/{name}', dest],
                   check=True, stdout=subprocess.DEVNULL, cwd=BASE)
    env = dict(os.environ, RB_PORT=str(_local.port))
    r = subprocess.run([sys.executable, 'run.py', f'_work/{sid}', sid, fbx],
                       env=env, capture_output=True, text=True, cwd=BASE)
    if r.returncode or not r.stdout.rstrip().endswith('OK') or not os.path.exists(f'{OUT}/{sid}.glb'):
        return sid, 'convert-fail ' + (r.stdout[-200:] if r.stdout else '')
    subprocess.run([sys.executable, 'patch.py', f'{OUT}/{sid}.glb', f'{OUT}/{sid}.glb', dest,
                    f'{dest}/manifest.json'], check=True, stdout=subprocess.DEVNULL, cwd=BASE)
    shutil.rmtree(dest, ignore_errors=True)
    return sid, os.path.getsize(f'{OUT}/{sid}.glb') // 1024


def main():
    items = chars()
    print(len(items), 'characters')
    done = 0
    with cf.ThreadPoolExecutor(max_workers=4, initializer=lambda: setattr(_local, 'port', next(_ports))) as ex:
        futs = {ex.submit(one, it): it for it in items}
        for f in cf.as_completed(futs):
            sid, info = f.result()
            done += 1
            print(f'[{done}/{len(items)}] {sid}: {info}', flush=True)


if __name__ == '__main__':
    main()
