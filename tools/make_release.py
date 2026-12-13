"""Build the release zip of the Tanooki flight patcher, then check that nothing in it came from the game.

    python tools/make_release.py 1.0 [--check-against re/full]

Ships only our own files: the patcher (tools/), the flight poses and P-meter sound (mod/), the 3DS
payload (mod/3ds/eur, mod/3ds/usa) and the release readme. The player's ROM supplies everything else.

The check reads the game files from --check-against (an extracted ROM: code.bin + romfs/, the szs
archives are decompressed) and fails if any shipped file shares a run of 48 bytes or more with them.
"""
import argparse
import hashlib
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from szs_extract import yaz0  # noqa: E402

TOOLS = ['sm3dl_patcher.py', 'sm3dl_patcher_gui.py', 'cartridge.py', 'mod_hooks.py', 'romfs.py',
         'build_flight_anim.py', 'build_stage_fixes.py', 'build_p_meter_hud.py', 'build_p_sound.py',
         'bcsar.py', 'cgfx.py', 'cgfx_dict.py', 'flight_pose.py', 'szs_extract.py']
MOD = ['anim/flight.json', 'anim/flightb.json', 'sound/power-meter.wav', 'sound/power-meter.adpcm.json',
       '3ds/eur/loader.bin', '3ds/eur/payload.bin', '3ds/eur/payload.json',
       '3ds/usa/loader.bin', '3ds/usa/payload.bin', '3ds/usa/payload.json']
LAUNCHER = """@echo off
rem Opens the Tanooki flight patcher. Needs Python 3.10 or newer (python.org, tick "Add to PATH").
cd /d "%~dp0"
where py >nul 2>nul && (py -3 tools\\sm3dl_patcher_gui.py & goto :eof)
where python >nul 2>nul && (python tools\\sm3dl_patcher_gui.py & goto :eof)
echo Python 3 was not found. Install it from https://www.python.org/downloads/ and run this again.
pause
"""
WIN = 48   # shortest shared run that is always found
STEP = 16  # game data is sampled every STEP bytes, so shipped windows are WIN - STEP + 1 long
KEY = WIN - STEP + 1
# a file path or identifier the patcher looks up in the ROM (e.g. ObjectData/MarioAnimation.szs) is a
# name, not game content: windows made only of these characters are not checked
NAME = re.compile(rb'[A-Za-z0-9_./*-]+')


def stage(version):
    name = f'SM3DL-Tanooki-Flight-v{version}'
    out = ROOT / 'release' / name
    if out.exists():
        shutil.rmtree(out)
    for f in TOOLS:
        dst = out / 'tools' / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / f, dst)
    for f in MOD:
        dst = out / 'mod' / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / 'mod' / f, dst)
    shutil.copyfile(ROOT / 'docs' / 'RELEASE_README.txt', out / 'README.txt')
    (out / 'Tanooki Flight Patcher.cmd').write_text(LAUNCHER.replace('\n', '\r\n'), newline='')
    return out


def shipped_windows(folder):
    """{window bytes: file} for every KEY-byte window of every shipped file that is not near-constant."""
    windows = {}
    for p in sorted(folder.rglob('*')):
        if p.is_file():
            d = p.read_bytes()
            rel = p.relative_to(folder).as_posix()
            for i in range(len(d) - KEY + 1):
                w = d[i:i + KEY]
                if len(set(w)) >= 8 and not NAME.fullmatch(w):
                    windows.setdefault(w, rel)
    return windows


def game_blobs(base):
    yield 'code.bin', (base / 'code.bin').read_bytes()
    for p in sorted((base / 'romfs').rglob('*')):
        if p.is_file():
            d = p.read_bytes()
            rel = p.relative_to(base).as_posix()
            yield rel, d
            if d[:4] == b'Yaz0':
                yield rel + ' (decompressed)', yaz0(d)


def check(folder, base):
    windows = shipped_windows(folder)
    print(f'Checking {len(windows)} windows of the release against {base}...', flush=True)
    hits = {}
    for name, d in game_blobs(base):
        for i in range(0, len(d) - KEY + 1, STEP):
            f = windows.get(d[i:i + KEY])
            if f:
                hits.setdefault(f, set()).add(name)
    for f, names in sorted(hits.items()):
        print(f'  {f} shares data with {", ".join(sorted(names)[:5])}')
    return not hits


def zip_folder(folder):
    z = folder.parent / (folder.name + '.zip')
    with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(folder.rglob('*')):
            if p.is_file():
                zf.write(p, (Path(folder.name) / p.relative_to(folder)).as_posix())
    return z


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('version')
    ap.add_argument('--check-against', type=Path, default=ROOT / 're' / 'full')
    a = ap.parse_args()
    folder = stage(a.version)
    if not check(folder, a.check_against):
        sys.exit('error: the release contains game data, not zipped')
    z = zip_folder(folder)
    print(f'{z} ({z.stat().st_size} bytes) sha256 {hashlib.sha256(z.read_bytes()).hexdigest()}')


if __name__ == '__main__':
    main()
