#!/bin/sh
cd "$(dirname "$0")"
if command -v python3 >/dev/null 2>&1; then exec python3 agent.py "$@"; fi
exec python agent.py "$@"
