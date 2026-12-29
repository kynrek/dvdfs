"""Makes a small DVD from test pictures, scans it and checks what dvdfs would serve. Needs ffmpeg, dvdauthor and genisoimage."""
import json, os, subprocess, sys, tempfile
W = tempfile.mkdtemp(prefix='dvdfs-test-'); os.environ['DVDFS_DATA'] = W + '/data'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dvdfs, fast, scan, stamps
def run(*a, **k): return subprocess.run(a, check=True, capture_output=True, **k).stdout
def es(f, m, fmt): return run('ffmpeg', '-v', 'error', '-i', f, '-map', m, '-c', 'copy', '-f', fmt, '-')
def serve(v):
    i = json.load(open(f"{dvdfs.CACHE}/idx/{v['key']}.json")); i['starts'] = [x[0] for x in i['extents']]; tr = json.load(open(f"{dvdfs.CACHE}/mkv/{v['key']}.json"))['tracks']
    t = dvdfs.Title.open(v['iso'], v['key'], i, {x['id']: x['n'] for x in tr}); h = open(f"{dvdfs.CACHE}/mkv/{v['key']}.head", 'rb').read(); n = v['size'] // 2048 * stamps.OUT
    b = b''.join(t.read(min(131072, n - o), o, 0) for o in range(0, n, 131072)); assert t.read(5000, n // 2 + 7, 0) == b[n // 2 + 7:n // 2 + 5007]; t.close(); return h + b
# a disc with three episodes and a "play all" title
V = []
for k, s in enumerate((250, 260, 270)):
    V.append(f'{W}/{k}.mpg'); run('ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc2=s=720x480:r=30000/1001:d={s}', '-f', 'lavfi', '-i', f'sine={300 + 100 * k}:r=48000:d={s}', '-target', 'ntsc-dvd', '-b:v', '1500k', '-aspect', '4:3', V[-1])
pgc = lambda *f: '<pgc>' + ''.join(f'<vob file="{x}"/>' for x in f) + '</pgc>'
open(W + '/d.xml', 'w').write(f'<dvdauthor><vmgm/><titleset><titles><video format="ntsc"/>{pgc(V[0])}{pgc(V[1])}{pgc(V[2])}</titles></titleset></dvdauthor>')
run('dvdauthor', '-o', W + '/dvd', '-x', W + '/d.xml', env=os.environ | {'VIDEO_FORMAT': 'NTSC'}); os.makedirs(W + '/isos'); iso = W + '/isos/Test Show (2001) - S01E01-E03.iso'
run('genisoimage', '-quiet', '-dvd-video', '-V', 'TEST', '-o', iso, W + '/dvd'); os.link(iso, W + '/isos/Test Film (1999).iso')
scan.main([W + '/isos']); L = json.load(open(dvdfs.LIB)); print(*L, sep='\n')
assert [p for p in L if p.startswith('/TV')] == [f'/TV/Test Show (2001)/Season 01/Test Show (2001) - S01E0{k} [DVD].mkv' for k in (1, 2, 3)] and '/Movies/Test Film (1999)/Test Film (1999) - DVD.mkv' in L
toc, T = scan.disc(iso)
for k, (p, v) in enumerate(x for x in L.items() if x[0].startswith('/TV')):
    f = f'{W}/{k}.mkv'; b = serve(v); open(f, 'wb').write(b)
    with open(iso, 'rb') as g, open(f'{W}/{k}.vob', 'wb') as o:
        for x, y in T[k]['ranges']: g.seek(x); o.write(g.read(y - x))
    assert es(f, '0:v', 'mpeg2video') == es(f'{W}/{k}.vob', '0:v', 'mpeg2video'), p          # the disc's own picture ...
    x, y = es(f, '0:a', 'ac3'), es(f'{W}/{k}.vob', '0:a', 'ac3'); assert y.endswith(x) and len(y) - len(x) <= 1792, p          # ... and sound (a first frame that starts before the picture is left out)
    d = [float(x) for x in run('ffprobe', '-v', 'error', '-select_streams', 'v', '-show_entries', 'packet=pts_time', '-of', 'csv=p=0', f, text=True).replace(',', '').split()]; s = sorted(d)
    assert len(set(d)) == len(d) and max(b - a for a, b in zip(s, s[1:])) < .036, p          # every frame has its own time, evenly spaced
    q = run('ffprobe', '-v', 'error', '-read_intervals', '100%+#1', '-select_streams', 'v', '-show_entries', 'packet=pts_time,flags', '-of', 'csv=p=0', f, text=True); assert 'K' in q and 98 < float(q.split(',')[0]) <= 100.1, q          # jumps land on a key frame
if fast.C:
    raw = open(W + '/0.vob', 'rb').read(8 << 20); N = [q for q in range(0, len(raw), 2048) if stamps.nav(raw, q)]; assert all(fast.fill(raw[a:b]) == stamps.fill(raw[a:b]) for a, b in zip(N, N[1:])); print('C and Python agree on', len(N) - 1, 'pieces')
for i in range(3000): dvdfs.Title.open(iso, i, {'size': 20480}).close()
assert len(dvdfs.Title.all) <= dvdfs.SPARE + 1; print('all good'); subprocess.run(['rm', '-rf', W])
