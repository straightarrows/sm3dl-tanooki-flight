"""Stage data fixes for the Tanooki flight mod (3DS-native, LayeredFS romfs files).

Flying opens up parts of levels that were never meant to be reached. Some stages
put invisible DeathArea walls just out of normal reach; these kill a flying player
for no visible reason. Each fix moves one area far below the level, where nothing
can touch it. The BYML is patched in place (only the float value changes), so the
file keeps its layout and works with the game's own loader.

  3-4 MountainRopeStage, DeathArea l_id 81: a wall at z 8450 on the camera side
      (x 8625 +- 6000, scale 12 x 15.6 x 1). The floor DeathArea (l_id 11) still
      catches falls.
  3-4 DeathArea l_id 77: a mid-air box beside the warp cube, camera side
      (x 14625 +- 3900, y 750..4050, z 3750 +- 1500).
  3-4 DeathArea l_id 78: a thin wall at x 19650 (y -7600 up, z -1075 +- 8000).
  Bowser castles KoopaSecondStage (World 5's in the flight log) DeathArea l_id 43
      and KoopaFirstStage l_id 33: a flat plane ~2900 above the Bowser arena
      (y 2957 / 2932, 200 thick, x/z +-5000 around the goal tower). Flying up
      over the fight killed him. The lava floor (l_id 48 / 70) still catches falls.
  7-3 RopeClimbStage: every DeathArea above the pit floors, which blocked flying across the
      chasm before the last climb: l_id 10 / 11 (boxes y -2400..1600 at x 2250 / 5850),
      30 / 31 / 32 (tilted plates at y 1550), 39 (a pillar y -2550..13450 at x -2075).
      The floors l_id 0 (top y -1175), 19 and 21 (top y 75) still catch falls.
  7-4 InsideClockStage: the ceiling slab l_id 5 (y 1700..2700), the inner walls 23 / 29 / 30
      between the left and right halves (y -1100..8900), and the small mid-air boxes
      34 / 35 / 36 / 37 (y ~1000..3300). The floor l_id 3 (top y 450) and the outer walls
      19..22 stay.
  (Areas are boxes from pos_y up by 1000 * scale_y, +- 500 * scale_x / scale_z around pos.)

Run: python tools/build_stage_fixes.py [romfs dir] [out romfs dir]
"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_flight_anim import narc_index, narc_replace, yaz0_compress  # noqa: E402
from szs_extract import yaz0  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
ROMFS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 're', 'full', 'romfs')
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    ROOT, 'dist', 'userdata', 'mods', '0004000000053f00', 'romfs')

# (stage archives, area name, l_id)
FIXES = [
    (['MountainRopeStageMap1', 'MountainRopeStageMap2'], 'DeathArea', 81),
    (['MountainRopeStageMap1', 'MountainRopeStageMap2'], 'DeathArea', 77),
    (['MountainRopeStageMap1', 'MountainRopeStageMap2'], 'DeathArea', 78),
    (['KoopaSecondStageMap1', 'KoopaSecondStageMap2', 'KoopaSecondStageMap3'], 'DeathArea', 43),
    (['KoopaFirstStageMap1', 'KoopaFirstStageMap2', 'KoopaFirstStageMap3'], 'DeathArea', 33),
] + [(['RopeClimbStageMap1', 'RopeClimbStageMap2'], 'DeathArea', i) for i in (10, 11, 30, 31, 32, 39)] \
  + [(['InsideClockStageMap1'], 'DeathArea', i) for i in (5, 23, 29, 30, 34, 35, 36, 37)]
BURY_Y = -100000.0


def byml_dicts(b):
    """Yield (offset, {key: (type, value, value offset)}) for every dictionary node."""
    assert b[:2] == b'YB'
    u32 = lambda o: struct.unpack_from('<I', b, o)[0]

    def strtab(o):
        n = u32(o) >> 8
        offs = [u32(o + 4 + 4 * i) for i in range(n + 1)]
        return [b[o + offs[i]:b.index(b'\0', o + offs[i])].decode('latin1') for i in range(n)]

    keys, strs = strtab(u32(4)), strtab(u32(8))
    seen = set()

    def walk(o):
        if o in seen:
            return
        seen.add(o)
        t, n = b[o], u32(o) >> 8
        if t == 0xc0:
            base = o + 4 + ((n + 3) & ~3)
            for i in range(n):
                if b[o + 4 + i] in (0xc0, 0xc1):
                    yield from walk(u32(base + 4 * i))
        elif t == 0xc1:
            d = {}
            for i in range(n):
                p = o + 4 + 8 * i
                x = u32(p)
                tt, v = x >> 24, u32(p + 4)
                d[keys[x & 0xffffff]] = (tt, strs[v] if tt == 0xa0 else v, p + 4)
            yield o, d
            for tt, v, p in d.values():
                if tt in (0xc0, 0xc1):
                    yield from walk(v)

    yield from walk(u32(12))


def fix_byml(b, name, l_id):
    b = bytearray(b)
    hits = 0
    for _, d in byml_dicts(bytes(b)):
        if d.get('name', (0, None))[1] == name and d.get('l_id', (0, None))[1] == l_id:
            t, _, p = d['pos_y']
            assert t == 0xd2
            struct.pack_into('<f', b, p, BURY_Y)
            hits += 1
    return bytes(b), hits


def main():
    from build_flight_anim import narc_files
    per_stage = {}
    for stages, name, l_id in FIXES:
        for stage in stages:
            per_stage.setdefault(stage, []).append((name, l_id))
    for stage, fixes in per_stage.items():
        src = os.path.join(ROMFS, 'StageData', stage + '.szs')
        raw = open(src, 'rb').read()
        narc = yaz0(raw)
        assert narc[:4] == b'NARC', narc[:4]
        idx = narc_index(narc, 'StageData.byml')
        sec, fat = narc_files(narc)
        img = sec[b'GMIF'][0] + 8
        a, e = fat[idx]
        byml = narc[img + a:img + e]
        for name, l_id in fixes:
            byml, hits = fix_byml(byml, name, l_id)
            assert hits, f'{stage}: {name} {l_id} not found'
            print(f'{stage}: {name} l_id {l_id} moved to y {BURY_Y:.0f} ({hits} entries)')
        out = narc_replace(narc, idx, byml)
        dst = os.path.join(OUT, 'StageData', stage + '.szs')
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'wb').write(yaz0_compress(out, raw[8:16]))


if __name__ == '__main__':
    main()
