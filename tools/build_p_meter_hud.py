"""P-meter HUD assets for the Tanooki flight mod (3DS-native, LayeredFS romfs files).

1. LocalizedData/<lang>/LayoutData/Font.szs
   PictureFont20.bcfnt (the HUD counter font, identical in every language) gets three
   glyphs in free cells of its last sheet:
       U+E000 unlit arrow, U+E001 lit arrow, U+E002 unlit P-wing
   (the lit P-wing is the font's own 'p', glyph 21). The sheet keeps its size; only the
   width (CWDH) and code map (CMAP) sections at the end of the file are rebuilt.
2. LayoutData/CounterPowerMeterRun.szs
   A copy of CounterTimeLimitMini (the Mystery Box seconds counter) with its base picture
   hidden, wider text boxes and the root pane moved to the bottom left. The new name has
   the same length as the old one, so the NARC name table is patched in place.

3. LayoutData/PauseSoundToggleIcon.szs
   The pause menu's P-sound on/off icon: the same copy of CounterTimeLimitMini, sized for the
   bottom screen (320 x 240), moved next to Mario's head and scaled up, with PauseMenu's
   InitLayoutActor.byml so it updates while paused and draws on the pause menu's bottom screen.

src/mod_flight.cpp creates the layouts from the player's init and writes the meter into
its TxtTime pane with the game's own pane string call.

Run: python tools/build_p_meter_hud.py [romfs dir] [out romfs dir]
"""
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_flight_anim import narc_files, narc_index, narc_replace, yaz0_compress  # noqa: E402
from szs_extract import yaz0  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
ROMFS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 're', 'full', 'romfs')
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    ROOT, 'dist', 'userdata', 'mods', '0004000000053f00', 'romfs')
# every language the ROM has (EUR: EuDutch .. EuSpanish, USA: UsEnglish, UsFrench, UsSpanish)
LANGS = sorted(d for d in os.listdir(os.path.join(ROMFS, 'LocalizedData'))
               if os.path.isfile(os.path.join(ROMFS, 'LocalizedData', d, 'LayoutData', 'Font.szs')))
SRC_LAYOUT, NEW_LAYOUT = 'CounterTimeLimitMini', 'CounterPowerMeterRun'
assert len(SRC_LAYOUT) == len(NEW_LAYOUT)
ICON_LAYOUT, ICON_INIT_FROM = 'PauseSoundToggleIcon', 'PauseMenu'
assert len(SRC_LAYOUT) == len(ICON_LAYOUT)
# icon centre (58, 98) in layout space = bottom screen pixel (218, 22), left of Mario's head on the
# pause menu, clear of it even with a two-digit lives count (at x 73 that count covered the
# icon, at x 43 the star coins did); the root scale also scales the counter pane's -105 offset
ICON_SCALE = 1.4
ICON_ROOT = (58.0, 98.0 + 105.0 * ICON_SCALE)

ARROW_OFF, ARROW_ON, PWING_OFF, PWING_ON = 0xE000, 0xE001, 0xE002, ord('p')
SOUND_ON, SOUND_OFF = 0xE003, 0xE004  # the pause icon: P-wing (lit / unlit) with a speaker on it
ROOT_X = 125.0        # layout root pane x (+ = bottom right) (the counter pane itself sits at y = -105)
TEXT_WIDTH = 160.0    # text box width (was 32)
TEXT_BUF_BYTES = 32   # UTF-16 buffer of the text boxes: 7 meter glyphs + NUL fit easily


def u16(d, o): return struct.unpack_from('<H', d, o)[0]
def u32(d, o): return struct.unpack_from('<I', d, o)[0]


# --- glyph art (RGBA, 32 x 32 cell; the font's cells are 30 x 31 at x 0, y 32 * row) ----------

def tri_dist(px, py, pts):
    """Signed distance to a convex polygon (negative inside)."""
    best, inside = 1e9, True
    n = len(pts)
    for i in range(n):
        (ax, ay), (bx, by) = pts[i], pts[(i + 1) % n]
        ex, ey = bx - ax, by - ay
        t = max(0.0, min(1.0, ((px - ax) * ex + (py - ay) * ey) / (ex * ex + ey * ey)))
        dx, dy = px - (ax + t * ex), py - (ay + t * ey)
        best = min(best, (dx * dx + dy * dy) ** 0.5)
        if ex * (py - ay) - ey * (px - ax) < 0:
            inside = False
    return -best if inside else best


def lerp(a, b, t): return tuple(a[k] + (b[k] - a[k]) * t for k in range(3))


def arrow(lit):
    """SMB3-style meter arrow in the HUD digits' style: gradient fill, black outline."""
    pts = [(6.0, 5.0), (21.5, 15.5), (6.0, 26.0)]  # clockwise in screen space
    top, mid, bot = ((255, 252, 190), (255, 222, 70), (238, 150, 30)) if lit else \
        ((150, 150, 160), (105, 105, 118), (70, 70, 82))
    img = [[(0, 0, 0, 0)] * 32 for _ in range(32)]
    ss = 4
    for y in range(32):
        for x in range(32):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(ss):
                for sx in range(ss):
                    px, py = x + (sx + 0.5) / ss, y + (sy + 0.5) / ss
                    dd = tri_dist(px, py, pts)
                    if dd < -1.8:      # fill
                        t = (py - 5.0) / 21.0
                        c = lerp(top, mid, t * 2) if t < 0.5 else lerp(mid, bot, t * 2 - 1)
                        a = 1.0
                    elif dd < 1.0:     # outline
                        c, a = (0, 0, 0), 1.0
                    elif dd < 2.2:     # soft shadow, like the digits
                        c, a = (0, 0, 0), 0.25
                    else:
                        continue
                    for k in range(3):
                        acc[k] += c[k] * a
                    acc[3] += a
            n = ss * ss
            if acc[3]:
                img[y][x] = (acc[0] / acc[3], acc[1] / acc[3], acc[2] / acc[3], 255 * acc[3] / n)
    return img


def speaker_dist(px, py):
    """Signed distance to a cartoon speaker with one sound wave, in its own frame (facing +x)."""
    # box: rounded rectangle
    qx, qy = abs(px + 5.0) - 2.2, abs(py) - 3.6
    box = min(max(qx, qy), 0.0) + (max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5 - 1.3
    cone = tri_dist(px, py, [(-3.5, -3.6), (2.8, -8.3), (2.8, 8.3), (-3.5, 3.6)])
    cone -= 0.6  # rounder corners
    # one wave: an arc around (2.8, 0), rounded ends
    cx, cy, rad, half, ang = px - 2.8, py, 7.2, 1.35, 0.85
    a = math.atan2(cy, cx)
    if abs(a) <= ang:
        wave = abs((cx * cx + cy * cy) ** 0.5 - rad) - half
    else:
        ex, ey = rad * math.cos(ang), rad * math.sin(ang) * (1 if a > 0 else -1)
        wave = ((cx - ex) ** 2 + (cy - ey) ** 2) ** 0.5 - half
    return min(box, cone, wave)


def shrunk(img, k, ox, oy):
    """img scaled by k (bilinear, premultiplied) with its top left moved to (ox, oy)."""
    def px(x, y):
        if 0 <= x < 32 and 0 <= y < 32:
            r, g, b, a = img[y][x]
            return (r * a, g * a, b * a, a)
        return (0, 0, 0, 0)
    out = []
    for y in range(32):
        row = []
        for x in range(32):
            sx, sy = (x + 0.5 - ox) / k - 0.5, (y + 0.5 - oy) / k - 0.5
            x0, y0 = math.floor(sx), math.floor(sy)
            fx, fy = sx - x0, sy - y0
            acc = [0.0] * 4
            for dx, dy, w in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)),
                              (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
                v = px(x0 + dx, y0 + dy)
                for c in range(4):
                    acc[c] += v[c] * w
            a = acc[3]
            row.append((acc[0] / a, acc[1] / a, acc[2] / a, a) if a > 0.5 else (0, 0, 0, 0))
        out.append(row)
    return out


def with_speaker(base):
    """The P-wing a little smaller at the upper right, a grey speaker with one wave over its
    bottom left, turned 30 degrees up to the right."""
    base = shrunk(base, 0.82, 5.0, 0.0)
    cx, cy, scale, turn = 8.5, 24.0, 0.7, math.radians(30)
    cs, sn = math.cos(turn), math.sin(turn)
    top, bot = (240, 240, 246), (150, 152, 164)
    img = [list(row) for row in base]
    ss = 4
    for y in range(32):
        for x in range(32):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(ss):
                for sx in range(ss):
                    px, py = x + (sx + 0.5) / ss - cx, y + (sy + 0.5) / ss - cy
                    # screen y points down: turning up-right is a negative angle on screen
                    lx = (px * cs - py * sn) / scale
                    ly = (px * sn + py * cs) / scale
                    dd = speaker_dist(lx, ly) * scale
                    if dd < -0.5:
                        t = max(0.0, min(1.0, (py + 7.0) / 14.0))
                        c, al = lerp(top, bot, t), 1.0
                    elif dd < 0.7:
                        c, al = (20, 20, 24), 1.0
                    elif dd < 1.6:
                        c, al = (0, 0, 0), 0.25
                    else:
                        continue
                    for k in range(3):
                        acc[k] += c[k] * al
                    acc[3] += al
            if not acc[3]:
                continue
            fa = acc[3] / (ss * ss)
            fc = [acc[k] / acc[3] for k in range(3)]
            r, g, b, a = base[y][x]
            ba = a / 255.0
            oa = fa + ba * (1 - fa)
            mix = [(fc[k] * fa + (r, g, b)[k] * ba * (1 - fa)) / oa for k in range(3)]
            img[y][x] = (mix[0], mix[1], mix[2], 255 * oa)
    return img


def dimmed(img):
    out = []
    for row in img:
        r2 = []
        for r, g, b, a in row:
            lum = (0.3 * r + 0.59 * g + 0.11 * b) * 0.55
            r2.append((lum, lum, lum * 1.05, a))
        out.append(r2)
    return out


# --- RGBA4 sheet access (8 x 8 tiles, Morton order inside a tile) ------------------------------

def morton(x, y):
    m = 0
    for i in range(3):
        m |= ((x >> i) & 1) << (2 * i) | ((y >> i) & 1) << (2 * i + 1)
    return m


class Sheets:
    def __init__(self, d, tglp):
        self.d = d
        self.base = u32(d, tglp + 0x1c)
        self.size = u32(d, tglp + 0x0c)
        self.w = u16(d, tglp + 0x18)
        assert u16(d, tglp + 0x12) == 4, 'expected RGBA4 sheets'
        self.cell_h = 32

    def addr(self, glyph, x, y):
        sheet, row = divmod(glyph, 8)
        yy = row * self.cell_h + y
        tile = (yy // 8) * (self.w // 8) + x // 8
        return self.base + sheet * self.size + tile * 128 + 2 * morton(x % 8, yy % 8)

    def get(self, glyph):
        img = []
        for y in range(32):
            row = []
            for x in range(32):
                v = u16(self.d, self.addr(glyph, x, y))
                row.append(((v >> 12) * 17, (v >> 8 & 15) * 17, (v >> 4 & 15) * 17, (v & 15) * 17))
            img.append(row)
        return img

    def put(self, glyph, img):
        for y in range(32):
            for x in range(32):
                r, g, b, a = (max(0, min(15, int(round(c / 17)))) for c in img[y][x])
                struct.pack_into('<H', self.d, self.addr(glyph, x, y), r << 12 | g << 8 | b << 4 | a)


def patch_font(src):
    d = bytearray(src)
    assert d[:4] == b'CFNT'
    finf = u16(d, 6)
    assert d[finf:finf + 4] == b'FINF'
    tglp, cwdh, cmap = u32(d, finf + 0x10) - 8, u32(d, finf + 0x14) - 8, u32(d, finf + 0x18) - 8
    assert d[tglp:tglp + 4] == b'TGLP' and d[cwdh:cwdh + 4] == b'CWDH' and d[cmap:cmap + 4] == b'CMAP'
    assert cwdh > tglp and cmap > cwdh, 'expected the width and map sections at the end'
    first, last = u16(d, cwdh + 8), u16(d, cwdh + 10)
    assert first == 0 and u32(d, cwdh + 12) == 0
    widths = [struct.unpack_from('<bBB', d, cwdh + 16 + 3 * i) for i in range(last + 1)]
    assert u16(d, cmap + 12) == 2 and u32(d, cmap + 16) == 0, 'expected one scan CMAP'
    pairs = [struct.unpack_from('<HH', d, cmap + 22 + 4 * i) for i in range(u16(d, cmap + 20))]
    codes = dict(pairs)
    if ARROW_OFF in codes:
        raise ValueError('font already patched')
    pwing = codes[PWING_ON]

    sh = Sheets(d, tglp)
    capacity = u16(d, tglp + 0x10) * u16(d, tglp + 0x14) * u16(d, tglp + 0x16)
    pw_on = sh.get(pwing)
    pw_off = dimmed(pw_on)
    new = {ARROW_OFF: arrow(False), ARROW_ON: arrow(True), PWING_OFF: pw_off,
           SOUND_ON: with_speaker(pw_on), SOUND_OFF: with_speaker(pw_off)}
    gid = len(widths)
    assert gid + len(new) <= capacity, 'no free glyph cells'
    for code, img in new.items():
        sh.put(gid, img)
        widths.append(widths[pwing] if code in (PWING_OFF, SOUND_ON, SOUND_OFF) else (-3, 28, 18))
        pairs.append((code, gid))
        gid += 1
    pairs.sort()

    out = d[:cwdh]
    cw = bytearray(b'CWDH' + b'\0' * 4 + struct.pack('<HHI', 0, len(widths) - 1, 0))
    for w in widths:
        cw += struct.pack('<bBB', *w)
    cw += b'\0' * (-len(cw) % 4)
    struct.pack_into('<I', cw, 4, len(cw))
    out += cw
    new_cmap = len(out)
    cm = bytearray(b'CMAP' + b'\0' * 4 + struct.pack('<HHHHIH', 0, 0xffff, 2, 0, 0, len(pairs)))
    for p in pairs:
        cm += struct.pack('<HH', *p)
    cm += b'\0' * (-len(cm) % 4)
    struct.pack_into('<I', cm, 4, len(cm))
    out += cm
    struct.pack_into('<I', out, finf + 0x14, cwdh + 8)
    struct.pack_into('<I', out, finf + 0x18, new_cmap + 8)
    struct.pack_into('<I', out, 0x0c, len(out))
    return bytes(out)


def narc_names(d):
    """(name table offset, size) of the NARC's BTNF section."""
    sec, _ = narc_files(d)
    return sec[b'BTNF']


def find_file(d, path):
    """Index of a file in a NARC by its path (folders separated by '/')."""
    sec, _ = narc_files(d)
    no = sec[b'BTNF'][0] + 8
    parts = path.split('/')
    dir_id = 0
    for depth, part in enumerate(parts):
        sub, first = u32(d, no + 8 * dir_id), u16(d, no + 8 * dir_id + 4)
        i, fid = no + sub, first
        found = None
        while d[i]:
            n, is_dir = d[i] & 0x7f, d[i] & 0x80
            name = d[i + 1:i + 1 + n].decode()
            if name == part:
                found = (u16(d, i + 1 + n) & 0xfff) if is_dir else fid
                break
            i += 1 + n + (2 if is_dir else 0)
            if not is_dir:
                fid += 1
        if found is None:
            raise KeyError(path)
        if depth == len(parts) - 1:
            return found
        dir_id = found
    raise KeyError(path)


def file_data(d, idx):
    sec, fat = narc_files(d)
    img = sec[b'GMIF'][0] + 8
    a, b = fat[idx]
    return d[img + a:img + b]


def patch_layout(blyt, icon=False):
    d = bytearray(blyt)
    assert d[:4] == b'CLYT'
    o, seen = u16(d, 6), set()
    for _ in range(u16(d, 0x10)):
        tag, size = d[o:o + 4], u32(d, o + 4)
        if tag == b'lyt1' and icon:
            struct.pack_into('<f', d, o + 0x0c, 320.0)  # bottom screen width (was 400)
        if tag in (b'pan1', b'pic1', b'txt1'):
            name = d[o + 0x0c:o + 0x1c].split(b'\0')[0].decode()
            if name == 'RootPane' and icon:
                struct.pack_into('<2f', d, o + 0x24, *ICON_ROOT)
                struct.pack_into('<2f', d, o + 0x3c, ICON_SCALE, ICON_SCALE)
            elif name == 'RootPane':
                struct.pack_into('<f', d, o + 0x24, ROOT_X)
            elif name == 'PicBase':
                d[o + 8] &= ~1  # not visible
            elif name in ('ShaTime', 'MsgTime'):
                struct.pack_into('<f', d, o + 0x44, TEXT_WIDTH)
                assert u16(d, o + 0x4c) >= u16(d, o + 0x4e)
                struct.pack_into('<H', d, o + 0x4c, TEXT_BUF_BYTES)  # string buffer, was 6 (2 chars)
            else:
                o += size
                continue
            seen.add(name)
        o += size
    assert seen == {'RootPane', 'PicBase', 'ShaTime', 'MsgTime'}, seen
    return bytes(d)


def build_layout(new=NEW_LAYOUT, icon=False):
    src = yaz0(open(os.path.join(ROMFS, 'LayoutData', SRC_LAYOUT + '.szs'), 'rb').read())
    idx = find_file(src, f'blyt/{SRC_LAYOUT}.bclyt')
    d = narc_replace(src, idx, patch_layout(file_data(src, idx), icon))
    if icon:  # update while paused, draw on the pause menu's bottom screen
        menu = yaz0(open(os.path.join(ROMFS, 'LayoutData', ICON_INIT_FROM + '.szs'), 'rb').read())
        init = file_data(menu, find_file(menu, 'InitLayoutActor.byml'))
        d = narc_replace(d, find_file(d, 'InitLayoutActor.byml'), init)
    no, size = narc_names(d)
    names = d[no:no + size]
    count = names.count(SRC_LAYOUT.encode())
    assert count >= 2, count
    d = d[:no] + names.replace(SRC_LAYOUT.encode(), new.encode()) + d[no + size:]
    assert find_file(d, f'blyt/{new}.bclyt') == idx
    return yaz0_compress(bytes(d)), count


def write(rel, blob):
    p = os.path.join(OUT, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(blob)
    return p


def main():
    font_cache = {}
    for lang in LANGS:
        rel = os.path.join('LocalizedData', lang, 'LayoutData', 'Font.szs')
        src = yaz0(open(os.path.join(ROMFS, rel), 'rb').read())
        idx = narc_index(src, 'PictureFont20.bcfnt')
        font = file_data(src, idx)
        if font not in font_cache:
            font_cache[font] = patch_font(font)
        out = narc_replace(src, idx, font_cache[font])
        write(rel, yaz0_compress(out))
        print(f'{rel}: PictureFont20 {len(font)} -> {len(font_cache[font])} bytes')
    blob, renamed = build_layout()
    p = write(os.path.join('LayoutData', NEW_LAYOUT + '.szs'), blob)
    print(f'{p}: {renamed} names renamed, {len(blob)} bytes')
    blob, renamed = build_layout(ICON_LAYOUT, icon=True)
    p = write(os.path.join('LayoutData', ICON_LAYOUT + '.szs'), blob)
    print(f'{p}: {renamed} names renamed, {len(blob)} bytes')


if __name__ == '__main__':
    main()
