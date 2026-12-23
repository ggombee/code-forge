#!/bin/bash
# Claude Stop adapter remains non-blocking. Manual/CI: lib/quality-gate.sh.
set -uo pipefail
python3 "$(dirname "$0")/quality-gate.py" "$@"
exit 0
