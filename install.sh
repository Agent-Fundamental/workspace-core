#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
python=${PYTHON:-python3}
"$python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Use Python 3.11 or newer")'
case "${1:-}" in
  local)
    "$python" -m venv .venv
    .venv/bin/python3 -m pip install -r requirements.txt
    chmod +x "Bàn làm việc.command" "Công việc.command" ticket.py
    echo 'Ready. Open Bàn làm việc.command for personal use or Công việc.command for a company profile.'
    ;;
  keys) "$python" setup_keys.py generate ;;
  pc|hub|hub-api)
    file="$HOME/.config/workspace-worker/$1.json"
    if [ ! -f "$file" ]; then "$python" setup_keys.py "$1"; fi
    exec "$python" worker.py "$1" --once
    ;;
  *) echo 'Usage: sh install.sh local | keys | pc | hub | hub-api' >&2; exit 2 ;;
esac
