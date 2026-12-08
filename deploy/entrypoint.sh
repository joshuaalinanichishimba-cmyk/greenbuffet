#!/bin/sh
# Starts as root only to make the uploads folder on Render's disk writable,
# then runs everything else (migrations, the server) as the greenbuffet user.
set -e
if [ "$(id -u)" = "0" ]; then
    if [ -n "$UPLOADS_DIR" ]; then
        mkdir -p "$UPLOADS_DIR"
        chown -R greenbuffet:greenbuffet "$UPLOADS_DIR"
    fi
    exec setpriv --reuid=greenbuffet --regid=greenbuffet --init-groups "$@"
fi
exec "$@"
