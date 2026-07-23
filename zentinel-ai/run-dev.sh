#!/bin/sh
# Run the Vite dev server under Node, never Bun.
#
# Bun's net.Socket shim has no destroySoon(). The dev proxy calls it, which crashes the
# whole process -- and the visible symptom is not a crash but the frontend quietly falling
# back to demo data, so it reads as a data bug rather than a dead server.
#
# `npm run dev` is fine and is what the README documents; this exists for anyone whose
# default runner is bun. It used to hardcode an absolute path into one developer's home
# directory, which meant it ran on exactly one machine.
cd "$(dirname "$0")" || exit 1

if ! command -v node >/dev/null 2>&1; then
  echo "run-dev.sh needs Node on PATH (bun crashes the dev proxy -- see the comment above)" >&2
  exit 1
fi

# The .js entry rather than .bin/vite: the bin shim is a shell script on Unix and a .cmd on
# Windows, and neither is something `node` can execute.
exec node node_modules/vite/bin/vite.js dev "$@"
