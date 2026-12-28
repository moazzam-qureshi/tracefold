#!/bin/sh
# Run from this checkout only. Never resolve a similarly named public package.
set -eu
cd "$(dirname "$0")"
if [ "${1:-}" = ci ]; then
  exec uv run --isolated --no-project --python 3.12 --with . --with 'mcp==1.30.0' \
  sh -c 'exec "$VIRTUAL_ENV/bin/python" -IB examples/relay/check.py "$VIRTUAL_ENV/bin/tracefold"'
fi
exec uv run --isolated --no-project --python 3.12 --with . --with 'mcp==1.30.0' \
  python -IB examples/decline/run.py "$@"
