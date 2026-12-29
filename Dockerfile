FROM debian:bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev
COPY fast.c /
RUN gcc -O2 -shared -fPIC -o /libdvdfast.so /fast.c -lm

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-fusepy fuse tini && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /libdvdfast.so .
COPY *.py entrypoint.sh ./
ENV DVDFS_DATA=/data MOUNT=/mnt/dvdfs/mount SCAN_MINUTES=15 PYTHONUNBUFFERED=1
VOLUME /data
HEALTHCHECK --interval=60s --timeout=20s --start-period=30s CMD mountpoint -q "$MOUNT" && ls "$MOUNT/TV" >/dev/null
ENTRYPOINT ["tini", "--", "/app/entrypoint.sh"]
