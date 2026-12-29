# dvdfs

Play the films and episodes inside your DVD ISOs in Plex (or anything else that reads files) **without ripping them to separate files**.

dvdfs is a small read-only FUSE file system. Point it at a folder of DVD ISOs and it shows ordinary `.mkv` files:

```
/mnt/dvdfs/mount/Movies/Some Film (1999)/Some Film (1999) - DVD.mkv
/mnt/dvdfs/mount/TV/Some Show (1990)/Season 01/Some Show (1990) - S01E01 [DVD].mkv
```

- **No second copy.** The files are virtual. They're put together in memory while they are read; only a small index is stored (about 0.1 MB per title).
- **Nothing is re-encoded.** You get the disc's own MPEG-2 picture and its AC3, DTS or MP2 sound (PCM is only rearranged), with subtitles and language names. The one thing left out is a sound frame that starts before the first picture.
- **Clean skipping.** DVDs only time-stamp some frames, and their clocks restart in the middle of a title. dvdfs gives every frame its own time and adds an index of key frames, so players land on a clean picture.
- **Fast.** The hot parts are in C (with a Python fallback), and it reads about 4 minutes ahead of a player.

## What you need

- Linux with FUSE. Docker is the easiest way to run it.
- DVD ISOs **without copy protection**. dvdfs doesn't decrypt anything: encrypted discs are detected and left out. Use it with discs you own, and follow the law where you live.
- A player that can handle MPEG-2 video. If yours can't, Plex transcodes as usual.

## Run it with Docker or Portainer

1. Take [`docker-compose.yml`](docker-compose.yml) and change `/path/to/your/isos`, and `./data` to where the index should live. In Portainer: *Stacks → Add stack → Web editor*, and use full paths.
2. Start it: `docker compose up -d --build`
3. Look at `/mnt/dvdfs/mount` on the host. The first scan reads a little of every disc, so files appear when it's done. `docker logs dvdfs` lists what was left out and why.

The container needs `/dev/fuse`, `SYS_ADMIN` and `apparmor:unconfined` to mount a file system. The `rshared` on the volume is what makes the files visible outside the container. It needs the host folder to be on a shared mount, which is the default with systemd.

| Setting | Meaning |
|---|---|
| `ISO_DIRS` | folders to scan, inside the container, separated by spaces (no spaces in the paths). Empty: don't scan |
| `SCAN_MINUTES` | time between scans (15). `0`: only at start |
| `PLEX_URL`, `PLEX_TOKEN`, `PLEX_LIBRARIES` | optional: ask Plex to scan these library numbers when files change |
| `NICE` | optional priority such as `-5` (add `SYS_NICE` to `cap_add`) |

### Give it to Plex

If Plex runs in Docker, add this volume to it, then add the two folders to your libraries:

```yaml
      - /mnt/dvdfs:/dvd:ro,rslave        # libraries: /dvd/mount/Movies and /dvd/mount/TV
```

Mount the parent folder (`/mnt/dvdfs`, not `/mnt/dvdfs/mount`) with `rslave`. Plex then sees the files again after dvdfs restarts, and while dvdfs is down the folder is missing instead of empty.

## Without Docker

```sh
sudo apt install python3-fusepy fuse3 gcc make        # elsewhere: pip install fusepy
make                                                  # builds the C part
export DVDFS_DATA=/var/lib/dvdfs
./scan.py /path/to/your/isos                          # run again, e.g. from cron, after adding discs
./dvdfs.py mount /mnt/dvdfs/mount
```

`user_allow_other` must be on in `/etc/fuse.conf` when you don't run it as root. [`examples/dvdfs.service`](examples/dvdfs.service) is a systemd unit.

## Telling it what is on a disc

The file name is enough for most discs:

| ISO name | Shown as |
|---|---|
| `Some Film (1999).iso` | the longest title, as a film |
| `Some Show (1990) - S01E01-E04.iso` | the four episode-length titles, in disc order |

If the number of episode-length titles doesn't match the name, the disc is left out instead of guessed at. **Discs don't always store episodes in broadcast order**, so check the first few.

For everything else, list the disc's titles and write `names.json` in the data folder:

```sh
docker exec dvdfs python3 scan.py --titles /isos/SHOW_S1_D1.iso
```

```json
{
  "SHOW_S1_D1.iso": {"show": "Some Show (1990)", "season": 1, "episodes": {"2": 1, "3": 2, "4": "3-4"}},
  "FILM_WS.iso": {"film": "Some Film (1999)", "title": 3, "version": "DVD widescreen"},
  "BONUS_DISC.iso": "skip"
}
```

Under `episodes`, the left side is the title number on the disc and the right side the episode number. [More examples](examples/names.json): specials, episode names, films on two discs. `scan.py --plan /isos` shows the result without changing anything.

As a safeguard, a scan that would remove more than a tenth of the files (a disk that isn't mounted, say) changes nothing unless you add `--force`.

## If skipping stutters in Plex on Android TV

On an NVIDIA SHIELD, Plex's newer player often showed only half the frames for 2–5 seconds after a skip in the DVD video tested. Its older player didn't: in Plex on the TV, *Settings → Player Experience → Next Player → Off*. On the same clip that went from 5 stutters in 10 skips to none. Plex may have fixed this since (tested December 2026).

## How it works

| File | |
|---|---|
| `scan.py` | reads each disc's title list (ISO 9660 and IFO files), decides what to show, writes `library.json` |
| `dvdfs.py` | the file system, the maps from file position to ISO position, read-ahead |
| `stamps.py`, `fast.c` | a time stamp for every frame |
| `mkv.py`, `mkvhead.py` | the Matroska container: tracks, languages, subtitle colours, key-frame index |

A DVD title is a chain of VOBUs, pieces of about half a second that start with a navigation pack and normally a key frame. Each one becomes a Matroska cluster of exactly *sectors × 2176* bytes, filled up with padding. So any position in the file can be worked out without reading what comes before it, and the file size is known up front. The files are about 6% larger than the video on the disc because of that padding.

Known limits: only the first camera angle is shown; there are no menus or chapters; 3,600 titles from about 880 discs work here, but odd discs exist. Please open an issue with the output of `scan.py --titles`.

`make test` builds a small DVD from test pictures and checks the result (needs `ffmpeg`, `dvdauthor` and `genisoimage`).

Reading how [VLC](https://www.videolan.org/vlc/) handles DVDs helped in choosing this approach; no VLC code is used.

## License

[MIT](LICENSE)
