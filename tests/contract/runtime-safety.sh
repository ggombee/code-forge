#!/bin/bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
for script in "$ROOT/hooks/quality-gate.sh" "$ROOT/hooks/permission-guard.sh" "$ROOT/lib/quality-gate.sh" "$ROOT/lib/cleanup.sh" "$0"; do
  "$BASH" -n "$script"
done
PYTHONDONTWRITEBYTECODE=1 python3 "$ROOT/tests/contract/runtime_safety.py"
