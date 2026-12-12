"""Apply the Tanooki flight mod to your own Super Mario 3D Land ROM.

    python tools/sm3dl_patcher.py YourRom.3ds --target pc  --out dist
    python tools/sm3dl_patcher.py YourRom.3ds --target 3ds --out SD

Input: a decrypted ROM as .3ds, .cci or .cxi:
  European (CTR-P-AREP): PC and 3DS (the PC recomp only runs the European game)
  USA (CTR-P-AREE, Rev 1): 3DS
Every game file the mod changes is rebuilt from that ROM; nothing from Nintendo ships with the tool,
only the mod's own data in mod/ (flight poses, P-meter sound).

Output under --out:
  pc:  userdata/mods/0004000000053f00/romfs/...   (the PC recomp's mod folder; --out dist for a build)
  3ds: luma/titles/<title>/code.bin, exheader.bin, romfs/...  (0004000000053F00 EUR, 0004000000054000 USA)
       (Luma3DS game patching; copy luma/ to the SD card root and turn on
        "Enable game patching" in the Luma3DS configuration menu)
The 3DS game code patch is our own code only (mod/3ds/, built by tools/build_3ds_payload.py); it is
placed after the game's data and hooked in with branches, see place_payload.
"""
import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from cartridge import (ROM_TYPES, printable_ascii, read_at, read_cartridge, read_partition,  # noqa: E402
                       unpack_code, validate_decrypted_rom)
from mod_hooks import REGIONS  # noqa: E402
from romfs import RomFS  # noqa: E402

TITLE = REGIONS['eur']['title']  # the PC recomp's
# decompressed code.bin of the supported versions without a full-ROM check in cartridge.py
CODE_SHA256 = {'usa': 'c705711154b1c514d7a0b5d133fabff42834110b198bd4cf86397d0d1c1597e9'}  # Rev 1
# RomFS files the mod builders read
NEEDED = [
    'ObjectData/MarioAnimation.szs',
    'ObjectData/MarioRaccoonDogTailAnimation.szs',
    'StageData/*.szs',
    'LayoutData/CounterTimeLimitMini.szs',
    'LayoutData/PauseMenu.szs',  # its InitLayoutActor.byml, for the pause menu's P-sound icon
    'LocalizedData/*/LayoutData/Font.szs',
    'SoundData/RedPepperSound.bcsar',
]
MOD_FILES = [ROOT / 'mod' / 'anim' / 'flight.json', ROOT / 'mod' / 'anim' / 'flightb.json',
             ROOT / 'mod' / 'sound' / 'power-meter.adpcm.json']  # encoded from power-meter.wav
# (script, args) with {src} = the ROM's RomFS files, {out} = the mod RomFS being built
STEPS = [
    ('build_flight_anim.py', ['{src}', '{out}']),
    ('build_stage_fixes.py', ['{src}', '{out}']),
    ('build_p_meter_hud.py', ['{src}', '{out}']),
    ('build_p_sound.py', [str(ROOT / 'mod' / 'sound' / 'power-meter.wav'), '{out}', '{src}']),
]


PAYLOAD = ROOT / 'mod' / '3ds'
CODE_BASE = 0x100000
# the supported game's code layout (exheader): text, ro, data (address, pages, bytes), bss bytes;
# the text size is per version (REGIONS)
LAYOUT = {'text': (0x100000, 0x2a2, None), 'ro': (0x3a2000, 0x3f, 0x3ee50), 'data': (0x3e1000, 0x13, 0x129d4)}
BSS = 0x3d684
SVC_ADD = [0x70]  # svcControlProcessMemory, used by the loader


def log(msg):
    print(msg, flush=True)


def build_romfs(rom, out_romfs, verbose=False):
    """Extract what the mod needs from the ROM and build the mod's RomFS files into out_romfs.
    (The P-meter sound is switched on and off in game, from the icon on the pause menu.)"""
    missing = [str(p) for p in MOD_FILES if not p.is_file()]
    if missing:
        raise FileNotFoundError('Mod data missing: ' + ', '.join(missing))
    with tempfile.TemporaryDirectory(prefix='sm3dl-patch-') as tmp:
        src, out = os.path.join(tmp, 'src'), os.path.join(tmp, 'out')
        log('Reading the ROM...')
        with open(rom, 'rb') as s:
            _, parts = read_cartridge(s, os.fstat(s.fileno()).st_size)
            base, size, index = parts[0]
            _, _, regions = read_partition(s, base, size, index)
            got = RomFS(s, base + regions['RomFS'][0]).extract(src, NEEDED)
        log(f'  {len(got)} game files read')
        os.makedirs(out)
        for script, args in STEPS:
            log(f'Building {script[:-3].replace("build_", "")}...')
            cmd = [sys.executable, str(HERE / script)] + [a.format(src=src, out=out) for a in args]
            r = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))  # quiet under the GUI
            if verbose or r.returncode:
                sys.stdout.write(r.stdout)
                sys.stderr.write(r.stderr)
            if r.returncode:
                raise RuntimeError(f'{script} failed')
        n = 0
        for d, _, files in os.walk(out):
            for f in files:
                rel = os.path.relpath(os.path.join(d, f), out)
                dest = os.path.join(out_romfs, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copyfile(os.path.join(d, f), dest)
                n += 1
    log(f'  {n} mod files written to {out_romfs}')
    return n


def read_code(rom):
    """(exheader, decompressed code.bin) of the ROM's game partition."""
    with open(rom, 'rb') as s:
        _, parts = read_cartridge(s, os.fstat(s.fileno()).st_size)
        base, size, index = parts[0]
        _, _, regions = read_partition(s, base, size, index)
        exheader = bytearray(read_at(s, base + regions['ExHeader'][0], regions['ExHeader'][1]))
        exefs = base + regions['ExeFS'][0]
        directory = read_at(s, exefs, 512)
        for i in range(10):
            name, offset, length = struct.unpack_from('<8sII', directory, i * 16)
            if name.rstrip(b'\0') == b'.code':
                code = read_at(s, exefs + 512 + offset, length)
                break
        else:
            raise ValueError('The ROM has no game code')
    if exheader[0xD] & 1:
        code = unpack_code(code)
    if not code:
        raise ValueError('Could not unpack the game code')
    return exheader, bytearray(code)


def branch(at, to):
    return 0xea000000 | (((to - (at + 8)) >> 2) & 0xffffff)


def allow_svc(exheader, caps, svc):
    """Add svc to the ARM11 kernel capability descriptors at caps (28 words)."""
    idx, bit = divmod(svc, 24)
    words = [struct.unpack_from('<I', exheader, caps + 4 * i)[0] for i in range(28)]
    for i, d in enumerate(words):
        if d >> 27 == 0b11110 and (d >> 24) & 7 == idx:
            struct.pack_into('<I', exheader, caps + 4 * i, d | 1 << bit)
            return
    for i, d in enumerate(words):
        if d == 0xffffffff:
            struct.pack_into('<I', exheader, caps + 4 * i, 0xf0000000 | idx << 24 | 1 << bit)
            return
    raise ValueError('No free kernel capability slot for the SVC mask')


def check_rom(path):
    """(resolved path, region) of a supported ROM, or ValueError saying what is wrong."""
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in ROM_TYPES:
        raise ValueError('Choose a .3ds, .cci or .cxi file.')
    with open(path, 'rb') as s:
        try:
            _, parts = read_cartridge(s, os.fstat(s.fileno()).st_size)
            base, size, index = parts[0]
            header, _, _ = read_partition(s, base, size, index)
        except ValueError as e:
            raise ValueError('The file is not a readable Nintendo 3DS ROM.') from e
    product = printable_ascii(header[0x150:0x160])
    region = next((r for r, v in REGIONS.items() if v['product'] == product), None)
    if region is None:
        raise ValueError(f'This is not a supported Super Mario 3D Land ROM ({product}). Use the European '
                         '(CTR-P-AREP) or USA (CTR-P-AREE) game.')
    if region == 'eur':
        return validate_decrypted_rom(path), region
    try:
        _, code = read_code(path)
    except ValueError:
        code = b''
    if hashlib.sha256(code).hexdigest() != CODE_SHA256[region]:
        raise ValueError(f'The {REGIONS[region]["name"]} game code is not the supported version. Use a decrypted '
                         'dump of Rev 1 with no update installed.')
    return path, region


def place_payload(exheader, code, region='eur'):
    """Patch the game code with mod/3ds/<region>: returns (exheader, code.bin) for Luma3DS.

    Memory after the patch: the game's data, its .bss as explicit zeros (same addresses), then the
    payload at payload_base (code + data), then the payload's .bss, also as explicit zeros (the
    exheader's .bss size becomes 0). The loader in the unused end of the text pages makes the payload
    pages executable before the game's first call."""
    folder = PAYLOAD / region
    info = json.loads((folder / 'payload.json').read_text())
    payload = (folder / 'payload.bin').read_bytes()
    loader = (folder / 'loader.bin').read_bytes()
    for i, name in enumerate(['text', 'ro', 'data']):
        got = struct.unpack_from('<III', exheader, 0x10 + 0x10 * i)
        want = LAYOUT[name][:2] + (LAYOUT[name][2] or REGIONS[region]['text_size'],)
        if got != want:
            raise ValueError(f'Unexpected {name} layout in the exheader: {[hex(v) for v in got]}')
    if struct.unpack_from('<I', exheader, 0x3C)[0] != BSS:
        raise ValueError('Unexpected .bss size in the exheader')
    data_addr, _, data_size = LAYOUT['data']
    if len(code) != data_addr - CODE_BASE + 0x13000 or info['payload_base'] < data_addr + data_size + BSS:
        raise ValueError('Unexpected game code size')
    if len(payload) != info['bss_start'] - info['payload_base']:
        raise ValueError('mod/3ds/payload.bin does not match payload.json')

    def word(addr):
        return struct.unpack_from('<I', code, addr - CODE_BASE)[0]

    def put(addr, value):
        struct.pack_into('<I', code, addr - CODE_BASE, value)

    for h in info['hooks']:
        if word(h['addr']) != h['raw']:
            raise ValueError(f'Game code differs at {h["addr"]:#x} ({h["asm"]}): not the supported version')
    entry = info['entry']
    if word(entry['addr']) != entry['raw']:
        raise ValueError('Game code differs at its entry point: not the supported version')
    at = info['loader_addr'] - CODE_BASE
    if any(code[at:at + len(loader)]):
        raise ValueError('The loader area of the game code is not empty')

    code[at:at + len(loader)] = loader
    put(entry['addr'], branch(entry['addr'], info['loader_addr']))
    for h in info['hooks']:
        put(h['addr'], branch(h['addr'], h['tramp']))
    end = data_addr - CODE_BASE + data_size
    # The payload's .bss goes in as explicit zeros too: the kernel does not clear .bss on hardware
    # (the game's first call zeroes its own .bss, not ours), so it would hold leftover data.
    code = code[:end] + bytes(info['payload_base'] - (data_addr + data_size)) + payload
    code += bytes(info['bss_end'] - info['bss_start'])
    code += bytes(-len(code) & 0xfff)

    exheader = bytearray(exheader)
    exheader[0xD] &= ~1  # code.bin is not compressed
    # The text size counts the loader too: Luma3DS puts its RomFS redirection code (used for the
    # romfs/ folder) right after the text size in the same page, and would overwrite the loader.
    text_end = info['loader_addr'] + len(loader) - CODE_BASE
    struct.pack_into('<I', exheader, 0x18, (text_end + 7) & ~7)
    new_data = info['bss_end'] - data_addr
    struct.pack_into('<III', exheader, 0x30, data_addr, (new_data + 0xfff) >> 12, new_data)
    struct.pack_into('<I', exheader, 0x3C, 0)
    for caps in (0x370, 0x770):  # the ACI, and its copy in the AccessDesc
        if caps + 0x70 <= len(exheader):
            for svc in SVC_ADD:
                allow_svc(exheader, caps, svc)
    return bytes(exheader), bytes(code)


def build_3ds(rom, out, region='eur', verbose=False):
    title = out / 'luma' / 'titles' / REGIONS[region]['title']
    log('Patching the game code...')
    exheader, code = read_code(rom)
    exheader, code = place_payload(exheader, code, region)
    title.mkdir(parents=True, exist_ok=True)
    (title / 'code.bin').write_bytes(code)
    (title / 'exheader.bin').write_bytes(exheader)
    log(f'  code.bin ({len(code)} bytes) and exheader.bin written to {title}')
    build_romfs(rom, title / 'romfs', verbose)


def patch(rom, target, out, verbose=False):
    """Check the ROM and write the mod for target ('pc' or '3ds') under out. Returns the region."""
    log('Checking the ROM...')
    rom, region = check_rom(rom)
    log(f'  {REGIONS[region]["name"]} game ({REGIONS[region]["product"]})')
    if target == 'pc':
        if region != 'eur':
            raise ValueError('The PC version only runs the European game; patch this ROM for 3DS instead.')
        build_romfs(rom, out / 'userdata' / 'mods' / TITLE.lower() / 'romfs', verbose)
    else:
        build_3ds(rom, out, region, verbose)
    return region


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('rom', type=Path, help='decrypted ROM (.3ds, .cci or .cxi), European or USA')
    ap.add_argument('--target', choices=['pc', '3ds'], default='pc')
    ap.add_argument('--out', type=Path, required=True, help='output folder (see above)')
    ap.add_argument('-v', '--verbose', action='store_true', help='show every builder\'s output')
    a = ap.parse_args()
    try:
        patch(a.rom, a.target, a.out, a.verbose)
    except (OSError, ValueError, RuntimeError) as e:
        ap.exit(1, f'error: {e}\n')
    log('Done.')


if __name__ == '__main__':
    main()
