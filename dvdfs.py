#!/usr/bin/env python3
"""dvdfs: shows the films and episodes inside DVD ISOs as ordinary .mkv files (read-only, nothing is copied or re-encoded).

A file is a list of stretches of an ISO, worked out by scan.py (library.json + cache/idx in the data folder). DVD clocks restart inside a title, so the
timestamps (SCR, PTS, DTS, NAV times) are rewritten while reading; picture and sound bytes pass through unchanged.   See README.md
  dvdfs.py mount <dir>      run (data folder: $DVDFS_DATA, default ./data)
"""
import bisect, collections, errno, json, os, re, stat, struct, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import stamps, fast, mkv
HERE = os.path.dirname(os.path.abspath(__file__)); DATA = os.path.abspath(os.environ.get('DVDFS_DATA', HERE + '/data')); LIB = DATA + '/library.json'; SEC = 2048; WRAP = 1 << 32
CACHE = DATA + '/cache'

def u32(b, o): return struct.unpack_from('>I', b, o)[0]

def build_index(iso, ranges):
    """extents [[file offset, ISO offset, length, ticks to add]], walking the NAV pack at the start of every VOBU.
    Multi-angle and branching stretches are interleaved on the disc: only the pieces of this version are followed."""
    ex, n, prev_end, off, total, holes, scr, looked, k = [], 0, None, 0, 0, 0, 0, 0, 0
    def put(p, ln, add):
        nonlocal n
        if ex and ex[-1][1] + ex[-1][2] == p and ex[-1][3] == add: ex[-1][2] += ln
        else: ex.append([n, p, ln, add])
        n += ln
    with open(iso, 'rb', buffering=0) as f:
        for a, b in ranges:
            pos, vob, skip = a, None, False
            while pos < b:
                f.seek(pos); s = f.read(SEC)
                if len(s) < SEC: break
                if s[:4] != b'\0\0\1\xba' or s[0x26:0x2a] != b'\0\0\1\xbf' or s[0x400:0x404] != b'\0\0\1\xbf':
                    holes += 1; pos += SEC; continue      # unread or copy-protection filler: no video in it
                st, en, ea = u32(s, 0x39), u32(s, 0x3d), u32(s, 0x40f); cat = s[0x427] << 8 | s[0x428]; vid = s[0x41f] << 8 | s[0x420]
                if skip:                                # past our last piece: step over the other versions' last pieces
                    if cat & 0x4000 and vid != vob: pos += (ea + 1) * SEC; continue
                    skip = False
                vob = vid
                if prev_end is None: off = -st
                elif st != prev_end: off += prev_end - st
                put(pos, (ea + 1) * SEC, off)
                prev_end = en; total = en + off; k += 1
                if k % 40 == 0 and ea > 2:
                    f.seek(pos + SEC * (1 + ea // 2)); q = f.read(SEC); looked += 1; scr += len(q) == SEC and q[:4] == b'\0\0\1\xba' and q[14:17] == b'\0\0\1' and (q[17] == 0xbd or q[17] >= 0xc0) and bool(q[20] & 0x30)
                nxt = pos + (ea + 1) * SEC
                if cat & 0x4000 and cat & 0x1000:       # last VOBU of an interleaved piece
                    sa = u32(s, 0x42d)
                    if 0 < sa < 0x3fffffff: nxt = pos + sa * SEC
                    else: skip = True
                pos = nxt
    return {'extents': ex, 'size': n, 'seconds': round(total / 90000, 2), 'odd_sectors': holes, 'scrambled': scr, 'looked': looked}

def cells(f, toc, a):
    """{first sector: (last VOBU sector, last sector, interleaved)} for the title set whose video holds byte a (absolute sectors)"""
    v = {t['path'].split('/')[-1].upper(): t for t in toc}; sec = a // SEC
    for n, t in v.items():
        if re.fullmatch(r'VTS_\d\d_[1-9]\.VOB', n) and t['sector'] <= sec < t['sector'] + -(-t['size'] // SEC): break
    else: return {}
    b0 = v[n[:7] + '1.VOB']['sector']; i = v[n[:7] + '0.IFO']; f.seek(i['sector'] * SEC); d = f.read(i['size']); o = u32(d, 0xcc) * SEC; out = {}
    if d[:12] != b'DVDVIDEO-VTS': return {}
    for k in range(d[o] << 8 | d[o+1]):
        g = o + u32(d, o + 12 + 8 * k); c = g + (d[g+0xe8] << 8 | d[g+0xe9])
        if c == g: continue
        for q in range(d[g+3]):
            x = c + 24 * q; out[b0 + u32(d, x + 8)] = (b0 + u32(d, x + 16), b0 + u32(d, x + 20), bool(d[x] & 4))
    return out

def quick_index(iso, ranges, toc):
    """the same result as build_index from two reads per cell; None when the disc's index doesn't line up or versions are interleaved"""
    ex, n, prev_end, off, total, scr, looked = [], 0, None, 0, 0, 0, 0
    with open(iso, 'rb', buffering=0) as f:
        for a, b in ranges:
            C = cells(f, toc, a); s = a // SEC
            while s < b // SEC:
                if s not in C or C[s][2] or C[s][1] >= b // SEC: return None
                lv, last, _ = C[s]; f.seek(s * SEC); x = f.read(SEC); f.seek(lv * SEC); y = f.read(SEC)
                if any(z[:4] != b'\0\0\1\xba' or z[0x26:0x2a] != b'\0\0\1\xbf' or z[0x400:0x404] != b'\0\0\1\xbf' for z in (x, y)) or x[0x41f:0x421] != y[0x41f:0x421]: return None
                st, en = u32(x, 0x39), u32(y, 0x3d)
                if prev_end is None: off = -st
                elif st != prev_end: off += prev_end - st
                ln = (last - s + 1) * SEC
                if ex and ex[-1][1] + ex[-1][2] == s * SEC and ex[-1][3] == off: ex[-1][2] += ln
                else: ex.append([n, s * SEC, ln, off])
                n += ln; prev_end = en; total = en + off
                f.seek((s + (last - s) // 2) * SEC); q = f.read(SEC); looked += 1; scr += len(q) == SEC and q[:4] == b'\0\0\1\xba' and q[14:17] == b'\0\0\1' and (q[17] == 0xbd or q[17] >= 0xc0) and bool(q[20] & 0x30)
                s = last + 1
    return {'extents': ex, 'size': n, 'seconds': round(total / 90000, 2), 'odd_sectors': 0, 'scrambled': scr, 'looked': looked, 'quick': 1}

def add_ts(buf, o, add):
    """5-byte PTS/DTS field"""
    v = ((buf[o] >> 1) & 7) << 30 | buf[o+1] << 22 | (buf[o+2] >> 1) << 15 | buf[o+3] << 7 | buf[o+4] >> 1
    v = (v + add) & 0x1ffffffff
    buf[o] = buf[o] & 0xf0 | (v >> 29) & 0xe | 1; buf[o+1] = v >> 22 & 255; buf[o+2] = v >> 14 & 254 | 1
    buf[o+3] = v >> 7 & 255; buf[o+4] = v << 1 & 254 | 1

def patch(buf, p, add):
    """rewrite the clocks of the 2048-byte pack at p"""
    if buf[p:p+4] != b'\0\0\1\xba' or buf[p+4] & 0xc0 != 0x40: return
    x = int.from_bytes(buf[p+4:p+10], 'big')
    scr = (x >> 43 & 7) << 30 | (x >> 27 & 0x7fff) << 15 | x >> 11 & 0x7fff
    scr = (scr + add) & 0x1ffffffff
    x = x & ~(7 << 43 | 0x7fff << 27 | 0x7fff << 11) | (scr >> 30) << 43 | (scr >> 15 & 0x7fff) << 27 | (scr & 0x7fff) << 11
    buf[p+4:p+10] = x.to_bytes(6, 'big')
    o, end = p + 14 + (buf[p+13] & 7), p + SEC
    while o + 9 <= end and buf[o:o+3] == b'\0\0\1':
        sid, ln = buf[o+3], buf[o+4] << 8 | buf[o+5]
        if sid == 0xbf and buf[o+6] == 0 and o - p == 0x26:
            for q in (0x39, 0x3d, 0x41):
                v = u32(buf, p + q)
                if v: struct.pack_into('>I', buf, p + q, (v + add) % WRAP)
        elif (sid == 0xbd or 0xc0 <= sid <= 0xef) and buf[o+6] & 0xc0 == 0x80:
            fl = buf[o+7] >> 6
            if fl & 2: add_ts(buf, o + 9, add)
            if fl == 3: add_ts(buf, o + 14, add)
        o += 6 + ln

def read_at(fd, idx, size, offset):
    n = idx['size']
    if offset >= n: return b''
    size = min(size, n - offset); s = offset // SEC * SEC; e = min(n, -(-(offset + size) // SEC) * SEC); buf = bytearray(); ex = idx['extents']
    k = bisect.bisect_right(idx['starts'], s) - 1
    while s + len(buf) < e:
        o, p, ln, add = ex[k]; at = s + len(buf) - o; want = min(ln - at, e - s - len(buf)); start = len(buf)
        while len(buf) - start < want:
            c = os.pread(fd, want - (len(buf) - start), p + at + len(buf) - start)
            if not c: raise OSError(errno.EIO, 'short read')
            buf += c
        if fast.C: fast.patch(buf, start, add)
        else:
            for q in range(start, len(buf) - SEC + 1, SEC): patch(buf, q, add)
        k += 1
    return bytes(buf[offset - s:offset - s + size])

CHUNK = 8 << 20          # one read from the ISO while playing on
AHEAD = 192 << 20        # converted video kept ready ahead of a player (about 4 minutes)
KEEP = 4 << 30           # memory for all converted video together; the least recently used goes first
START = 3 << 20          # read this much in a row before the read-ahead starts (Plex also opens files just to look at them)
IDLE = 300               # seconds a closed title stays in memory
SPARE = 40               # closed titles kept at most
MAXV = 4096              # a VOBU is about half a second; anything longer than this many sectors is passed through

class Reader:
    """turns stretches of an open ISO into VOBUs; not shared between threads"""
    def __init__(self, t): self.t, self.o, self.b = t, 0, b''
    def raw(self, s, n, big):
        """sectors s .. s+n (or up to the end) are in self.b, which starts at sector self.o"""
        n = min(n, self.t.n - s)
        if not (self.o <= s and s + n <= self.o + len(self.b) // SEC):
            keep = self.b[(s - self.o) * SEC:] if self.o <= s < self.o + len(self.b) // SEC else b''; at = s + len(keep) // SEC
            self.b = keep + read_at(self.t.fd, self.t.idx, max((n - len(keep) // SEC) * SEC, big), at * SEC); self.o = s
    def nav(self, s, back=False):
        x = s - self.o
        if fast.C: r = fast.C.navback(self.b, x) if back else fast.C.nav(self.b, x, len(self.b) // SEC)
        else: r = next((q for q in (range(x, -1, -1) if back else range(x, len(self.b) // SEC)) if stamps.nav(self.b, q * SEC)), -1)
        return r + self.o if r >= 0 else None
    def vobu(self, s, big):
        """(first sector, sectors, converted bytes) of the VOBU that sector s is in"""
        a = None
        if self.o <= s < self.o + len(self.b) // SEC: a = self.nav(s, True)
        if a is None or s - a >= MAXV:
            for w in (512, MAXV):
                f = max(0, s - w + 1); self.raw(f, s - f + 1, max(big, (s - f + 513) * SEC)); a = self.nav(s, True)
                if a is not None: break
        if a is not None and s - a < MAXV:
            for w in (512, MAXV + 1):
                self.raw(a, w, big); e = self.nav(a + 1)
                if e is not None or self.o + len(self.b) // SEC >= self.t.n: break
            e = e or self.t.n
            if e - a < MAXV:
                if self.t.tracks is None: return a, e - a, fast.fill(self.b[(a - self.o) * SEC:(e - self.o) * SEC])
                x = e
                if e < self.t.n:             # Matroska: the last sound frame ends in the next VOBU
                    for w in (512, MAXV + 1):
                        self.raw(a, e - a + w, big); x = self.nav(e + 1)
                        if x is not None or self.o + len(self.b) // SEC >= self.t.n: break
                    x = min(x or self.t.n, e + MAXV)
                q = self.b[(a - self.o) * SEC:(e - self.o) * SEC]
                try: c = mkv.cluster(q, self.b[(e - self.o) * SEC:(x - self.o) * SEC], self.t.tracks)
                except Exception as z: print('cluster', a, repr(z), flush=True); c = mkv.void((e - a) * stamps.OUT)
                return a, e - a, c
        self.raw(s, 1, big); q = (s - self.o) * SEC; return s, 1, stamps.plain(self.b[q:q + SEC]) if self.t.tracks is None else mkv.void(stamps.OUT)

class Title:
    """An open title as players get it: every frame has its own time stamp (stamps.py), so each 2048-byte sector becomes stamps.OUT bytes.
    Shared by everyone who has the file open; converted VOBUs stay in memory (all titles together: KEEP)."""
    all, lru, used, lock = {}, collections.OrderedDict(), 0, threading.Lock()      # lock: these four, and starts/data of every title
    @classmethod
    def open(cls, iso, key, idx, tracks=None):
        now = time.time()
        with cls.lock:
            idle = sorted((t.left, k) for k, t in cls.all.items() if not t.refs)
            for i, (left, k) in enumerate(idle):       # a Plex scan opens thousands of titles in a row: keep only the last few
                if now - left > IDLE or i < len(idle) - SPARE: cls.drop(k)
            t = cls.all.get((iso, key, tracks is None))
            if not t: t = cls.all[iso, key, tracks is None] = cls(iso, idx, tracks)
            t.refs += 1; return t
    @classmethod
    def drop(cls, k):
        t = cls.all.pop(k)
        for a in t.data: cls.used -= len(t.data[a][1]); cls.lru.pop((t, a), None)
        t.data, t.starts = {}, []; t.stop = True
        if not t.busy: os.close(t.fd)              # a running read-ahead closes it itself
    def __init__(self, iso, idx, tracks=None):
        self.tracks = tracks                       # {stream: track number} when shown as Matroska (mkv.py)
        self.fd, self.idx, self.n = os.open(iso, os.O_RDONLY), idx, idx['size'] // SEC; self.refs, self.left, self.stop, self.busy = 0, 0, False, False
        self.starts, self.data = [], {}; self.near = Reader(self); self.one = threading.Lock(); self.pos = 0
    def close(self):
        with Title.lock: self.refs -= 1; self.left = time.time()
    def get(self, s):
        with Title.lock:
            k = bisect.bisect_right(self.starts, s) - 1
            if k >= 0:
                a = self.starts[k]; n, b = self.data[a]
                if s < a + n: Title.lru.move_to_end((self, a)); return a, n, b
    def put(self, v):
        a, n, b = v
        if len(b) != n * stamps.OUT: raise OSError(errno.EIO, 'size')
        with Title.lock:
            if a not in self.data and not self.stop:
                self.data[a] = (n, b); bisect.insort(self.starts, a); Title.lru[self, a] = 1; Title.used += len(b)
                while Title.used > KEEP:
                    (t, x), _ = Title.lru.popitem(last=False); Title.used -= len(t.data.pop(x)[1]); del t.starts[bisect.bisect_left(t.starts, x)]
        return v
    def read(self, size, offset, seq):
        end = min(offset + size, self.n * stamps.OUT); out = []
        while offset < end:
            s = offset // stamps.OUT; v = self.get(s)
            if not v:
                with self.one: v = self.get(s) or self.put(self.near.vobu(s, 1 << 20))
            q = offset - v[0] * stamps.OUT; c = v[2][q:q + end - offset]; out.append(c); offset += len(c)
        if seq >= START:
            self.pos = end // stamps.OUT
            if not self.busy and self.pos < self.n:
                with Title.lock: go = not self.busy and not self.stop; self.busy = self.busy or go
                if go: threading.Thread(target=self.ahead, daemon=True).start()
        return b''.join(out)
    def ahead(self):
        """keep AHEAD bytes ready in front of the last sequential reader; ends when nobody has the file open or reads on"""
        r, s, quiet = Reader(self), self.pos, 0
        try:
            while self.refs and not self.stop and quiet < 600:
                p = self.pos; far = p + AHEAD // stamps.OUT
                if not p <= s <= far + MAXV: s = p; r = Reader(self)        # the player jumped
                if s >= min(far, self.n): time.sleep(.1); quiet = quiet + 1 if p == self.pos else 0; continue
                v = self.get(s) or self.put(r.vobu(s, CHUNK)); s = v[0] + v[1]; quiet = 0
        except OSError as x: print('read-ahead stopped:', x, flush=True)
        finally:
            with Title.lock:
                self.busy = False
                if self.stop: os.close(self.fd)

def mount(where):
    try: from fusepy import FUSE, FuseOSError, Operations      # Debian / Ubuntu: python3-fusepy
    except ImportError: from fuse import FUSE, FuseOSError, Operations      # pip install fusepy
    class FS(Operations):
        def __init__(self): self._mutex = threading.Lock(); self.open_ = {}; self.next = 1; self.when = 0; self.files = {}; self.dirs = {'/': {'TV', 'Movies'}, '/TV': set(), '/Movies': set()}; self.refresh()
        def refresh(self):
            """library.json (written by scan.py) is the list of files; reread when it changes"""
            try: m = os.stat(LIB).st_mtime_ns
            except OSError: return
            if m == self.when: return
            f = json.load(open(LIB)); dirs = {'/': set(), '/TV': set(), '/Movies': set()}
            for p in [*f, '/TV', '/Movies']:
                while p != '/':
                    q, n = os.path.split(p); dirs.setdefault(q, set()).add(n); p = q
            self.files, self.dirs, self.when = f, dirs, m
        def getattr(self, path, fh=None):
            self.refresh()
            if path in self.dirs: return dict(st_mode=stat.S_IFDIR | 0o555, st_nlink=2, st_mtime=1766000000)
            v = self.files.get(path)
            if not v: raise FuseOSError(errno.ENOENT)
            return dict(st_mode=stat.S_IFREG | 0o444, st_nlink=1, st_size=v.get('head', 0) + v['size'] // SEC * stamps.OUT, st_mtime=v['mtime'])
        def readdir(self, path, fh):
            self.refresh()
            if path not in self.dirs: raise FuseOSError(errno.ENOENT)
            return ['.', '..', *sorted(self.dirs[path])]
        def open(self, path, flags):
            v = self.files.get(path)
            if not v: raise FuseOSError(errno.ENOENT)
            if flags & (os.O_WRONLY | os.O_RDWR): raise FuseOSError(errno.EROFS)
            i = json.load(open(f"{CACHE}/idx/{v['key']}.json")); i['starts'] = [x[0] for x in i['extents']]; h = tr = None
            if v.get('head'):
                with open(f"{CACHE}/mkv/{v['key']}.head", 'rb') as g: h = g.read()
                if len(h) != v['head']: raise FuseOSError(errno.EIO)
                tr = {x['id']: x['n'] for x in json.load(open(f"{CACHE}/mkv/{v['key']}.json"))['tracks']}
            t = Title.open(v['iso'], v['key'], i, tr)
            with self._mutex: n = self.next; self.next += 1; self.open_[n] = [t, 0, 0, h or b'']        # title, where the next read is expected, bytes read in a row, Matroska head
            return n
        def read(self, path, size, offset, fh):
            o = self.open_[fh]; o[2] = o[2] + size if abs(offset - o[1]) <= 1 << 20 else 0; o[1] = offset + size      # the kernel may swap two reads
            h = o[3]; b = h[offset:offset + size]
            return b + o[0].read(size - len(b), offset + len(b) - len(h), o[2]) if len(b) < size else b
        def release(self, path, fh):
            with self._mutex: t = self.open_.pop(fh)[0]
            t.close(); return 0
        def statfs(self, path): return dict(f_bsize=4096, f_frsize=4096, f_blocks=1, f_bavail=0, f_bfree=0)
    FUSE(FS(), where, foreground=True, ro=True, allow_other=True, fsname='dvdfs', max_read=131072)

if __name__ == '__main__':
    if sys.argv[1:2] == ['mount']: mount(sys.argv[2])
    else: sys.exit(__doc__)
