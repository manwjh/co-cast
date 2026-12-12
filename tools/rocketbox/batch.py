#!/usr/bin/env python3
"""把所有 Rocketbox 角色转成舞台可用的 GLB。"""
import concurrent.futures as cf
import pathlib
import os
import re
import shutil
import subprocess
import sys
import zipfile

ZIP = os.environ.get('ROCKETBOX_ZIP', os.path.expanduser('~/Downloads/Microsoft-Rocketbox-master.zip'))
WORK = os.path.join(os.path.dirname(__file__), '_work')
OUT = os.path.join(os.path.dirname(__file__), '_out')
os.makedirs(OUT, exist_ok=True)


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


def one(item, port):
    (cat, name), fbx = item
    sid = slug(cat, name)
    dest = os.path.join(WORK, sid)
    if os.path.exists(os.path.join(OUT, sid + '.glb')):
        return sid, 'skip'
    subprocess.run(['python3', 'prep.py', ZIP, f'{cat}/{name}', dest], check=True,
                   stdout=subprocess.DEVNULL)
    env = dict(os.environ, RB_PORT=str(port))
    r = subprocess.run(['python3', 'run.py', f'rbwork/{sid}', sid, fbx], env=env,
                       capture_output=True, text=True, cwd=str(pathlib.Path(__file__).parent))
    if not os.path.exists(f'/tmp/avatar-check/out/{sid}.glb'):
        return sid, 'convert-fail ' + (r.stdout[-200:] if r.stdout else '')
    subprocess.run(['python3', 'patch.py', f'out/{sid}.glb', f'{OUT}/{sid}.glb', dest,
                    f'{dest}/manifest.json'], check=True, stdout=subprocess.DEVNULL)
    shutil.rmtree(dest, ignore_errors=True)
    return sid, os.path.getsize(f'{OUT}/{sid}.glb') // 1024


def main():
    items = chars()
    print(len(items), 'characters')
    ports = [9401, 9402, 9403, 9404]
    done = 0
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(one, it, ports[i % 4]): it for i, it in enumerate(items)}
        for f in cf.as_completed(futs):
            sid, info = f.result()
            done += 1
            print(f'[{done}/{len(items)}] {sid}: {info}', flush=True)


if __name__ == '__main__':
    main()
