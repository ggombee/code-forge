#!/bin/bash
# Manual/CI entry point: 0 pass, 1 failed check, 2 incomplete, 3 no applicable check.
set -uo pipefail
exec python3 -B "$(dirname "$0")/quality_gate.py" "$@"
