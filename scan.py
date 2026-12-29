#!/usr/bin/env python3
"""Works out what dvdfs shows: reads the title list of every DVD ISO and writes library.json.

  scan.py DIR ...              scan the ISOs in these folders (and below) and update the library
  scan.py --titles FILE.iso    list a disc's titles with their lengths (to write names.json)
  scan.py --plan DIR ...       show what would be served and what was left out; write nothing
  scan.py --force DIR ...      also when many files would disappear

What a disc is comes from its file name:
  Some Film (1999).iso                        the longest title, as a film
  Some Show (1990) - S01E01-E04.iso           the episode-length titles, in disc order
or, when that is not enough, from names.json in the data folder (see README.md).
"""
import fcntl, hashlib, json, os, re, statistics, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import dvdfs, mkvhead
from dvdfs import SEC, u32

def u16(b, o): return b[o] << 8 | b[o+1]

# ---------- the disc ----------
def toc_of(f):
    """[{path, sector, size}] of the files on the disc (ISO 9660, which every DVD-Video has next to UDF)"""
    f.seek(16 * SEC); d = f.read(SEC)
    if d[1:6] != b'CD001': raise ValueError('no ISO 9660 file system')
    out = []
    def walk(sec, size, path, depth):
        f.seek(sec * SEC); b = f.read(min(size, 4 << 20)); o = 0
        while o < len(b):
            n = b[o]
            if n < 34: o = (o // SEC + 1) * SEC; continue          # records never cross a sector
            s, z = int.from_bytes(b[o+2:o+6], 'little'), int.from_bytes(b[o+10:o+14], 'little'); name = b[o+33:o+33+b[o+32]]
            if name not in (b'\0', b'\1'):
                p = path + '/' + name.decode('latin1').split(';')[0]
                if b[o+25] & 2:
                    if depth < 4: walk(s, z, p, depth + 1)
                else: out.append({'path': p, 'sector': s, 'size': z})
            o += n
    r = d[156:190]; walk(int.from_bytes(r[2:6], 'little'), int.from_bytes(r[10:14], 'little'), '', 0)
    return out

def seconds(b):
    bcd = lambda x: (x >> 4) * 10 + (x & 15)
    return bcd(b[0]) * 3600 + bcd(b[1]) * 60 + bcd(b[2]) + bcd(b[3] & 63) / (25 if b[3] >> 6 == 1 else 29.97)

def titles_of(f, toc):
    """[{title, seconds, chapters, angles, ranges: [[first byte, end], ...]}] as the player's title menu numbers them; the first angle only"""
    v = {t['path'].upper(): t for t in toc if t['path'].upper().startswith('/VIDEO_TS/')}; v = {k.split('/')[-1]: t for k, t in v.items()}
    def read(n):
        if n not in v: raise ValueError('not a DVD-Video disc (no ' + n + ')')
        f.seek(v[n]['sector'] * SEC); return f.read(v[n]['size'])
    m = read('VIDEO_TS.IFO'); o = u32(m, 0xc4) * SEC; out = []; sets = {}
    if m[:12] != b'DVDVIDEO-VMG': raise ValueError('damaged VIDEO_TS.IFO')
    for k in range(u16(m, o)):
        e = m[o+8+12*k:o+20+12*k]; s, tt = e[6], e[7]; vob = v.get(f'VTS_{s:02d}_1.VOB')
        try:
            d = sets.get(s) or sets.setdefault(s, read(f'VTS_{s:02d}_0.IFO'))
            if d[:12] != b'DVDVIDEO-VTS' or not vob: continue
            p = u32(d, 0xc8) * SEC; a = p + u32(d, p + 8 + 4 * (tt - 1)); g = u32(d, 0xcc) * SEC; R = []; secs = 0
            chains = list(dict.fromkeys(u16(d, a + 4 * c) for c in range(u16(e, 2))))          # the program chains its chapters are in
            for c in chains:
                x = g + u32(d, g + 12 + 8 * (c - 1)); secs += seconds(d[x+4:x+8]); w = x + u16(d, x + 0xe8)
                for q in range(d[x+3] if w > x else 0):
                    y = w + 24 * q
                    if d[y] >> 4 & 3 == 1 and d[y] >> 6 in (2, 3): continue          # another angle
                    b, z = (vob['sector'] + u32(d, y + 8)) * SEC, (vob['sector'] + u32(d, y + 20) + 1) * SEC
                    if R and R[-1][1] == b: R[-1][1] = z
                    else: R.append([b, z])
            if R: out.append({'title': k + 1, 'seconds': round(secs, 1), 'chapters': u16(e, 2), 'angles': e[1], 'ranges': R})
        except (IndexError, ValueError, dvdfs.struct.error): continue
    return out

# ---------- what is on it ----------
def clean(s): return re.sub(r'\s+', ' ', re.sub(r'[\\/*?"<>|]', ' ', re.sub(r'\s*:\s+', ' - ', s).replace(':', '-'))).strip(' .')
def episodes(T, n):
    """the n titles that look like episodes, in disc order: no repeats, no 'play all', no short extras; None when it is not clear"""
    U = []
    for t in T:
        if t['seconds'] >= 240 and all(t['ranges'] != u['ranges'] for u in U): U.append(t)
    inside = lambda a, b: all(any(x <= r and e <= y for x, y in b['ranges']) for r, e in a['ranges'])
    U = [t for t in U if sum(inside(u, t) for u in U if u is not t and u['seconds'] < .8 * t['seconds']) < 2]
    if len(U) > n: m = statistics.median(sorted((t['seconds'] for t in U), reverse=True)[:n]); U = [t for t in U if .6 * m < t['seconds'] < 1.6 * m]
    return sorted(U, key=lambda t: t['ranges'][0]) if len(U) == n else None
def ep(s, e): return f'S{s:02d}E{e[0]:02d}' + (f'-E{e[-1]:02d}' if len(e) > 1 else '')
def numbers(x):
    a = [int(q) for q in re.findall(r'\d+', str(x))]
    if not a: raise ValueError(f'episode {x!r} in names.json')
    return list(range(a[0], a[-1] + 1))

def files_of(iso, T, names):
    """[(virtual path without extension, title)], or a text that says why there is nothing"""
    base = os.path.basename(iso)[:-4]; h = names.get(base + '.iso', names.get(base)); by = {t['title']: t for t in T}
    if h == 'skip': return 'skipped in names.json'
    if not T: return 'no titles'
    if h is None:
        m = re.fullmatch(r'(.+?)(?: -)? S(\d+) ?E(\d+)(?:-?E?(\d+))?(?: .*)?', base, re.I)
        if m:
            a, b = int(m[3]), int(m[4] or m[3]); E = episodes(T, b - a + 1)
            if not E: return f'cannot tell which titles are the {b - a + 1} episodes: list them in names.json'
            h = {'show': m[1], 'season': int(m[2]), 'episodes': {t['title']: a + k for k, t in enumerate(E)}}
        else: h = {'film': base}
    if 'show' in h:
        out = []; show = clean(h['show'])
        for t, x in h.get('episodes', {}).items():
            x = x if isinstance(x, dict) else {'episode': x}; s = int(x.get('season', h.get('season', 1))); e = numbers(x['episode'])
            if int(t) not in by: return f'title {t} is not on the disc'
            out.append((f'/TV/{show}/Season {s:02d}/{show} - {ep(s, e)}' + (' - ' + clean(x['name']) if x.get('name') else '') + ' [DVD]', by[int(t)]))
        return out or 'no episodes in names.json'
    n = clean(h.get('film', base)); t = by.get(int(h['title'])) if h.get('title') else max(T, key=lambda t: t['seconds'])
    if not t: return f"title {h['title']} is not on the disc"
    part = f" - disc{h['part']}" if h.get('part') else ''
    return [(f"/Movies/{n}/{n} - {clean(h.get('version', 'DVD'))}{part}" if not part else f'/Movies/{n}/{n}{part}', t)]

# ---------- library ----------
def isos(dirs):
    for d in dirs:
        if os.path.isfile(d): yield os.path.abspath(d); continue
        for r, _, F in sorted(os.walk(d, followlinks=True)):
            for f in sorted(F):
                if f.lower().endswith('.iso'): yield os.path.abspath(os.path.join(r, f))
def save(path, d):
    t = f'{path}.{os.getpid()}.tmp'
    with open(t, 'w') as g: json.dump(d, g, indent=0)
    os.replace(t, path)
def disc(iso):
    """(toc, titles), kept in cache/disc until the ISO changes"""
    s = os.stat(iso); c = f"{dvdfs.CACHE}/disc/{hashlib.md5(f'{iso} {s.st_size} {s.st_mtime_ns}'.encode()).hexdigest()}.json"
    try:
        with open(c) as g: return json.load(g)
    except (OSError, ValueError): pass
    with open(iso, 'rb') as f: toc = toc_of(f); T = titles_of(f, toc)
    toc = [t for t in toc if t['path'].upper().startswith('/VIDEO_TS/')]; save(c, [toc, T]); return toc, T
def entry(x):
    """(path, library entry or None, note)"""
    path, iso, t, toc = x; s = os.stat(iso); v = {'iso': iso, 'mtime': int(s.st_mtime)}
    v['key'] = hashlib.md5(json.dumps([s.st_size, v['mtime'], t['ranges']]).encode()).hexdigest(); f = f"{dvdfs.CACHE}/idx/{v['key']}.json"
    try:
        if t['ranges'][-1][1] > s.st_size: return path, None, 'the ISO is cut off'
        try:
            with open(f) as g: i = json.load(g)
        except (OSError, ValueError):
            i = dvdfs.quick_index(iso, t['ranges'], toc)
            if not i or abs(i['seconds'] - t['seconds'] * 1.001) > max(5, t['seconds'] * .01): i = dvdfs.build_index(iso, t['ranges'])
            save(f, i)
        if i['scrambled'] > max(2, i['looked'] * .05): return path, None, 'encrypted: dvdfs needs an ISO without copy protection'
        if i['size'] < SEC: return path, None, 'no video found'
        j = f"{dvdfs.CACHE}/mkv/{v['key']}.json"
        if not os.path.exists(j): mkvhead.make(v, toc)
        with open(j) as g: v.update(size=i['size'], seconds=i['seconds'], head=json.load(g)['head'])
        return path, v, f"{i['odd_sectors']} unreadable sectors" if i['odd_sectors'] else None
    except Exception as e: return path, None, f'{type(e).__name__}: {e}'
def plex():
    """asks Plex to look for new files (FUSE sends no change notices); needs PLEX_URL, PLEX_TOKEN and PLEX_LIBRARIES (section numbers)"""
    u, k = os.environ.get('PLEX_URL'), os.environ.get('PLEX_TOKEN')
    if not u or not k: return
    for s in re.findall(r'\d+', os.environ.get('PLEX_LIBRARIES', '')):
        try: urllib.request.urlopen(urllib.request.Request(f"{u.rstrip('/')}/library/sections/{s}/refresh", headers={'X-Plex-Token': k}), timeout=30).close(); print('Plex scans library', s)
        except OSError as e: print('Plex, library', s, 'failed:', e)

def main(a):
    opt = {x for x in a if x.startswith('--')}; a = [x for x in a if not x.startswith('--')]
    if not a or opt - {'--titles', '--plan', '--force'}: sys.exit(__doc__)
    for d in ('disc', 'idx', 'mkv'): os.makedirs(f'{dvdfs.CACHE}/{d}', exist_ok=True)
    if '--titles' in opt:
        for iso in isos(a):
            print(os.path.basename(iso))
            for t in disc(iso)[1]: print(f"  title {t['title']:2}  {int(t['seconds'] // 60):3}:{int(t['seconds'] % 60):02}  {t['chapters']:2} chapters" + (f"  {t['angles']} angles" if t['angles'] > 1 else ''))
        return
    lock = open(dvdfs.CACHE + '/scan.lock', 'w')
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: sys.exit('another scan is running')
    try:
        with open(dvdfs.DATA + '/names.json') as g: names = json.load(g)
    except FileNotFoundError: names = {}
    want, notes = {}, []
    for iso in isos(a):
        try: toc, T = disc(iso); F = files_of(iso, T, names)
        except Exception as e: F = str(e) or repr(e)
        if isinstance(F, str): notes.append((iso, F)); continue
        for p, t in F:
            if p in want: notes.append((iso, f'{p} is already on {os.path.basename(want[p][1])}')); continue
            want[p] = (p, iso, t, toc)
    if '--plan' in opt:
        for p, iso, t, _ in want.values(): print(f"{p}.mkv\n    <- {os.path.basename(iso)}, title {t['title']}, {t['seconds'] / 60:.0f} min")
    else:
        with ThreadPoolExecutor(int(os.environ.get('JOBS', 4))) as ex: R = list(ex.map(entry, want.values()))
        lib = {p + '.mkv': v for p, v, _ in sorted(R) if v}; notes += [(p, n) for p, _, n in R if n]
        try:
            with open(dvdfs.LIB) as g: old = json.load(g)
        except (OSError, ValueError): old = {}
        save(dvdfs.CACHE + '/notes.json', notes)
        if len(lib) < len(old) * .9 and '--force' not in opt: sys.exit(f'{len(old)} files now, only {len(lib)} after this scan (is a disk missing?). Nothing changed; use --force if that is right.')
        if lib != old: save(dvdfs.LIB, lib); print(time.strftime('%F %T'), f'{len(lib)} files, {len(set(lib) - set(old))} new, {len(set(old) - set(lib))} gone'); plex()
    for x, n in notes: print(f'  ! {os.path.basename(x)}: {n}')

if __name__ == '__main__': main(sys.argv[1:])
