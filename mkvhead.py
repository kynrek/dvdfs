"""Tracks and key-frame index of a title, for mkv.py; made once per title by scan.py and kept in cache/mkv/<key>.json + .head"""
import json, os, re
import dvdfs, mkv, stamps
from dvdfs import SEC, u32
OUT = dvdfs.CACHE + '/mkv/'; VER = 1
L3 = {'en':'eng','fr':'fre','es':'spa','de':'ger','it':'ita','ja':'jpn','pt':'por','zh':'chi','ko':'kor','nl':'dut','sv':'swe','no':'nor','da':'dan','fi':'fin','ru':'rus','he':'heb','iw':'heb','el':'gre','pl':'pol','cs':'cze','hu':'hun','th':'tha','tr':'tur','ar':'ara','la':'lat','is':'ice','hr':'hrv','hi':'hin','id':'ind','vi':'vie','uk':'ukr','ro':'rum','sk':'slo','sl':'slv','bg':'bul','et':'est','lv':'lav','lt':'lit'}

def ifo(f, toc, a):
    """languages and subtitle colours: {'audio': {stream: (lang, note)}, 'sub': {stream: (lang, note)}, 'pal': [...]} for the title that holds byte a"""
    v = {t['path'].split('/')[-1].upper(): t for t in toc}; s = a // SEC; r = {'audio': {}, 'sub': {}, 'pal': None}
    n = next((n for n, t in v.items() if re.fullmatch(r'VTS_\d\d_[1-9]\.VOB', n) and t['sector'] <= s < t['sector'] + -(-t['size'] // SEC)), None)
    if not n or n[:7] + '0.IFO' not in v: return r
    b0 = v[n[:7] + '1.VOB']['sector']; i = v[n[:7] + '0.IFO']; f.seek(i['sector'] * SEC); d = f.read(i['size'])
    if d[:12] != b'DVDVIDEO-VTS': return r
    o = u32(d, 0xcc) * SEC; best = None
    for k in range(d[o] << 8 | d[o+1]):
        g = o + u32(d, o + 12 + 8 * k); c = g + (d[g+0xe8] << 8 | d[g+0xe9])
        if c == g: continue
        for q in range(d[g+3]):
            x = c + 24 * q
            if b0 + u32(d, x + 8) <= s <= b0 + u32(d, x + 20) and (best is None or d[g+3] > d[best+3]): best = g
    if best is None: return r
    g = best; lang = lambda x: L3.get(x.decode('latin1').lower().strip('\0 '), 'und')
    for k in range(min(8, d[0x203])):
        x = d[0x204+8*k:0x20c+8*k]; m = d[g+0xc+2*k]; c = x[0] >> 5; base = {0: 0x80, 2: 0xc0, 3: 0xc0, 4: 0xa0, 6: 0x88}.get(c)
        if m & 0x80 and base is not None: r['audio'].setdefault(base + (m & 7), (lang(x[2:4]) if x[0] >> 2 & 3 == 1 else 'und', {2: 'For the visually impaired', 3: 'Commentary', 4: 'Commentary 2'}.get(x[5])))
    for k in range(min(32, d[0x255])):
        x = d[0x256+6*k:0x25c+6*k]; m = d[g+0x1c+4*k:g+0x20+4*k]
        if m[0] & 0x80:
            for w in dict.fromkeys((m[0] & 31, m[1] & 31, m[2] & 31)): r['sub'].setdefault(0x20 + w, (lang(x[2:4]) if x[0] & 3 == 1 else 'und', {5: 'Captions', 6: 'Captions', 7: 'Captions', 9: 'Forced', 13: 'Commentary', 14: 'Commentary', 15: 'Commentary'}.get(x[5])))
    pal = []
    for k in range(16):
        _, y, cr, cb = d[g+0xa4+4*k:g+0xa8+4*k]; y = 1.164 * (y - 16); c = (y + 1.596 * (cr - 128), y - .813 * (cr - 128) - .391 * (cb - 128), y + 2.018 * (cb - 128))
        pal.append('%02x%02x%02x' % tuple(min(255, max(0, round(z))) for z in c))
    r['pal'] = pal; return r

def cues(f, ex):
    """[(ms, sector in the title)] of the key frame that starts each VOBU, going from nav pack to nav pack"""
    r = []
    for off, p, ln, add in ex:
        s, e = p, p + ln
        while s < e:
            f.seek(s); b = f.read(8 * SEC)
            if not stamps.nav(b, 0) or len(b) < SEC: s += SEC; continue
            for q in range(SEC, len(b) - SEC + 1, SEC):
                if b[q:q+4] != b'\0\0\1\xba': break
                if stamps.nav(b, q): break
                o = q + 14 + (b[q+13] & 7)
                if b[o:o+4] == b'\0\0\1\xe0':
                    if b[o+6] & 0xc0 == 0x80 and b[o+7] & 0x80:
                        t = mkv.signed((stamps.ts(b, o + 9) + add) & stamps.M33)
                        if b[o+9+b[o+8]:o+13+b[o+8]] == b'\0\0\1\xb3' and t >= -45 and (not r or mkv.ms(t) > r[-1][0]): r.append((max(0, mkv.ms(t)), (off + s - p) // SEC))
                    break
            s += (u32(b, 0x40f) + 1) * SEC
    return r

def make(v, toc, bits=48):
    """v: entry of library.json"""
    idx = json.load(open(f"{dvdfs.CACHE}/idx/{v['key']}.json")); idx['starts'] = [x[0] for x in idx['extents']]; n = idx['size'] // SEC
    with open(v['iso'], 'rb', buffering=0) as f: L = ifo(f, toc, idx['extents'][0][1]); C = cues(f, idx['extents'])
    fd = os.open(v['iso'], os.O_RDONLY); found = {}; vid = None
    try:
        for k in range(bits):          # which streams are really there
            s = n * k // bits; b = dvdfs.read_at(fd, idx, 512 * SEC, s * SEC)
            for i, P in mkv.split(b).items():
                if not mkv.codec(i): continue
                x = found.setdefault(i, [0, None, None]); x[0] += 1
                if x[1] is None and mkv.codec(i)[0] == 'A': x[1] = sound_info(i, P)
            if vid is None or vid[2] is None:
                es = b''.join(bytes(b[y[2]:y[3]]) for y in stamps.packets(b)); q = es.find(b'\0\0\1\xb3')
                if q >= 0:
                    e = min(x for x in (es.find(b'\0\0\1\xb8', q), es.find(b'\0\0\1\0', q), q + 400) if x > 0); h = es[q:e]; vid = (h[4] << 4 | h[5] >> 4, (h[5] & 15) << 8 | h[6], h)
    finally: os.close(fd)
    w, h, seq = vid; wide = seq[7] >> 4 == 3; rate = {1: 41708333, 2: 41666667, 3: 40000000, 4: 33366667, 5: 33333333}.get(seq[7] & 15, 33366667)
    T = [dict(n=1, id=0xe0, codec='V_MPEG2', private=seq.hex(), w=w, h=h, dw=round((h * 16 / 9 if wide else h * 4 / 3)) if h in (480, 576, 240, 288) else w, frame=rate, default=True)]
    A = [i for i in [*L['audio'], *sorted(found)] if i in found and i >= 0x80 and found[i][1]]; S = [i for i in [*L['sub'], *sorted(found)] if i in found and i < 0x40]
    for i in dict.fromkeys(A):
        l, note = L['audio'].get(i, ('und', None)); T.append(dict(n=len(T) + 1, id=i, codec=mkv.codec(i), lang=l, name=note, default=len(T) == 1, **found[i][1]))
    pal = L['pal'] or ['000000', 'ffffff', '808080', '404040'] * 4
    for i in dict.fromkeys(S):
        l, note = L['sub'].get(i, ('und', None)); T.append(dict(n=len(T) + 1, id=i, codec='S_VOBSUB', lang=l, name=note, private=(f"size: {w}x{h}\npalette: " + ', '.join(pal) + '\n').encode().hex()))
    b = mkv.head(T, C, idx['seconds'], n, v['key']); os.makedirs(OUT, exist_ok=True)
    for x, d in (('.head', b), ('.json', json.dumps({'ver': VER, 'head': len(b), 'cues': len(C), 'tracks': T}).encode())):
        t = f"{OUT}{v['key']}{x}.{os.getpid()}.tmp"
        with open(t, 'wb') as g: g.write(d)
        os.replace(t, OUT + v['key'] + x)
    return len(C), T

def sound_info(i, P):
    c = mkv.codec(i)
    if c == 'A_PCM/INT/BIG': d = P[0][1]; return dict(ch=(d[5] & 7) + 1, rate=96000. if d[5] >> 4 & 3 == 1 else 48000., bits=16 if d[5] >> 6 == 0 else 24)
    for _, d, t, first in P:
        o = first or 0; z = mkv.FRAME[c](d, o)
        if not z: continue
        if c == 'A_AC3':
            m = d[o+6] >> 5 if len(d) > o + 7 else 2; w = d[o+6] << 8 | d[o+7]; k = 13 - (2 if m & 1 and m != 1 else 0) - (2 if m & 4 else 0) - (2 if m == 2 else 0)
            return dict(ch=(2, 1, 2, 3, 3, 4, 4, 5)[m] + (w >> k - 1 & 1), rate={2880: 48000., 4320: 32000.}.get(z[1], 44100.))
        if c == 'A_DTS': return dict(ch=6 if (d[o+7] & 15) << 2 | d[o+8] >> 6 > 5 else 2, rate=48000.)
        return dict(ch=1 if d[o+3] >> 6 == 3 else 2, rate=round(1152 * 90000 / z[1]) * 1.)
    return None
