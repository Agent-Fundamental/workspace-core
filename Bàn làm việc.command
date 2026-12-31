#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
python="$PWD/.venv/bin/python3"
if [ ! -x "$python" ]; then python="$HOME/.local/share/doer-python/bin/python3"; fi
if [ ! -x "$python" ]; then
  exec python3 -IB -c 'import runpy, site, sys; sys.path.append(site.getusersitepackages()); runpy.run_path("desk.py", run_name="__main__")' "$@"
fi
exec "$python" -IB desk.py "$@"
