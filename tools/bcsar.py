"""Read RedPepperSound.bcsar (CTR sound archive, "CSAR").

Layout follows re/champig-royale/include/formats/bcsar.h (checked there against the shipped file):
INFO tables 0x2100 sounds, 0x2104 sound groups, 0x2101 banks, 0x2103 wave archives, 0x2105 groups,
0x2102 players, 0x2106 files, 0x220B player info; each {u32 count, (u16 tag, u32 off rel. table)}.

Run: python tools/bcsar.py [filter]   lists sounds (name, kind, file, size).
"""
import os
import struct
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
DEFAULT = os.path.join(ROOT, 're', 'full', 'romfs', 'SoundData', 'RedPepperSound.bcsar')
KIND = {0x2201: 'strm', 0x2202: 'wave', 0x2203: 'seq'}


class Bcsar:
    def __init__(self, data):
        self.d = d = bytes(data)
        assert d[:4] == b'CSAR'
        blk = {}
        for i in range(self.u16(0x10)):
            tag, off = self.u16(0x14 + 12 * i), self.u32(0x18 + 12 * i)
            blk[tag] = off
        self.strg_blk, self.info_blk, self.file_blk = blk[0x2000], blk[0x2001], blk[0x2002]
        self.strg, self.info, self.file = self.strg_blk + 8, self.info_blk + 8, self.file_blk + 8
        self.string_table = self.strg + self.u32(self.strg + 4)
        self.trie = self.strg + self.u32(self.strg + 12)
        self.tables = [self.info + self.u32(self.info + 8 * i + 4) for i in range(8)]
        self.sounds, self.sound_groups, self.banks, self.warcs, self.groups, self.players, self.files, _ = self.tables

    def u16(self, o): return struct.unpack_from('<H', self.d, o)[0]
    def u32(self, o): return struct.unpack_from('<I', self.d, o)[0]

    def entry(self, table, i):
        """(tag, absolute offset) of entry i of a reference table, or (0, 0)."""
        if i >= self.u32(table):
            return 0, 0
        return self.u16(table + 4 + 8 * i), table + self.u32(table + 8 + 8 * i)

    def count(self, table): return self.u32(table)

    def string(self, i):
        if i >= self.u32(self.string_table):
            return None
        off, ln = self.u32(self.string_table + 8 + 12 * i), self.u32(self.string_table + 12 + 12 * i)
        a = self.string_table + off
        return self.d[a:a + ln - 1].decode('ascii', 'replace')

    def resolve(self, name):
        """FUN_0033f514's trie walk: item id (type << 24 | index) or -1."""
        nb = name.encode()
        root, cnt = self.u32(self.trie), self.u32(self.trie + 4)
        idx = root
        for _ in range(cnt + 1):
            node = self.trie + 8 + 20 * idx
            if self.u16(node) & 1:
                s, item = self.u32(node + 12), self.u32(node + 16)
                return item if s == 0xffffffff or self.string(s) == name else -1
            km = self.u16(node + 2)
            k, bit = km >> 3, 7 - (km & 7)
            idx = self.u32(node + 8) if k < len(nb) and (nb[k] >> bit) & 1 else self.u32(node + 4)
            if idx >= cnt:
                return -1
        return -1

    def sound(self, i):
        tag, r = self.entry(self.sounds, i)
        assert tag == 0x2200
        info = {'index': i, 'off': r, 'file': self.u32(r), 'player': self.u32(r + 4) & 0xffffff,
                'volume': self.d[r + 8], 'kind': KIND.get(self.u16(r + 0xc), '?'),
                'detail': r + self.u32(r + 0x10), 'name': None}
        flags, at = self.u32(r + 0x14), r + 0x18
        for bit in range(32):
            if flags & (1 << bit):
                v = self.u32(at)
                at += 4
                if bit == 0:
                    info['name'] = self.string(v)
                elif bit == 2:
                    info['priority'] = v & 0xff
        if info['kind'] == 'wave':
            info['wave_index'] = self.u32(info['detail'])
        return info

    def file_entry(self, fid):
        """('in', abs offset, size, item offset) for an in-archive file, ('ext', path) otherwise."""
        _, r = self.entry(self.files, fid)
        tag = self.u16(r)
        at = r + self.u32(r + 4)
        if tag == 0x220c:
            if self.u32(at + 4) == 0xffffffff:  # not stored in this archive
                return ('none',)
            return ('in', self.file + self.u32(at + 4), self.u32(at + 8), at)
        end = self.d.index(b'\0', at)
        return ('ext', self.d[at:end].decode())

    def file_data(self, fid):
        e = self.file_entry(fid)
        return self.d[e[1]:e[1] + e[2]] if e[0] == 'in' else None


def main():
    b = Bcsar(open(DEFAULT, 'rb').read())
    flt = sys.argv[1] if len(sys.argv) > 1 else ''
    for i in range(b.count(b.sounds)):
        s = b.sound(i)
        if flt and flt.lower() not in (s['name'] or '').lower():
            continue
        fe = b.file_entry(s['file'])
        size = fe[2] if fe[0] == 'in' else fe[-1]
        print(f"{i:5d} {s['kind']:4s} file {s['file']:4d} {size} player {s['player']} vol {s['volume']} "
              f"{s.get('wave_index', '')} {s['name']}")


if __name__ == '__main__':
    main()
