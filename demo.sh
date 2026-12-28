#!/bin/sh
# Run from this checkout only. Never resolve a similarly named public package.
set -eu
cd "$(dirname "$0")"
case "${1:-}" in
  ci)
    exec uv run --isolated --no-project --python 3.12 --with . --with 'mcp==1.30.0' \
      sh -c 'exec "$VIRTUAL_ENV/bin/python" -IB examples/relay/check.py "$VIRTUAL_ENV/bin/tracefold"' ;;
  '') demo=shipped ;;
  shipped|decline) demo=$1; shift ;;
  *) demo=decline ;;  # Preserve the original --json and --live flags.
esac
exec uv run --isolated --no-project --python 3.12 --with . --with 'mcp==1.30.0' \
  python -IB "examples/$demo/run.py" "$@"
