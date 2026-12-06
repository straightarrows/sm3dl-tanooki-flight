"""Build the flight animation mod: adds a "Flight" skeletal animation to Mario's animation archives.

Flight = FallSlowly with the leg bones replaced by the tucked-back pose in tools/flight_pose.py,
then any bones posed in Blender (re/anim/flight_pose_edit.json, from tools/bake_blend_pose.py)
replace their rotation slots with baked per-frame keys.
Everything else (arms, spine, head, tail) shares FallSlowly's own data, so the file only grows by
a few KB. The tail archive gets a "Flight" entry: FallSlowly's tail motion, with any baked tail bones
(json 'tail') replaced.

Output is a whole-file RomFS replacement (LayeredFS layout, as a 3DS Luma mod or this recomp's
userdata/mods/<title id>/romfs/ folder reads it):
  romfs/ObjectData/MarioAnimation.szs
  romfs/ObjectData/MarioRaccoonDogTailAnimation.szs

Run: python tools/build_flight_anim.py [romfs dir] [out romfs dir]
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cgfx_dict as D  # noqa: E402
from cgfx import CGFX  # noqa: E402
from flight_pose import LEG_TUCK, phase, slope, value  # noqa: E402
from szs_extract import yaz0  # noqa: E402

ROOT = os.path.normpath(os.path.join(HERE, '..'))
ROMFS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 're', 'full', 'romfs')
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    ROOT, 'dist', 'userdata', 'mods', '0004000000053f00', 'romfs')
BASE, NEW = b'FallSlowly', b'Flight'
SLOT = {'sx': 0, 'sy': 1, 'sz': 2, 'rx': 3, 'ry': 4, 'rz': 5, 'tx': 7, 'ty': 8, 'tz': 9}
KEYS = 8  # hermite keys per swaying curve (exact sine slopes, so 8 is plenty)
# The anims built, each from its own Blender bake (tools/bake_blend_pose.py writes
# re/anim/flight_pose_edit.json; copy it into the variant's folder). src/mod_flight.cpp picks one
# per takeoff: "Flight" (traditional SMB3, 75%) or "FlightB" (aggressive lean + propeller tail, 25%).
VARIANTS = [(b'Flight', os.path.join(ROOT, 're', 'anim', 'flight_mod_line', 'flight_pose_edit.json')),
            (b'FlightB', os.path.join(ROOT, 're', 'anim', 'flight_mod_aggressive', 'flight_pose_edit.json'))]


def load_edits(path):
    """'bones' (body) / 'tail' -> {bone: {slot: [radians per game frame 0..N]}}"""
    import json
    return json.load(open(path)) if os.path.exists(path) else {}
# pose of the archive being built (set by build()): procedural sway (TUCK) + baked Blender keys
TUCK, BAKED, POSED, FRAMES = {}, {}, set(), None


def use_pose(name, tuck, baked, frames=None):
    """frames: the new anim's own length (None = FallSlowly's)."""
    global NEW, TUCK, BAKED, POSED, FRAMES
    NEW, TUCK, BAKED, POSED, FRAMES = name, tuck, baked, set(tuck) | set(baked), frames


def replaced_slots(bone):
    return set(TUCK.get(bone, {})) | set(BAKED.get(bone, {}))


# --- NARC (in-place file replacement) -------------------------------------------------------

def narc_files(d):
    off = struct.unpack_from('<H', d, 12)[0]
    sec = {}
    for _ in range(3):
        tag, size = d[off:off + 4], struct.unpack_from('<I', d, off + 4)[0]
        sec[tag] = (off, size)
        off += size
    fo = sec[b'BTAF'][0]
    n = struct.unpack_from('<H', d, fo + 8)[0]
    fat = [struct.unpack_from('<II', d, fo + 12 + 8 * k) for k in range(n)]
    return sec, fat


def narc_replace(d, index, blob, align=0x80):
    sec, fat = narc_files(d)
    go = sec[b'GMIF'][0]
    img = go + 8
    files = [d[img + a:img + b] for a, b in fat]
    files[index] = blob
    body, newfat = bytearray(), []
    for f in files:
        body += b'\0' * (-len(body) % align)
        newfat.append((len(body), len(body) + len(f)))
        body += f
    body += b'\0' * (-len(body) % align)
    out = bytearray(d[:go])
    fo = sec[b'BTAF'][0]
    for k, (a, b) in enumerate(newfat):
        struct.pack_into('<II', out, fo + 12 + 8 * k, a, b)
    out += b'GMIF' + struct.pack('<I', 8 + len(body)) + body
    struct.pack_into('<I', out, 8, len(out))
    return bytes(out)


def narc_index(d, name):
    """Index of the file called `name` in the root folder."""
    sec, _ = narc_files(d)
    no = sec[b'BTNF'][0]
    sub, first, _ = struct.unpack_from('<IHH', d, no + 8)
    i, fid = no + 8 + sub, first
    while d[i]:
        n = d[i] & 0x7f
        if d[i + 1:i + 1 + n].decode() == name:
            return fid
        i += 1 + n + (2 if d[i] & 0x80 else 0)
        fid += 1
    raise KeyError(name)


# --- Yaz0 ------------------------------------------------------------------------------------

def yaz0_compress(src, header_tail=b'\0' * 8):
    out = bytearray(b'Yaz0' + struct.pack('>I', len(src)) + header_tail)
    table = {}  # 3-byte prefix -> recent positions
    pos, n = 0, len(src)
    while pos < n:
        code_at = len(out)
        out.append(0)
        code = 0
        for b in range(8):
            if pos >= n:
                break
            best_len, best_dist = 0, 0
            key = src[pos:pos + 3]
            if len(key) == 3:
                for p in reversed(table.get(key, ())):
                    dist = pos - p
                    if dist > 0x1000:
                        break
                    m = 3
                    lim = min(0x111, n - pos)
                    while m < lim and src[p + m] == src[pos + m]:
                        m += 1
                    if m > best_len:
                        best_len, best_dist = m, dist
                        if m == lim:
                            break
            if best_len >= 3:
                dist = best_dist - 1
                if best_len >= 0x12:
                    out += bytes((dist >> 8, dist & 0xff, best_len - 0x12))
                else:
                    out += bytes(((best_len - 2) << 4 | dist >> 8, dist & 0xff))
                step = best_len
            else:
                code |= 0x80 >> b
                out.append(src[pos])
                step = 1
            for q in range(pos, min(pos + step, n - 2)):
                lst = table.setdefault(src[q:q + 3], [])
                lst.append(q)
                if len(lst) > 16:
                    del lst[0]
            pos += step
        out[code_at] = code
    return bytes(out)


# --- CGFX editing ----------------------------------------------------------------------------

class Writer:
    """Appends structures to the end of a CGFX file; pointers are self-relative."""

    def __init__(self, data):
        self.d = bytearray(data)
        self.pad(16)

    def pad(self, a):
        self.d += b'\0' * (-len(self.d) % a)

    def alloc(self, size, align=4):
        self.pad(align)
        o = len(self.d)
        self.d += b'\0' * size
        return o

    def u32(self, o, v):
        struct.pack_into('<I', self.d, o, v & 0xffffffff)

    def f32(self, o, v):
        struct.pack_into('<f', self.d, o, v)

    def ptr(self, o, target):
        self.u32(o, target - o if target else 0)

    def string(self, s):
        o = self.alloc(len(s) + 1, 1)
        self.d[o:o + len(s)] = s
        return o

    def dict(self, entries):
        """entries: [(name bytes, name address, data address)] -> DICT address."""
        nodes = D.build([n for n, _, _ in entries])
        o = self.alloc(0x1c + 16 * len(entries), 4)
        self.d[o:o + 4] = b'DICT'
        self.u32(o + 4, 0x1c + 16 * len(entries))
        self.u32(o + 8, len(entries))
        for k, nd in enumerate(nodes):
            e = o + 0xc + 16 * k
            struct.pack_into('<IHH', self.d, e, nd[0], nd[1], nd[2])
            if k:
                _, na, da = entries[k - 1]
                self.ptr(e + 8, na)
                self.ptr(e + 12, da)
        return o

    def finish(self, data_block):
        self.pad(16)
        struct.pack_into('<I', self.d, 0xc, len(self.d))  # file size
        struct.pack_into('<I', self.d, data_block + 4, len(self.d) - data_block)  # DATA size
        return bytes(self.d)


def dict_entries(c, o):
    """[(name, name address, data address)] of a CGFX DICT, in order."""
    res = []
    for k in range(c.u32(o + 8)):
        e = o + 0x1c + 16 * k
        na = c.ptr(e + 8)
        res.append((c.d[na:c.d.index(b'\0', na)], na, c.ptr(e + 12)))
    return res


def sine_curve(w, mean, sway, ph, frames):
    """Float curve (one hermite segment, unquantized keys) for the swaying pose value."""
    seg_size = 0x14 + 16 * (KEYS + 1)
    cv = w.alloc(0x18 + seg_size, 4)
    seg = cv + 0x18
    w.f32(cv, 0.0)
    w.f32(cv + 4, frames)
    w.u32(cv + 8, 0)
    w.u32(cv + 0xc, 4)       # same curve flags as the game's own leg curves
    w.u32(cv + 0x10, 1)      # one segment
    w.ptr(cv + 0x14, seg)
    w.f32(seg, 0.0)
    w.f32(seg + 4, frames)
    w.u32(seg + 8, 0x8)      # hermite, unquantized (frame, value, in slope, out slope)
    w.u32(seg + 0xc, KEYS + 1)
    w.f32(seg + 0x10, 1.0 / frames)
    for i in range(KEYS + 1):
        f = frames * i / KEYS
        v, s = value(mean, sway, ph, f, frames), slope(mean, sway, ph, f, frames)
        struct.pack_into('<4f', w.d, seg + 0x14 + 16 * i, f, v, s, s)
    return cv


def baked_curve(w, vals, frames):
    """Hermite curve through one key per frame (loop-aware central-difference slopes)."""
    n = len(vals) - 1
    seg_size = 0x14 + 16 * (n + 1)
    cv = w.alloc(0x18 + seg_size, 4)
    seg = cv + 0x18
    w.f32(cv, 0.0)
    w.f32(cv + 4, frames)
    w.u32(cv + 8, 0)
    w.u32(cv + 0xc, 4)
    w.u32(cv + 0x10, 1)
    w.ptr(cv + 0x14, seg)
    w.f32(seg, 0.0)
    w.f32(seg + 4, frames)
    w.u32(seg + 8, 0x8)
    w.u32(seg + 0xc, n + 1)
    w.f32(seg + 0x10, 1.0 / frames)
    step = frames / n
    for i in range(n + 1):
        wrap = vals[n] - vals[0]  # 0, or a whole turn for a channel that spins
        a = vals[i - 1] if i else vals[n - 1] - wrap
        b = vals[i + 1] if i < n else vals[1] + wrap
        s = (b - a) / (2 * step)
        struct.pack_into('<4f', w.d, seg + 0x14 + 16 * i, step * i, vals[i], s, s)
    return cv


def leg_member(c, w, src, bone, frames):
    """Copy of the FallSlowly bone member at src with the LEG_TUCK / BAKED slots replaced."""
    m = w.alloc(0x34, 4)
    w.d[m:m + 0x34] = c.d[src:src + 0x34]
    w.ptr(m + 4, c.ptr(src + 4))  # bone name
    flags = c.u32(src)
    for i in range(10):  # re-point the kept curve slots from their new place
        if not (flags >> (6 + i) & 1) and c.u32(src + 0xc + 4 * i):
            w.ptr(m + 0xc + 4 * i, c.ptr(src + 0xc + 4 * i))
    for slot, (mean, sway) in TUCK.get(bone, {}).items():
        if slot in BAKED.get(bone, {}):
            continue
        i = SLOT[slot]
        so = m + 0xc + 4 * i
        if sway:
            flags &= ~(1 << (6 + i))
            w.ptr(so, sine_curve(w, mean, sway, phase(bone), frames))
        else:
            flags |= 1 << (6 + i)
            w.f32(so, value(mean, 0, 0, 0, frames))
    for slot, vals in BAKED.get(bone, {}).items():
        i = SLOT[slot]
        so = m + 0xc + 4 * i
        if max(vals) - min(vals) < 1e-4:
            flags |= 1 << (6 + i)
            w.f32(so, vals[0])
        else:
            flags &= ~(1 << (6 + i))
            w.ptr(so, baked_curve(w, vals, frames))
    w.u32(m, flags)
    return m


def add_anim(data, legs):
    """CGFX bytes with a NEW skeletal animation: BASE, with the leg bones replaced if `legs`."""
    c = CGFX.__new__(CGFX)
    c.d = data
    c.data = struct.unpack_from('<H', data, 6)[0]
    sec = c.data + 8 + 9 * 8
    anims = dict_entries(c, c.ptr(sec + 4))
    if any(n == NEW for n, _, _ in anims):
        raise SystemExit(f'{NEW.decode()} is already in this file')
    base = next(a for n, _, a in anims if n == BASE)
    frames = float(FRAMES or c.f32(base + 0x14))
    w = Writer(data)

    members = c.ptr(base + 0x1c)
    if legs:
        ents = []
        for n, na, ma in dict_entries(c, members):
            if n.decode() in POSED:
                ma = leg_member(c, w, ma, n.decode(), frames)
            ents.append((n, na, ma))
        members = w.dict(ents)

    hdr = w.alloc(0x28, 4)  # CANM header: copy of BASE's, own name, own member dict
    w.d[hdr:hdr + 0x28] = data[base:base + 0x28]
    name = w.string(NEW)
    w.ptr(hdr + 8, name)
    w.ptr(hdr + 0xc, c.ptr(base + 0xc))
    w.ptr(hdr + 0x1c, members)
    w.f32(hdr + 0x14, frames)
    w.u32(hdr + 0x20, 0)  # no user data
    w.u32(hdr + 0x24, 0)

    w.ptr(sec + 4, w.dict(anims + [(NEW, name, hdr)]))
    w.u32(sec, len(anims) + 1)
    return w.finish(c.data)


def check(data, legs):
    import tempfile
    with tempfile.NamedTemporaryFile(delete=False, suffix='.bcmdl') as t:
        t.write(data)
    try:
        c = CGFX(t.name)
    finally:
        os.unlink(t.name)
    o = c.ptr(c.data + 8 + 9 * 8 + 4)
    nodes = D.read_nodes(c.d, o)
    for nd in nodes[1:]:
        assert D.lookup(nodes, nd[3])[3] == nd[3], nd[3]
    new, base = c.skeletal_anim(NEW.decode()), c.skeletal_anim(BASE.decode())
    assert new['frames'] == (FRAMES or base['frames']) and new['loop'] == base['loop']
    if FRAMES:  # own length: every animated member must be rebuilt, or it would keep FallSlowly's timing
        timed = {n for n, tr in new['bones'].items() if not all(isinstance(v, float) for v in tr.values())}
        assert timed <= POSED, timed - POSED
    assert set(new['bones']) == set(base['bones'])
    assert not legs or set(BAKED) <= set(new['bones']), set(BAKED) - set(new['bones'])
    for bone, tr in new['bones'].items():
        if legs and bone in POSED:
            for slot, v in tr.items():
                if slot not in replaced_slots(bone):
                    assert v == base['bones'][bone][slot], (bone, slot)
            for slot, vals in BAKED.get(bone, {}).items():
                got = tr[slot]
                got = [got] * len(vals) if isinstance(got, float) else [k[1] for k in got[0][3]]
                assert max(abs(g - v) for g, v in zip(got, vals)) < 1e-4, (bone, slot)
        else:
            assert tr == base['bones'][bone], bone
    return len(nodes) - 1


def build(szs, inner, poses):
    """poses: [(anim name, procedural tuck, baked bones)], each added as its own animation."""
    raw = open(os.path.join(ROMFS, 'ObjectData', szs), 'rb').read()
    narc = yaz0(raw)
    idx = narc_index(narc, inner)
    _, fat = narc_files(narc)
    img = narc_files(narc)[0][b'GMIF'][0] + 8
    a, b = fat[idx]
    cg = narc[img + a:img + b]
    for pose in poses:
        use_pose(*pose)
        cg = add_anim(cg, bool(POSED))
    for pose in poses:  # check each after all are in
        use_pose(*pose)
        n = check(cg, bool(POSED))
    narc2 = narc_replace(narc, idx, cg)
    assert yaz0(yaz0_compress(narc2[:4096])) == narc2[:4096]
    out = yaz0_compress(narc2, raw[8:16])
    assert yaz0(out) == narc2
    dest = os.path.join(OUT, 'ObjectData', szs)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    open(dest, 'wb').write(out)
    print(f'{dest}: {inner} {b - a} -> {len(cg)} bytes, {n} animations, szs {len(raw)} -> {len(out)}')


if __name__ == '__main__':
    edits = [(name, load_edits(path)) for name, path in VARIANTS]
    build('MarioAnimation.szs', 'MarioAnimation.bcmdl', [(n, LEG_TUCK, e.get('bones', {})) for n, e in edits])
    build('MarioRaccoonDogTailAnimation.szs', 'MarioRaccoonDogTailAnimation.bcmdl',
          [(n, {}, e.get('tail', {})) for n, e in edits])
