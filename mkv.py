"""Shows a DVD title as Matroska: the same picture and sound bytes, in a container with an index of key frames.
In a program stream (.mpg) a player jumps to any stamped frame, usually in the middle of a group: many hardware decoders then start without their
reference frames, and picture and sound drift apart. Here every VOBU (about half a second, starts with a key frame) is one cluster of exactly
sectors * OUT bytes (the rest is an EBML Void), so a byte position is still worked out without reading the file from the start.
  file = head (EBML header, tracks, cues; made once by head(), cache/mkv/<key>.*)  +  clusters"""
import bisect, struct
import stamps
from stamps import SEC, OUT, M33
AC3 = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384, 448, 512, 576, 640)
MP2 = (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384)
def el(i, d): n = len(d); return bytes.fromhex(i) + (bytes([0x80 | n]) if n < 127 else (1 << 56 | n).to_bytes(8, 'big')) + d
def ui(i, v): return el(i, v.to_bytes(max(1, (v.bit_length() + 7) // 8), 'big'))
def st(i, s): return el(i, s.encode())
def void(n):
    if n == 0: return b''
    if n < 2: raise ValueError('void')
    return b'\xec' + bytes([0x80 | n - 2]) + bytes(n - 2) if n < 100 else b'\xec' + (1 << 56 | n - 9).to_bytes(8, 'big') + bytes(n - 9)
def ms(t): return (t + 45) // 90                     # 90 kHz -> Matroska's milliseconds
def signed(t): return t - (1 << 33) if t >> 32 else t

def ac3(b, o):
    """(bytes, ticks) of the sound frame at o, None when there is none"""
    if b[o:o+2] != b'\x0b\x77' or o + 6 > len(b): return None
    c = b[o+4]; r = AC3[(c & 63) >> 1] if (c & 63) >> 1 < 19 else 0; f = c >> 6
    if not r or f == 3: return None
    return (r * 4, 2880) if f == 0 else ((r * 1000 * 192 // 44100 + (c & 1)) * 2, 1536 * 90000 / 44100) if f == 1 else (r * 6, 4320)
def dts(b, o):
    if b[o:o+4] != b'\x7f\xfe\x80\x01' or o + 10 > len(b): return None
    n = ((b[o+4] & 1) << 6 | b[o+5] >> 2) + 1; s = ((b[o+5] & 3) << 12 | b[o+6] << 4 | b[o+7] >> 4) + 1; return (s, n * 32 * 90000 / 48000) if s > 95 else None
def mpa(b, o):
    if o + 4 > len(b) or b[o] != 0xff or b[o+1] & 0xfe != 0xfc: return None
    r = b[o+2] >> 4; f = (44100, 48000, 32000, 0)[b[o+2] >> 2 & 3]
    return (144000 * MP2[r] // f + (b[o+2] >> 1 & 1), 1152 * 90000 / f) if 0 < r < 15 and f else None
def pcm(p):
    """DVD sound samples -> plain big-endian; p starts with the 7 byte header"""
    q, ch = p[5] >> 6, (p[5] & 7) + 1; d = p[7:]
    if q == 0: return d[:len(d) // (2 * ch) * 2 * ch], 16, ch
    g = 4 * ch + (ch if q == 1 else 2 * ch); o = bytearray(len(d) // g * 6 * ch); n = len(d) // g
    for c in range(2 * ch):
        o[c*3::6*ch] = d[c*2:n*g:g]; o[c*3+1::6*ch] = d[c*2+1:n*g:g]
        if q == 2: o[c*3+2::6*ch] = d[4*ch+c:n*g:g]
        else: o[c*3+2::6*ch] = bytes((x & 0xf0) if c & 1 == 0 else (x & 15) << 4 for x in d[4*ch+c//2:n*g:g])
    return bytes(o), 24, ch
FRAME = {'A_AC3': ac3, 'A_DTS': dts, 'A_MPEG/L2': mpa}
def codec(s): return 'A_AC3' if 0x80 <= s < 0x88 else 'A_DTS' if 0x88 <= s < 0x90 else 'A_PCM/INT/BIG' if 0xa0 <= s < 0xa8 else 'S_VOBSUB' if 0x20 <= s < 0x40 else 'A_MPEG/L2' if 0xc0 <= s < 0xc8 else None

def split(buf):
    """{stream: [(sector, payload, pts, bytes before the first frame that starts here or None)]} without the video"""
    r = {}
    for p in range(0, len(buf), SEC):
        if buf[p:p+4] != b'\0\0\1\xba': continue
        o = p + 14 + (buf[p+13] & 7)
        while o + 9 <= p + SEC and buf[o:o+3] == b'\0\0\1':
            i = buf[o+3]; e = o + 6 + (buf[o+4] << 8 | buf[o+5])
            if e > p + SEC: break
            if (i == 0xbd or 0xc0 <= i < 0xc8) and buf[o+6] & 0xc0 == 0x80:
                a = o + 9 + buf[o+8]; t = signed(stamps.ts(buf, o + 9)) if buf[o+7] & 0x80 else None
                if i != 0xbd: r.setdefault(i, []).append((p, buf[a:e], t, None))
                elif a + 7 < e:
                    s = buf[a]
                    if 0x80 <= s < 0x90: f = buf[a+2] << 8 | buf[a+3]; r.setdefault(s, []).append((p, buf[a+4:e], t, f - 1 if f else None))
                    elif 0xa0 <= s < 0xa8: f = buf[a+2] << 8 | buf[a+3]; r.setdefault(s, []).append((p, buf[a:e], t, f - 4 if f > 3 else None))
                    elif 0x20 <= s < 0x40: r.setdefault(s, []).append((p, buf[a+1:e], t, None))
            o = e
    return r

def sound(c, P, N):
    """[(sector, ticks, frame)] of the frames that start in packets P; the last one may end in the packets N of the next VOBU"""
    out = []
    if c == 'A_PCM/INT/BIG':
        t = None
        for p, d, pts, first in P:
            q, bits, ch = pcm(d)
            rate = 96000 if d[5] >> 4 & 3 == 1 else 48000; per = 90000 / (rate * ch * bits // 8)
            if pts is not None: t = pts - max(0, first or 0) * 90000 / (rate * ch * (2, 2.5, 3, 3)[d[5] >> 6])
            if t is not None and q: out.append((p, t, q)); t += len(q) * per
        return out
    size = FRAME[c]; b = b''.join(x[1] for x in P); at = []; n = 0; stamp = []
    for x in P: at.append(n); n += len(x[1])
    for k, x in enumerate(P):
        if x[2] is not None: stamp.append((at[k] + (x[3] or 0), x[2]))
    o = next((at[k] + x[3] for k, x in enumerate(P) if x[3] is not None), None)
    if o is None: o = 0
    more = b''.join(x[1] for x in N[:4]); t = None; k = 0; w = b + more
    while o < n:
        z = size(w, o)
        if not z or (o + z[0] < len(w) - 1 and not size(w, o + z[0]) and o + z[0] + 10 < n):      # not at a frame: look for the next one
            if not z:
                o += 1; q = w.find({'A_AC3': b'\x0b\x77', 'A_DTS': b'\x7f\xfe\x80\x01'}.get(c, b'\xff'), o)
                if q < 0: break
                o = q; continue
        while k < len(stamp) and stamp[k][0] <= o: t = stamp[k][1]; k += 1
        if o + z[0] > len(w): break
        if o + z[0] > n + 64 and o + z[0] + 10 < len(w) and not size(w, o + z[0]): break           # the sound does not go on in the next VOBU (a few bytes short at a cell's end: passed on as it is)
        if t is None and stamp:
            m = o; c2 = 0
            while m < stamp[0][0]:
                y = size(w, m)
                if not y: break
                c2 += y[1]; m += y[0]
            t = stamp[0][1] - c2
        if t is not None: out.append((P[bisect.bisect_right(at, o) - 1][0], t, w[o:o+z[0]])); t += z[1]
        o += z[0]
    return out

def subs(P, N):
    out = []; q = [x + (True,) for x in P] + [x + (False,) for x in N]; k = 0
    while k < len(q) and q[k][4]:
        p, d, t, _, _ = q[k]; k += 1
        if t is None or len(d) < 4: continue
        n = d[0] << 8 | d[1]; b = d
        while len(b) < n and k < len(q) and q[k][2] is None: b += q[k][1]; k += 1
        if n > 4 and len(b) >= n: out.append((p, t, b[:n]))
    return out

def video(buf):
    """[(sector, ticks, frame, key frame?)], two fields of one picture together"""
    P = stamps.packets(buf)
    if not P: return []
    es, at, pics, field, own = stamps.look(buf, P)
    T, _ = stamps.times(pics, field, own); out = []
    for i, x in enumerate(pics):
        if x[4] or i not in T: continue
        e = next((y[0] for y in pics[i+1:i+3] if not y[4]), len(es)); s = 0 if i == 0 else x[0]
        out.append((P[bisect.bisect_right(at, s) - 1][0], signed(T[i]), es[s:e], x[1] == 1))
    return out

def cluster(buf, nxt, tracks, lost=None):
    """one VOBU as a cluster of len(buf) // SEC * OUT bytes; nxt = the VOBU after it (sound frames run on into it)"""
    room = len(buf) // SEC * OUT; B = []
    try: V = video(buf)
    except (ValueError, IndexError, KeyError): V = []
    for s, t, d, k in V: B.append((s, 0, t, d, 1, k))
    A, N = split(buf), split(nxt)
    for s, P in A.items():
        n = tracks.get(s)
        if n: B += [(x[0], n, x[1], x[2], n, True) for x in (subs(P, N.get(s, [])) if 0x20 <= s < 0x40 else sound(codec(s), P, N.get(s, [])))]
    B.sort(key=lambda x: x[:2] if x[1] else (x[0], 0)); B = [x for x in B if x[2] >= -45]
    if not B: return void(room)
    base = max(0, ms(int(next((x[2] for x in B if x[4] == 1 and x[5]), B[0][2])))); o = [ui('e7', base)]; n = len(o[0]) + 12
    for s, _, t, d, tr, k in B:
        r = ms(int(t)) - base; h = b'\xa3' + (1 << 28 | len(d) + 4).to_bytes(4, 'big') + bytes([0x80 | tr]) + struct.pack('>h', r) + (b'\x80' if k else b'\0') if -32768 <= r < 32768 else None
        if not h or n + len(h) + len(d) + 2 > room:
            if lost is not None: lost.append((tr, t, len(d)))
            continue
        o += [h, d]; n += len(h) + len(d)
    b = b''.join(o); return b'\x1f\x43\xb6\x75' + (1 << 56 | len(b)).to_bytes(8, 'big') + b + void(room - 12 - len(b))

def head(tracks, cues, seconds, sectors, uid):
    """tracks: dicts (number, codec, ...); cues: [(ms, sector)]"""
    T = []
    for t in tracks:
        d = ui('d7', t['n']) + ui('73c5', t['n']) + ui('83', {'V': 1, 'A': 2, 'S': 17}[t['codec'][0]]) + ui('9c', 0) + ui('88', int(t.get('default', False))) + st('22b59c', t.get('lang') or 'und') + st('86', t['codec'])
        if t.get('name'): d += st('536e', t['name'])
        if t.get('private'): d += el('63a2', bytes.fromhex(t['private']))
        if t['codec'][0] == 'V': d += ui('23e383', t['frame']) + el('e0', ui('9a', 1) + ui('9d', t.get('order', 1)) + ui('b0', t['w']) + ui('ba', t['h']) + ui('54b0', t['dw']) + ui('54ba', t['h']))
        if t['codec'][0] == 'A': d += el('e1', el('b5', struct.pack('>d', t['rate'])) + ui('9f', t['ch']) + (ui('6264', t['bits']) if t.get('bits') else b''))
        T.append(el('ae', d))
    T = el('1654ae6b', b''.join(T)); I = el('1549a966', ui('2ad7b1', 1000000) + st('4d80', 'dvdfs') + st('5741', 'dvdfs') + el('4489', struct.pack('>d', seconds * 1000)) + el('73a4', bytes.fromhex(uid)))
    E = el('1a45dfa3', ui('4286', 1) + ui('42f7', 1) + ui('42f2', 4) + ui('42f3', 8) + st('4282', 'matroska') + ui('4287', 4) + ui('4285', 2))
    w = lambda i, v: bytes.fromhex(i) + b'\x88' + v.to_bytes(8, 'big')         # fixed width: positions are known before the sizes are
    def seek(a, b, c): return el('114d9b74', b''.join(el('4dbb', el('53ab', bytes.fromhex(i)) + w('53ac', p)) for i, p in (('1549a966', a), ('1654ae6b', b), ('1c53bb6b', c))))
    z = len(seek(0, 0, 0)); q = lambda base: el('1c53bb6b', b''.join(el('bb', w('b3', t) + el('b7', ui('f7', 1) + w('f1', base + s * OUT))) for t, s in cues))
    n = z + len(I) + len(T) + len(q(0)); total = len(E) + 12 + n; pad = -(total + 9) % 4096 + 9; base = n + pad       # clusters start on a 4 KB boundary
    b = E + b'\x18\x53\x80\x67' + (1 << 56 | base + sectors * OUT).to_bytes(8, 'big') + seek(z, z + len(I), z + len(I) + len(T)) + I + T + q(base) + void(pad)
    return b
