#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec "./Bàn làm việc.command" --work "${1:-work}"
