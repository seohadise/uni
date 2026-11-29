#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
# npm ci replaces any stale OS-specific dependencies, including Windows bindings.
npm ci --include=optional
npm run build
