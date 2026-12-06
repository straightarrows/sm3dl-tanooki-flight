"""Read files out of a plaintext NCCH RomFS (IVFC level 3) without extracting the whole thing.

    fs = RomFS(stream, offset)          # offset = start of the RomFS region in the file
    fs.extract(out_dir, ['ObjectData/MarioAnimation.szs', 'StageData/*.szs'])

Paths use '/' and are matched with fnmatch (case-sensitive), relative to the RomFS root.
"""
import fnmatch
import os
import struct

EMPTY = 0xFFFFFFFF


def _align(value, block):
    return (value + block - 1) & -block


class RomFS:
    def __init__(self, stream, offset):
        self.s = stream
        ivfc = self._read(offset, 0x60)
        if ivfc[:4] != b'IVFC' or struct.unpack_from('<I', ivfc, 4)[0] != 0x10000:
            raise ValueError('Unsupported RomFS IVFC header')
        master_size = struct.unpack_from('<I', ivfc, 8)[0]
        block3 = 1 << struct.unpack_from('<I', ivfc, 0x3C + 0x10)[0]
        self.base = offset + _align(0x60 + master_size, block3)
        h = struct.unpack_from('<10I', self._read(self.base, 0x28))
        if h[0] != 0x28:
            raise ValueError('Unsupported RomFS level 3 header')
        self.dirs = self._read(self.base + h[3], h[4])
        self.files = self._read(self.base + h[7], h[8])
        self.data = self.base + h[9]

    def _read(self, at, size):
        self.s.seek(at)
        b = self.s.read(size)
        if len(b) != size:
            raise ValueError('RomFS is truncated')
        return b

    @staticmethod
    def _name(table, at, size):
        return table[at:at + size].decode('utf-16-le')

    def walk(self, d=0, prefix=''):
        """Yield (path, data offset, size) for every file under directory entry d."""
        _, _, child, f, _, _ = struct.unpack_from('<6I', self.dirs, d)
        while f != EMPTY:
            _, sib, off, size, _, nlen = struct.unpack_from('<IIQQII', self.files, f)
            yield prefix + self._name(self.files, f + 0x20, nlen), self.data + off, size
            f = sib
        while child != EMPTY:
            _, sib, _, _, _, nlen = struct.unpack_from('<6I', self.dirs, child)
            yield from self.walk(child, prefix + self._name(self.dirs, child + 0x18, nlen) + '/')
            child = sib

    def extract(self, out_dir, patterns):
        """Write every file matching one of patterns under out_dir; return the paths written."""
        done, hits = [], {p: 0 for p in patterns}
        for path, at, size in self.walk():
            match = [p for p in patterns if fnmatch.fnmatchcase(path, p)]
            if not match:
                continue
            for p in match:
                hits[p] += 1
            dest = os.path.join(out_dir, *path.split('/'))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, 'wb') as out:
                self.s.seek(at)
                left = size
                while left:
                    chunk = self.s.read(min(left, 8 << 20))
                    if not chunk:
                        raise ValueError(f'RomFS is truncated at {path}')
                    out.write(chunk)
                    left -= len(chunk)
            done.append(path)
        missing = [p for p, n in hits.items() if not n]
        if missing:
            raise ValueError('Not in the RomFS: ' + ', '.join(missing))
        return done
