"""Put the SMB3-style P-meter sound into the game's own sound archive (3DS-native).

The sound plays through the game's normal SE path (al::startSe / al::stopSe on Mario), so
the same RomFS file works on a real 3DS through LayeredFS. What changes in
SoundData/RedPepperSound.bcsar:

  * warc 7 (file 309, Mario's resident SE waves) gets wave 115: re/sound/power-meter.wav,
    trimmed and looped, as DSP-ADPCM (what every other SE uses; ~8 KB of sound heap)
  * bank 2 (file 125) gets wave-id entry 115 -> (warc 7, wave 115) and instrument 27, a clone
    of one of its own single-sample instruments, playing that wave at original key 60
  * the unused sound SePmDashLoopStartBak2 (#1032): its sequence code in Mario's seq archive
    (file 106, offsets 3462..3577, used by nothing else) becomes
    "program 27; note 60 vel 127 for an hour; end", and its volume byte is raised
  * the FILE block is repacked (0x20 alignment, as shipped) and the file table updated

Run: python tools/build_p_sound.py [wav] [romfs_out] [romfs dir]
     python tools/build_p_sound.py --encode [wav]   (re-encode the wav into mod/sound/power-meter.adpcm.json)
The wav is encoded once (needs numpy) into ENCODED; building the archive only reads that file, so the
ROM patcher runs without numpy.
"""
import base64
import json
import os
import struct
import sys
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bcsar import Bcsar, DEFAULT, ROOT  # noqa: E402

ENCODE = sys.argv[1:2] == ['--encode']
if ENCODE:
    del sys.argv[1]
WAV = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'mod', 'sound', 'power-meter.wav')
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    ROOT, 'dist', 'userdata', 'mods', '0004000000053f00', 'romfs')
ENCODED = os.path.join(ROOT, 'mod', 'sound', 'power-meter.adpcm.json')
SRC = os.path.join(sys.argv[3], 'SoundData', 'RedPepperSound.bcsar') if len(sys.argv) > 3 else DEFAULT

SOUND = 'SePmDashLoopStartBak2'
SEQ_FILE, BANK_FILE, WARC_FILE = 106, 125, 309
SEQ_START, SEQ_END = 3462, 3577   # Bak2's own code; 3577.. belongs to the next sound
TEMPLATE_INST = 9472               # a direct/direct instrument inside bank 2 (80 bytes)
ORIGINAL_KEY = 60
VOLUME = 80                        # sound record volume (Mario's SEs use 50..72)
PEAK = 0.8                         # normalise the wave to this peak
LOOP_START_AT = 2000               # samples after the sound begins (frame aligned below)
LOOP_LEN_GUESS = 4 * 2916          # 4 periods of the tone's 7.5 Hz wobble


def u16(d, o): return struct.unpack_from('<H', d, o)[0]
def u32(d, o): return struct.unpack_from('<I', d, o)[0]
def p32(d, o, v): struct.pack_into('<I', d, o, v)
def align(n, a): return (n + a - 1) // a * a


# ---- audio ---------------------------------------------------------------------------------

def load_loop():
    import numpy as np
    w = wave.open(WAV)
    assert w.getnchannels() == 1 and w.getsampwidth() == 2
    rate = w.getframerate()
    x = np.frombuffer(w.readframes(w.getnframes()), '<i2').astype(np.float64)
    active = np.nonzero(np.abs(x) > 200)[0]
    x = x[active[0]:active[-1]]
    x *= PEAK * 32767 / np.abs(x).max()
    ls = LOOP_START_AT // 14 * 14
    # loop length: the waveform after the loop end should continue the loop start
    win = 400
    best = min(range(LOOP_LEN_GUESS - 150, LOOP_LEN_GUESS + 150),
               key=lambda L: np.abs(x[ls:ls + win] - x[ls + L:ls + L + win]).sum())
    le = ls + best
    return np.clip(np.round(x[:le]), -32768, 32767).astype(np.int64), rate, ls, le


def frames_of(x):
    return [x[i:i + 14] for i in range(0, len(x), 14)]


def make_coeffs(x):
    """8 predictor pairs: k-means over each frame's least-squares 2nd-order predictor."""
    import numpy as np
    pts = []
    for i in range(2, len(x) - 14, 14):
        seg = x[i:i + 14].astype(np.float64)
        a = np.stack([x[i - 1:i + 13], x[i - 2:i + 12]], 1).astype(np.float64)
        sol, *_ = np.linalg.lstsq(a, seg, rcond=None)
        if np.all(np.isfinite(sol)) and abs(sol[0]) < 2 and abs(sol[1]) < 1:
            pts.append(sol)
    pts = np.array(pts)
    rng = np.random.default_rng(1)
    cent = pts[rng.choice(len(pts), 8, replace=False)]
    for _ in range(30):
        lab = np.argmin(((pts[:, None] - cent[None]) ** 2).sum(-1), 1)
        for k in range(8):
            if np.any(lab == k):
                cent[k] = pts[lab == k].mean(0)
    cent[0] = (0, 0)  # always have a "no prediction" pair for the attack
    return [int(np.clip(round(c * 2048), -32768, 32767)) for pair in cent for c in pair]


def encode(x, coeffs):
    """DSP-ADPCM, decoded exactly as runtime/src/audio/dsp_hle.cpp does."""
    out = bytearray()
    y1 = y2 = 0
    decoded = []
    for fr in frames_of(x):
        best = None
        for p in range(8):
            c1, c2 = coeffs[2 * p], coeffs[2 * p + 1]
            for s in range(13):
                a, b, err, nib, dec = y1, y2, 0, [], []
                for v in fr:
                    pred = c1 * a + c2 * b + 0x400
                    n = int(round(((int(v) << 11) - pred) / (1 << (s + 11))))
                    n = max(-8, min(7, n))
                    o = max(-32768, min(32767, ((n << s) << 11) + pred >> 11))
                    err += (o - int(v)) ** 2
                    nib.append(n & 15)
                    dec.append(o)
                    b, a = a, o
                if best is None or err < best[0]:
                    best = (err, p, s, nib, dec, a, b)
                if err == 0:
                    break
        _, p, s, nib, dec, y1, y2 = best
        nib += [0] * (14 - len(nib))
        out.append(p << 4 | s)
        out += bytes(nib[i] << 4 | nib[i + 1] for i in range(0, 14, 2))
        decoded += dec
    return bytes(out), decoded


def encode_wav():
    """Encode WAV into ENCODED: everything about the wave that does not come from the game."""
    import numpy as np
    x, rate, ls, le = load_loop()
    coeffs = make_coeffs(x)
    adpcm, dec = encode(x, coeffs)
    err = np.sqrt(np.mean((np.array(dec) - x) ** 2))
    print(f'wave: {len(x)} samples at {rate} Hz, loop {ls}..{le}, ADPCM rms error {err:.0f}')
    enc = {'rate': rate, 'loop_start': ls, 'loop_end': le, 'coeffs': coeffs,
           'loop_hist': [int(dec[ls - 1]), int(dec[ls - 2])],
           'adpcm': base64.b64encode(adpcm).decode('ascii')}
    os.makedirs(os.path.dirname(ENCODED), exist_ok=True)
    json.dump(enc, open(ENCODED, 'w'), indent=1)
    print('wrote', ENCODED)


def make_cwav(template, enc):
    rate, ls, le, coeffs = enc['rate'], enc['loop_start'], enc['loop_end'], enc['coeffs']
    adpcm = base64.b64decode(enc['adpcm'])
    c = bytearray(template[:0xe0])
    assert c[:4] == b'CWAV' and c[0x40:0x44] == b'INFO' and c[0xc0:0xc4] == b'DATA'
    c[0x48], c[0x49] = 2, 1                    # DSP-ADPCM, loop
    p32(c, 0x4c, rate)
    p32(c, 0x50, ls)
    p32(c, 0x54, le)
    struct.pack_into('<16h', c, 0x7c, *coeffs)
    struct.pack_into('<Hhh', c, 0x9c, adpcm[0], 0, 0)
    struct.pack_into('<Hhh', c, 0xa2, adpcm[ls // 14 * 8], *enc['loop_hist'])
    data_size = align(0x20 + len(adpcm), 0x20)   # 'DATA', size, pad to 0x20, then the samples
    c += adpcm
    c += b'\0' * (0xc0 + data_size - len(c))
    p32(c, 0xc4, data_size)
    p32(c, 0x28, data_size)
    p32(c, 0x0c, len(c))
    print(f'wave: {rate} Hz, loop {ls}..{le}, {len(c)} bytes')
    return bytes(c)


# ---- containers ----------------------------------------------------------------------------

def add_wave(cwar, cwav):
    d = bytearray(cwar)
    assert d[:4] == b'CWAR'
    info, info_size = u32(d, 0x18), u32(d, 0x1c)
    file_blk = u32(d, 0x24)
    n = u32(d, info + 8)
    if 12 + 12 * (n + 1) > info_size - 8:   # full: grow INFO by 0x20, FILE moves down (wave offsets are FILE-relative)
        assert info + info_size == file_blk
        d[file_blk:file_blk] = bytes(0x20)
        info_size += 0x20
        file_blk += 0x20
        p32(d, info + 4, info_size)
        p32(d, 0x1c, info_size)
        p32(d, 0x24, file_blk)
    body = file_blk + 8
    off = align(len(d), 0x20)
    d += b'\0' * (off - len(d))
    struct.pack_into('<HHII', d, info + 12 + 12 * n, 0x1f00, 0, off - body, len(cwav))
    p32(d, info + 8, n + 1)
    d += cwav
    d += b'\0' * (align(len(d), 0x20) - len(d))
    p32(d, file_blk + 4, len(d) - file_blk)
    p32(d, 0x28, len(d) - file_blk)
    p32(d, 0x0c, len(d))
    return bytes(d), n


def add_instrument(cbnk, warc_id, wave_index):
    """New wave-id entry + new instrument at the end; returns (bank, program, wave-id index)."""
    d = bytearray(cbnk)
    assert d[:4] == b'CBNK' and u16(d, 16) == 1
    info = u32(d, 0x18) + 8
    assert u16(d, info) == 0x100 and u16(d, info + 8) == 0x101
    waves = info + u32(d, info + 4)
    table = info + u32(d, info + 12)
    ninst, nwave = u32(d, table), u32(d, waves)
    table_end = table + 4 + 8 * ninst
    assert waves + 4 + 8 * nwave == len(d), 'wave-id table is expected last'
    inst = bytearray(d[TEMPLATE_INST:TEMPLATE_INST + 80])
    assert inst[:32] == bytes.fromhex('0060000008000000015900000800000000600000080000000259000008000000')
    region = 32
    assert u32(inst, region + 4) & 1, 'template region has no original key'
    p32(inst, region, nwave)
    p32(inst, region + 8, ORIGINAL_KEY)
    # every reference crossing the 8 bytes inserted after the instrument table moves by 8
    for i in range(ninst):
        p32(d, table + 8 + 8 * i, u32(d, table + 8 + 8 * i) + 8)
    p32(d, info + 4, u32(d, info + 4) + 8)
    d[table_end:table_end] = b'\0' * 8
    waves += 8
    d += struct.pack('<II', warc_id, wave_index)
    p32(d, waves, nwave + 1)
    inst_off = len(d)
    d += inst
    struct.pack_into('<HHI', d, table_end, 0x5900, 0, inst_off - table)
    p32(d, table, ninst + 1)
    d += b'\0' * (align(len(d), 0x20) - len(d))
    p32(d, 0x1c, len(d) - 0x20)
    p32(d, u32(d, 0x18) + 4, len(d) - 0x20)
    p32(d, 0x0c, len(d))
    return bytes(d), ninst, nwave


def varlen(v):
    out = [v & 0x7f]
    v >>= 7
    while v:
        out.append(0x80 | (v & 0x7f))
        v >>= 7
    return bytes(reversed(out))


def patch_seq(cseq, program):
    d = bytearray(cseq)
    data = u32(d, 0x18) + 8
    code = bytes([0x81]) + varlen(program) + bytes([ORIGINAL_KEY, 127]) + varlen(96 * 3600) + b'\xff'
    assert len(code) <= SEQ_END - SEQ_START
    d[data + SEQ_START:data + SEQ_END] = code + bytes([0xff]) * (SEQ_END - SEQ_START - len(code))
    return bytes(d)


def rebuild(b, new_files):
    """Repack the FILE block with the replaced files (offsets relative to the FILE body)."""
    d = bytearray(b.d)
    ents = []
    for fid in range(b.count(b.files)):
        e = b.file_entry(fid)
        if e[0] == 'in':
            ents.append((e[1], fid, e[3]))
    ents.sort()
    head = bytearray(d[:b.file_blk + 8])
    blob = bytearray()
    for _, fid, at in ents:
        data = new_files.get(fid, b.file_data(fid))
        pos = align(b.file_blk + 8 + len(blob), 0x20) - (b.file_blk + 8)
        blob += b'\0' * (pos - len(blob)) + data
        p32(head, at + 4, pos)
        p32(head, at + 8, len(data))
    blob += b'\0' * (align(b.file_blk + 8 + len(blob), 0x20) - (b.file_blk + 8 + len(blob)))
    out = head + blob
    p32(out, b.file_blk + 4, len(out) - b.file_blk)
    for i in range(u16(out, 0x10)):
        if u16(out, 0x14 + 12 * i) == 0x2002:
            p32(out, 0x1c + 12 * i, len(out) - b.file_blk)
    p32(out, 0x0c, len(out))
    return bytes(out)


def main():
    src = open(SRC, 'rb').read()
    b = Bcsar(src)
    sid = b.resolve(SOUND)
    assert sid >> 24 == 1, SOUND + ' not found'
    s = b.sound(sid & 0xffffff)
    det = s['detail']
    assert s['kind'] == 'seq' and s['file'] == SEQ_FILE
    assert b.u32(det + 0xc) & 1 and b.u32(det + 0x10) == SEQ_START
    banks = det + b.u32(det + 4)
    assert b.u32(banks + 4) & 0xffffff == 2, 'bank 0 of the sound must be bank 2'
    _, bank_rec = b.entry(b.banks, 2)
    assert b.u32(bank_rec) == BANK_FILE
    _, warc_rec = b.entry(b.warcs, 7)
    assert b.u32(warc_rec) == WARC_FILE

    cbnk = b.file_data(BANK_FILE)
    wt = 0x28 + u32(cbnk, 0x2c)
    warc_id = u32(cbnk, wt + 4)
    assert warc_id & 0xffffff == 7
    cwar = b.file_data(WARC_FILE)
    first = u32(cwar, 0x24) + 8 + u32(cwar, 0x50)   # wave 0

    cwar, wave_index = add_wave(cwar, make_cwav(cwar[first:first + 0xe0], json.load(open(ENCODED))))
    cbnk, program, wave_id = add_instrument(cbnk, warc_id, wave_index)
    cseq = patch_seq(b.file_data(SEQ_FILE), program)
    print(f'warc 7 wave {wave_index}, bank 2 program {program} (wave id {wave_id})')

    out = bytearray(rebuild(b, {SEQ_FILE: cseq, BANK_FILE: cbnk, WARC_FILE: cwar}))
    out[s['off'] + 8] = VOLUME

    # read it back
    nb = Bcsar(out)
    assert nb.file_data(SEQ_FILE) == cseq and nb.file_data(BANK_FILE) == cbnk and nb.file_data(WARC_FILE) == cwar
    for fid in range(b.count(b.files)):
        if fid not in (SEQ_FILE, BANK_FILE, WARC_FILE) and b.file_entry(fid)[0] == 'in':
            assert nb.file_data(fid) == b.file_data(fid), fid
    dest = os.path.join(OUT, 'SoundData', 'RedPepperSound.bcsar')
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    open(dest, 'wb').write(out)
    print(f'{dest}: {len(out)} bytes (was {len(src)})')


if __name__ == '__main__':
    encode_wav() if ENCODE else main()
