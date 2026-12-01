"""Minimal CGFX (3DS .bcmdl/.bcres) reader: dictionaries, skeletons, skeletal animations."""
import struct

class CGFX:
    def __init__(self, path):
        self.d = open(path, 'rb').read()
        assert self.d[:4] == b'CGFX'
        self.data = struct.unpack_from('<H', self.d, 6)[0]
    def u32(self, o): return struct.unpack_from('<I', self.d, o)[0]
    def f32(self, o): return struct.unpack_from('<f', self.d, o)[0]
    def ptr(self, o):  # self-relative offset
        v = self.u32(o); return (o + v) & 0xffffffff if v else 0  # 32-bit wrap: offsets may point back
    def cstr(self, o): return self.d[o:self.d.index(b'\0', o)].decode()
    def dict(self, o):
        if not o: return []
        assert self.d[o:o+4] == b'DICT', self.d[o:o+4]
        return [(self.cstr(self.ptr(e + 8)), self.ptr(e + 12))
                for e in (o + 0x1c + k * 16 for k in range(self.u32(o + 8)))]
    def section(self, i):
        o = self.data + 8 + i * 8
        return self.dict(self.ptr(o + 4)) if self.u32(o) else []

    # --- skeletal animations ---
    SLOTS = ['sx', 'sy', 'sz', 'rx', 'ry', 'rz', 'rw', 'tx', 'ty', 'tz']

    def curve(self, cv):
        """Float curve -> list of segments (start, end, interp, keys[(frame, value, in, out)])."""
        start, end = self.f32(cv), self.f32(cv + 4)
        nseg = self.u32(cv + 0x10)
        segs = []
        for s in range(nseg):
            so = self.ptr(cv + 0x14 + 4 * s)
            sf, ef, fl = self.f32(so), self.f32(so + 4), self.u32(so + 8)
            quant, interp = fl >> 5 & 7, fl >> 2 & 7
            if fl & 1:  # constant segment
                segs.append((sf, ef, 'const', [(sf, self.f32(so + 12), 0, 0)])); continue
            n = self.u32(so + 12); k = so + 0x14; keys = []
            if quant == 0:
                for i in range(n):
                    f, v, a, b = struct.unpack_from('<4f', self.d, k + 16 * i); keys.append((f, v, a, b))
            elif quant == 3:
                for i in range(n):
                    f, v, a = struct.unpack_from('<3f', self.d, k + 12 * i); keys.append((f, v, a, a))
            elif quant == 6:
                for i in range(n):
                    f, v = struct.unpack_from('<2f', self.d, k + 8 * i); keys.append((f, v, 0, 0))
            elif quant == 4:  # UnifiedHermite48: u16 frame/32, u16 value*scale+offset, s16 slope/256
                scale, off, fscale = struct.unpack_from('<3f', self.d, so + 0x14); k = so + 0x20
                for i in range(n):
                    f, v, a = struct.unpack_from('<HHh', self.d, k + 6 * i)
                    keys.append((f / 32 * fscale, v * scale + off, a / 256, a / 256))
            elif quant == 1:  # Hermite64: u32 (frame:12, value:20), s16 in/256, s16 out/256
                scale, off, fscale = struct.unpack_from('<3f', self.d, so + 0x14); k = so + 0x20
                for i in range(n):
                    w, a, b = struct.unpack_from('<Ihh', self.d, k + 8 * i)
                    keys.append(((w & 0xfff) * fscale, (w >> 12) * scale + off, a / 256, b / 256))
            elif quant == 5:  # UnifiedHermite32: u8 frame, 12-bit value, signed 12-bit slope/32
                scale, off, fscale = struct.unpack_from('<3f', self.d, so + 0x14); k = so + 0x20
                for i in range(n):
                    w = self.u32(k + 4 * i); v, a = w >> 8 & 0xfff, w >> 20
                    a = (a - 0x1000 if a & 0x800 else a) / 32
                    keys.append(((w & 0xff) * fscale, v * scale + off, a, a))
            elif quant == 2:  # Hermite48: u8 frame, u16 value, signed 12-bit in/out slopes /32
                scale, off, fscale = struct.unpack_from('<3f', self.d, so + 0x14); k = so + 0x20
                for i in range(n):
                    f, v = struct.unpack_from('<BH', self.d, k + 6 * i)
                    w = int.from_bytes(self.d[k + 6 * i + 3:k + 6 * i + 6], 'little')
                    s12 = lambda x: (x - 0x1000 if x & 0x800 else x) / 32
                    keys.append((f * fscale, v * scale + off, s12(w & 0xfff), s12(w >> 12)))
            else:
                raise NotImplementedError(f'quantization {quant} at {so:#x}')
            segs.append((sf, ef, ['step', 'linear', 'hermite'][min(interp, 2)], keys))
        return segs

    def skeletal_anim(self, name):
        a = dict(self.section(9))[name]
        anim = {'frames': self.f32(a + 0x14), 'loop': self.u32(a + 0x10), 'bones': {}}
        for bone, o in self.dict(self.ptr(a + 0x1c)):
            flags, kind = self.u32(o), self.u32(o + 8)
            if kind != 5: raise NotImplementedError(f'{bone}: element type {kind}')
            tr = {}
            for i, slot in enumerate(self.SLOTS):
                so = o + 0xc + 4 * i
                if slot == 'rw': continue
                if flags >> (6 + i) & 1:
                    tr[slot] = self.f32(so)          # constant
                elif self.u32(so):
                    tr[slot] = self.curve(self.ptr(so))
            anim['bones'][bone] = tr
        return anim

    # --- models ---
    def lst(self, o):
        return [self.ptr(self.ptr(o + 4) + 4 * i) for i in range(self.u32(o))]

    def mat34(self, o):
        return [list(struct.unpack_from('<4f', self.d, o + 16 * r)) for r in range(3)]

    def skeleton(self, model):
        sk = self.ptr(model + 0xe0)
        bones = []
        for name, b in self.dict(self.ptr(sk + 0x1c)):
            bones.append({'name': name, 'index': self.u32(b + 8),
                          'parent': struct.unpack_from('<i', self.d, b + 0xc)[0],
                          'scale': struct.unpack_from('<3f', self.d, b + 0x20),
                          'rot': struct.unpack_from('<3f', self.d, b + 0x2c),
                          'trans': struct.unpack_from('<3f', self.d, b + 0x38),
                          'world': self.mat34(b + 0x74)})
        bones.sort(key=lambda b: b['index'])
        return bones

    FMT = {0x1400: ('b', 1), 0x1401: ('B', 1), 0x1402: ('h', 2), 0x1403: ('H', 2), 0x1406: ('f', 4)}

    def shapes(self, model):
        """-> list of {name, verts: {attr: [tuple]}, faces: [(a, b, c)], palette, skinning} per submesh."""
        out = []
        meshes = self.lst(model + 0xb4)
        shapes = self.lst(model + 0xc4)
        mats = [n for n, _ in self.dict(self.ptr(model + 0xc0))]
        for mi, me in enumerate(meshes):
            si, mat = self.u32(me + 0x18), self.u32(me + 0x1c)
            sh = shapes[si]
            pos_off = struct.unpack_from('<3f', self.d, sh + 0x20)
            attrs, fixed, stride, raw = {}, {}, 0, b''
            for vb in self.lst(sh + 0x38):
                t = self.u32(vb)
                if t == 0x40000002:  # interleaved
                    stride = self.u32(vb + 0x24)
                    raw = self.d[self.ptr(vb + 0x18):self.ptr(vb + 0x18) + self.u32(vb + 0x14)]
                    for a in self.lst(vb + 0x28):
                        fmt, n, scale, off = self.u32(a + 0x24), self.u32(a + 0x28), self.f32(a + 0x2c), self.u32(a + 0x30)
                        attrs[self.u32(a + 4)] = (fmt, n, scale, off)
                elif t == 0x80000000:  # fixed (constant) attribute
                    name = self.u32(vb + 4)
                    fixed[name] = struct.unpack_from(f'<{self.u32(vb + 0x18)}f', self.d, self.ptr(vb + 0x1c))
                else:
                    raise NotImplementedError(f'vertex buffer type {t:#x}')
            count = len(raw) // stride if stride else 0
            verts = {}
            for name, (fmt, n, scale, off) in attrs.items():
                c, sz = self.FMT[fmt]
                verts[name] = [tuple(x * scale for x in struct.unpack_from(f'<{n}{c}', raw, i * stride + off))
                               for i in range(count)]
            for name, val in fixed.items():
                verts.setdefault(name, [val] * count)
            for sm in self.lst(sh + 0x2c):
                palette = list(struct.unpack_from(f'<{self.u32(sm)}I', self.d, self.ptr(sm + 4)))
                faces = []
                for fc in self.lst(sm + 0xc):
                    for fd in self.lst(fc):
                        c, sz = self.FMT[self.u32(fd)]
                        ib = self.d[self.ptr(fd + 0xc):self.ptr(fd + 0xc) + self.u32(fd + 8)]
                        idx = struct.unpack(f'<{len(ib) // sz}{c}', ib)
                        faces += [idx[i:i + 3] for i in range(0, len(idx) - 2, 3)]
                out.append({'name': f'{mats[mat] if mat < len(mats) else mat}_{mi}', 'material': mats[mat],
                            'verts': verts, 'faces': faces, 'palette': palette,
                            'skinning': self.u32(sm + 8), 'pos_offset': pos_off})
        return out
