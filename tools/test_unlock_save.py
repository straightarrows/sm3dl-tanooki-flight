"""Testing aid: open every course in a Super Mario 3D Land save (GameData.bin).

Every course record of each used slot becomes cleared (state 2, Mario clear, path open, all three
star coins), and the slot gets the opening, the World 2-8 and Special 1-8 opens and the world
interval demos marked as seen. The file's CRC is rewritten. A copy of the original is kept next to
it as GameData.bin.bak (only the first time).

The format is the one documented in re/champig-royale/include/formats/game_data.h; the course
record layout comes from the ROM's CourseList (ObjectData/GameSystemDataTable.szs).

Run: python tools/test_unlock_save.py <GameData.bin> [romfs dir]
"""
import os
import shutil
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_flight_anim import narc_files, narc_index  # noqa: E402
from szs_extract import yaz0  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
FILE_SIZE, VERSION, COMMON_SIZE, SLOT_SIZE, SLOT0 = 0x480c, 0x21, 11116, 0x983, 0x2b78
SLOT_HEAD = 128  # header fields, flags at +20, Mii at +24, saved time at +120
TYPES = {'KoopaCastle': 1, 'KoopaFortress': 2, 'KoopaBattleShip': 3, 'Championship': 4,
         'KinopioHousePresent': 5, 'KinopioHouseAlbum': 6, 'MysteryBox': 7, 'Dokan': 8, 'Empty': 10}
# record bits: star coins 0-2, path to the next stage open, Mario clear
REC_FLAGS = 0b11111
# slot bits: opening (0), world interval demos (4-11), World 2-8 open (12-18), Special 2-8 open (19-25)
SLOT_FLAGS = 1 | sum(1 << b for b in range(4, 26))


def byml(b):
    """Minimal BYML v1 reader (little endian): dicts, arrays, strings, ints, bools, floats."""
    assert b[:2] == b'YB'
    u32 = lambda o: struct.unpack_from('<I', b, o)[0]

    def table(o):
        n = u32(o) >> 8
        return [b[o + u32(o + 4 + 4 * i):].split(b'\0')[0].decode('shift_jis') for i in range(n)]

    keys, strs = table(u32(4)), table(u32(8)) if u32(8) else []

    def node(t, v):
        if t == 0xa0:
            return strs[v]
        if t == 0xc0:
            n = u32(v) >> 8
            ts = b[v + 4:v + 4 + n]
            vo = v + 4 + ((n + 3) & ~3)
            return [node(ts[i], u32(vo + 4 * i)) for i in range(n)]
        if t == 0xc1:
            n = u32(v) >> 8
            out = {}
            for i in range(n):
                e = v + 4 + 8 * i
                k = u32(e) & 0xffffff
                out[keys[k]] = node(b[e + 3], u32(e + 4))
            return out
        if t == 0xd2:
            return struct.unpack('<f', struct.pack('<I', v))[0]
        return v

    root = u32(12)
    return node(b[root], root)


def file_data(d, idx):
    sec, fat = narc_files(d)
    img = sec[b'GMIF'][0] + 8
    a, b = fat[idx]
    return d[img + a:img + b]


def course_types(romfs):
    d = yaz0(open(os.path.join(romfs, 'ObjectData', 'GameSystemDataTable.szs'), 'rb').read())
    doc = byml(file_data(d, narc_index(d, 'CourseList.byml')))
    return [TYPES.get(c.get('Type', 'Normal'), 0) for w in doc['Worlds'] for c in w['Course']]


def record_size(t):
    if t in (8, 10):
        return 0
    return 10 + (96 + 3 + 8 if t == 7 else 1 + 8 if t == 5 else 2)


def main():
    path = sys.argv[1]
    romfs = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, 're', 'full', 'romfs')
    types = course_types(romfs)
    assert SLOT_HEAD + sum(map(record_size, types)) + 36 == SLOT_SIZE, 'course list does not match the save'
    d = bytearray(open(path, 'rb').read())
    assert len(d) == FILE_SIZE and struct.unpack_from('<II', d, 4) == (VERSION, FILE_SIZE), 'not a GameData.bin'
    assert struct.unpack_from('<I', d, 0)[0] == zlib.crc32(bytes(d[4:])), 'CRC mismatch'
    done = 0
    for slot in range(3):
        base = SLOT0 + SLOT_SIZE * slot
        if not d[base + 24]:  # no Mii: an unused slot
            continue
        flags = struct.unpack_from('<I', d, base + 20)[0]
        struct.pack_into('<I', d, base + 20, flags | SLOT_FLAGS)
        o = base + SLOT_HEAD
        for t in types:
            n = record_size(t)
            if n:
                d[o] = 2
                rf = struct.unpack_from('<I', d, o + 1)[0]
                struct.pack_into('<I', d, o + 1, rf | REC_FLAGS)
            o += n
        done += 1
        print(f'slot {slot + 1}: {len(types)} courses opened')
    if not done:
        sys.exit('no used save slot: start a file in the game first')
    struct.pack_into('<I', d, 0, zlib.crc32(bytes(d[4:])))
    if not os.path.exists(path + '.bak'):
        shutil.copy2(path, path + '.bak')
    open(path, 'wb').write(d)
    print(f'{path} written (original kept as GameData.bin.bak)')


if __name__ == '__main__':
    main()
