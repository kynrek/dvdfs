"""Give every video frame its own time stamp.
A DVD only stamps the first frame that starts in each 2 KB sector-packet; players that do not work out the rest (Plex on Android TV:
Media3 adds one frame to the previous stamp, in file order) then show frames out of order. fill() takes one VOBU (nav pack up to the next one, stamps already
shifted) and returns the same sectors, OUT bytes each: video packets are split where a frame starts so each start has PTS/DTS; the rest is padding.
The picture data itself is not changed; if anything looks odd the VOBU is passed through with padding only."""
SEC, OUT = 2048, 2176
RATE = {1: 1876.875, 2: 1875, 3: 1800, 4: 1501.5, 5: 1500, 6: 900, 7: 750.75, 8: 750}   # 90 kHz ticks per field
M33 = (1 << 33) - 1
def ts(b, o): return (b[o] >> 1 & 7) << 30 | b[o+1] << 22 | (b[o+2] >> 1) << 15 | b[o+3] << 7 | b[o+4] >> 1
def put(tag, t): return bytes((tag << 4 | (t >> 30 & 7) << 1 | 1, t >> 22 & 255, (t >> 15 & 127) << 1 | 1, t >> 7 & 255, (t & 127) << 1 | 1))
def pad(n):
    return b'' if n <= 0 else b'\0\0\1\xbe' + (n - 6).to_bytes(2, 'big') + b'\xff' * (n - 6)
def nav(b, p): return b[p+14:p+18] == b'\0\0\1\xbb' and b[p+0x26:p+0x2a] == b'\0\0\1\xbf'

def plain(buf): return b''.join(bytes(buf[p:p+SEC]) + pad(OUT - SEC) for p in range(0, len(buf), SEC))

def packets(buf):
    """video packets: (sector offset, packet offset, payload offset, end, pts, dts)"""
    r = []
    for p in range(0, len(buf), SEC):
        if buf[p:p+4] != b'\0\0\1\xba': continue      # unreadable spot on the disc: passed through
        o = p + 14 + (buf[p+13] & 7)
        while o + 9 <= p + SEC and buf[o:o+3] == b'\0\0\1':
            e = o + 6 + (buf[o+4] << 8 | buf[o+5])
            if e > p + SEC: raise ValueError('long packet')
            if buf[o+3] == 0xe0:
                if buf[o+6] & 0xc0 != 0x80: raise ValueError('not MPEG-2 PES')
                f = buf[o+7] >> 6
                r.append((p, o, o + 9 + buf[o+8], e, ts(buf, o + 9) if f & 2 else None, ts(buf, o + 14) if f == 3 else None))
            o = e
    return r

def pictures(es):
    """[start of the access unit, type, temporal reference, fields shown, second field?, gop number]"""
    r, o, unit, gop, field = [], 0, None, 0, None
    while True:
        o = es.find(b'\0\0\1', o)
        if o < 0 or o + 6 > len(es): break
        c = es[o+3]
        if c == 0xb3 and unit is None: unit = o; field = RATE.get(es[o+7] & 15) if o + 8 <= len(es) else None
        elif c == 0xb8:
            gop += 1
            if unit is None: unit = o
        elif c == 0:
            r.append([o if unit is None else unit, es[o+5] >> 3 & 7, es[o+4] << 2 | es[o+5] >> 6, 2, False, gop, o]); unit = None
        elif c == 0xb5 and r and es[o+4] >> 4 == 8 and o + 9 <= len(es):
            s = es[o+6] & 3; x = r[-1]
            if s != 3:
                x[3] = 1; q = r[-2] if len(r) > 1 else None
                x[4] = bool(q and q[3] == 1 and not q[4] and q[2] == x[2] and q[5] == x[5])
            elif es[o+7] & 2: x[3] = 3
        o += 3
    return r, field

def fill(buf):
    try: return _fill(buf)
    except (ValueError, IndexError, KeyError): return plain(buf)

def look(buf, P):
    """(elementary stream, start of each packet in it, pictures, ticks per field, {picture: (pts, dts)} from the disc)"""
    es = b''.join(bytes(buf[a:e]) for _, _, a, e, _, _ in P); at = []; n = 0
    for x in P: at.append(n); n += x[3] - x[2]
    pics, field = pictures(es)
    # native stamps: they belong to the first picture that starts in the packet
    k = 0; own = {}
    for i, x in enumerate(P):
        end = at[i] + x[3] - x[2]
        while k < len(pics) and pics[k][0] < at[i]: k += 1
        if x[4] is None: continue
        w = k                                   # a stamp with its own decode time is for an I/P frame, even when a B frame starts first (some encoders)
        if x[5] is not None:
            while w < len(pics) and pics[w][0] < end and (pics[w][1] == 3 or pics[w][4]): w += 1
        if w < len(pics) and pics[w][0] < end: own[w] = (x[4], x[5])
    return es, at, pics, field, own

def times(pics, field, own):
    """({picture: pts}, {picture: dts})"""
    if field is None: field = 1501.5
    T = {}; D = {}; G = []; base = {}
    for g in sorted({x[5] for x in pics}):
        I = [i for i, x in enumerate(pics) if x[5] == g]; F = sorted((i for i in I if not pics[i][4]), key=lambda i: pics[i][2])
        if len({pics[i][2] for i in F}) != len(F): raise ValueError('order')
        c = 0; show = {}
        for i in F: show[i] = c; c += pics[i][3] if pics[i][3] != 1 else 2
        A = [(show[i], own[i][0]) for i in F if i in own] + [(show[i-1] + 1, own[i][0]) for i in I if pics[i][4] and i in own and i - 1 in show]
        G.append((I, F, show, c, A))
    for q, (I, F, show, c, A) in enumerate(G):      # a group with no stamp at all counts on from the group before or after it
        if A: continue
        n = 0
        for w in range(q - 1, -1, -1):
            n += G[w][3]
            if G[w][4]: k0, t0 = G[w][4][0]; A.append((k0 - n, t0)); break
        else:
            n = c
            for w in range(q + 1, len(G)):
                if G[w][4]: k0, t0 = G[w][4][0]; A.append((n + k0, t0)); break
                n += G[w][3]
    for I, F, show, c, A in G:
        for i in F:
            if i in own: T[i] = own[i][0]
            elif A: k0, t0 = min(A, key=lambda a: abs(a[0] - show[i])); T[i] = round(t0 + (show[i] - k0) * field) & M33
        for i in I:
            if pics[i][4] and i - 1 in T: T[i] = own[i][0] if i in own else round(T[i-1] + field) & M33
    last = None
    for i, x in enumerate(pics):          # an I/P frame is decoded when the one before it is shown
        if i in own and own[i][1] is not None: D[i] = own[i][1]
        elif x[1] != 3 and not x[4] and last in T: D[i] = T[last]
        elif x[4] and i - 1 in D: D[i] = round(D[i-1] + field) & M33
        if x[1] != 3 and not x[4]: last = i
    return T, D

def _fill(buf):
    P = packets(buf)
    if not P: return plain(buf)
    es, at, pics, field, own = look(buf, P)
    if not pics: return plain(buf)
    T, D = times(pics, field, own)
    # rebuild the sectors
    out = []; j = 0; by = {}
    for i, x in enumerate(P): by.setdefault(x[0], []).append((i, x))
    k = 0
    for p in range(0, len(buf), SEC):
        if p not in by: out.append(bytes(buf[p:p+SEC])); out.append(pad(OUT - SEC)); continue
        s = []; pos = p; room = OUT - SEC - 6
        for i, (_, o, a, e, _, _) in by[p]:
            lo, hi = at[i], at[i] + e - a; cut = []
            if k and pics[k-1][0] < lo < pics[k-1][0] + 4 and k - 1 in T: cut.append((lo, k - 1))      # its start code runs across the sector edge
            while k < len(pics) and pics[k][0] < hi: cut.append((pics[k][0], k)); k += 1
            s.append(bytes(buf[pos:o])); pos = e
            if not cut or (len(cut) == 1 and cut[0][1] in own): s.append(bytes(buf[o:e])); continue   # nothing to add
            seg = []
            if cut[0][0] > lo: seg.append((lo, None))
            seg += cut; first = True
            for q, (st, i2) in enumerate(seg):
                en = seg[q+1][0] if q + 1 < len(seg) else hi
                if i2 is None or i2 not in T: h = b''; fl = 0
                elif i2 in D and D[i2] != T[i2]: h = put(3, T[i2]) + put(1, D[i2]); fl = 0xc0
                else: h = put(2, T[i2]); fl = 0x80
                if first:
                    ext = bytes(buf[o+9+(0, 0, 5, 10)[buf[o+7] >> 6]:a]) if buf[o+7] & 0x3f else b''   # keep the P-STD extension of the first packet
                    fl |= buf[o+7] & 0x3f; h += ext; first = False
                s.append(b'\0\0\1\xe0' + (3 + len(h) + en - st).to_bytes(2, 'big') + bytes((buf[o+6], fl, len(h))) + es[st:en])
                s[-1] = s[-1][:9] + h + s[-1][9:]
        s.append(bytes(buf[pos:p+SEC])); b = b''.join(s); left = OUT - len(b)
        if left != 0 and left < 6: raise ValueError('no room')
        out.append(b); out.append(pad(left))
    return b''.join(out)
