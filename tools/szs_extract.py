"""Unpack a Yaz0-compressed SARC (.szs) archive into a folder."""
import struct, sys, os

def yaz0(data):
    assert data[:4] == b'Yaz0'
    size = struct.unpack('>I', data[4:8])[0]
    out = bytearray(); i = 16
    while len(out) < size:
        code = data[i]; i += 1
        for b in range(8):
            if len(out) >= size: break
            if code & (0x80 >> b):
                out.append(data[i]); i += 1
            else:
                b1, b2 = data[i], data[i+1]; i += 2
                dist = ((b1 & 0xF) << 8 | b2) + 1
                n = b1 >> 4
                if n == 0: n = data[i] + 0x12; i += 1
                else: n += 2
                for _ in range(n): out.append(out[-dist])
    return bytes(out)

def sarc(data, dest):
    assert data[:4] == b'SARC'
    bom = data[6:8]; e = '<' if bom == b'\xff\xfe' else '>'
    hdr = struct.unpack(e + 'H', data[4:6])[0]
    data_off = struct.unpack(e + 'I', data[12:16])[0]
    sfat = hdr
    count = struct.unpack(e + 'H', data[sfat+6:sfat+8])[0]
    nodes = sfat + 12
    sfnt = nodes + count * 16
    names = sfnt + 8
    for k in range(count):
        h, attr, start, end = struct.unpack(e + 'IIII', data[nodes+k*16:nodes+k*16+16])
        if attr & 0x01000000:
            off = names + (attr & 0xFFFF) * 4
            name = data[off:data.index(b'\0', off)].decode()
        else:
            name = f'{h:08x}.bin'
        p = os.path.join(dest, name); os.makedirs(os.path.dirname(p) or dest, exist_ok=True)
        open(p, 'wb').write(data[data_off+start:data_off+end])
        print(name, end - start)

def narc(data, dest):
    assert data[:4] == b'NARC'
    off = struct.unpack('<H', data[12:14])[0]
    sections = {}
    for _ in range(3):
        tag, size = data[off:off+4], struct.unpack('<I', data[off+4:off+8])[0]
        sections[tag] = (off, size); off += size
    fo, _ = sections[b'BTAF']; count = struct.unpack('<H', data[fo+8:fo+10])[0]
    fat = [struct.unpack('<II', data[fo+12+k*8:fo+20+k*8]) for k in range(count)]
    no, _ = sections[b'BTNF']; go, _ = sections[b'GMIF']; img = go + 8
    names = {}
    def walk(dir_id, path):
        e = no + 8 + (dir_id & 0xFFF) * 8
        sub, first, _ = struct.unpack('<IHH', data[e:e+8])
        i = no + 8 + sub; fid = first
        while True:
            L = data[i]; i += 1
            if L == 0: break
            name = data[i:i+(L & 0x7F)].decode(); i += L & 0x7F
            if L & 0x80:
                child = struct.unpack('<H', data[i:i+2])[0]; i += 2
                walk(child, path + name + '/')
            else:
                names[fid] = path + name; fid += 1
    walk(0xF000, '')
    for k, (a, b) in enumerate(fat):
        name = names.get(k, f'{k:04d}.bin')
        p = os.path.join(dest, name); os.makedirs(os.path.dirname(p) or dest, exist_ok=True)
        open(p, 'wb').write(data[img+a:img+b])
        print(name, b - a)

if __name__ == '__main__':
    d = open(sys.argv[1], 'rb').read()
    if d[:4] == b'Yaz0': d = yaz0(d)
    os.makedirs(sys.argv[2], exist_ok=True)
    (narc if d[:4] == b'NARC' else sarc)(d, sys.argv[2])
