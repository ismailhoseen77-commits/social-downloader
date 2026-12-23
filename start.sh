#!/bin/sh
# PO-token provider on localhost only (never exposed), then the app.
(cd /opt/bgutil/server/node_modules && \
  deno run --allow-env --allow-net --allow-ffi=. --allow-read=. ../src/main.ts \
  --host 127.0.0.1 --port 4416 >/tmp/bgutil.log 2>&1 &)
exec python app.py
