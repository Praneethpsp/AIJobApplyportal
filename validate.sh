#!/usr/bin/env bash
set -euo pipefail

PYTHON=".venv/bin/python"
if [ ! -f "$PYTHON" ]; then
    PYTHON="python"
fi

PYTEST=".venv/bin/pytest"
if [ ! -f "$PYTEST" ]; then
    PYTEST="pytest"
fi

$PYTHON -m compileall -q app tests
$PYTEST -q
$PYTHON - <<'PY'
import ast
from pathlib import Path
for path in Path('app').rglob('*.py'):
    ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
for path in Path('tests').rglob('*.py'):
    ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
print('AST CHECK PASSED')
PY
