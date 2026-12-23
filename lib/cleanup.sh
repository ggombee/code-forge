#!/bin/bash
# Explicit root, default dry-run; deletion requires --apply.
set -uo pipefail
exec python3 -B "$(dirname "$0")/cleanup.py" "$@"
