#!/bin/sh
# Mounts dvdfs at $MOUNT; rescans the folders in $ISO_DIRS every $SCAN_MINUTES (leave ISO_DIRS empty when something else writes library.json)
umount -l "$MOUNT" 2>/dev/null          # left over from a crash
mkdir -p "$MOUNT" || exit 1
if [ -n "$ISO_DIRS" ]; then
    ( while :; do nice python3 /app/scan.py $ISO_DIRS; [ "${SCAN_MINUTES:-0}" -gt 0 ] || break; sleep $((SCAN_MINUTES * 60)); done ) &
fi
[ -n "$NICE" ] && renice -n "$NICE" -p $$ >/dev/null
exec python3 /app/dvdfs.py mount "$MOUNT"
