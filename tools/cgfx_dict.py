"""CGFX DICT (Patricia tree): read, look up, build. Verified to rebuild the game's own dictionaries."""
import struct

ROOT_BIT = 0xffffffff


def bit(name, b):
    i = b >> 3
    return name[i] >> (b & 7) & 1 if i < len(name) else 0


def read_nodes(d, o):
    """[refbit, left, right, name, data offset] for the root and each entry."""
    n = struct.unpack_from('<I', d, o + 8)[0]
    nodes = []
    for k in range(n + 1):
        e = o + 0xc + 16 * k
        rb, l, r, nv, dv = struct.unpack_from('<IHHII', d, e)
        na = (e + 8 + nv) & 0xffffffff  # self-relative with 32-bit wrap: may point back
        name = d[na:d.index(b'\0', na)] if nv else b''
        nodes.append([rb, l, r, name, (e + 12 + dv) & 0xffffffff if dv else 0])
    return nodes


def lookup(nodes, name):
    cur = nodes[0]
    nxt = nodes[cur[1]]
    while nxt[0] < cur[0]:
        cur = nxt
        nxt = nodes[cur[2] if bit(name, cur[0]) else cur[1]]
    return nxt


def build(names):
    """Node list [refbit, left, right, name] (root first, then the names in order)."""
    nodes = [[ROOT_BIT, 0, 0, b'']]
    for name in names:
        idx = len(nodes)
        best = lookup(nodes, name)[3]
        diff = max(b for b in range(max(len(name), len(best)) * 8) if bit(name, b) != bit(best, b))
        cur, side = 0, 1
        nxt = nodes[0][1]
        while nodes[nxt][0] < nodes[cur][0] and nodes[nxt][0] > diff:
            cur = nxt
            side = 2 if bit(name, nodes[cur][0]) else 1
            nxt = nodes[cur][side]
        new = [diff, 0, 0, name]
        if bit(name, diff):
            new[1], new[2] = nxt, idx
        else:
            new[1], new[2] = idx, nxt
        nodes.append(new)
        nodes[cur][side] = idx
    return nodes
