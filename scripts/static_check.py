#!/usr/bin/env python3
"""Small stdlib-only static gate: syntax/import and forbidden boundary checks."""
import ast
from pathlib import Path
import sys

# Runtime must not import networking, subprocesses, models or project adapters.
forbidden = {'socket', 'ssl', 'http', 'urllib', 'ftplib', 'smtplib', 'subprocess',
             'requests', 'openai', 'github'}
for path in Path('src/passrail').glob('*.py'):
    tree = ast.parse(path.read_text(), filename=str(path))
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [name.name.split('.')[0] for name in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [(node.module or '').split('.')[0]]
        for name in names:
            if name in forbidden or (name not in sys.stdlib_module_names and name != 'passrail'):
                raise SystemExit(f'{path}:{node.lineno}: forbidden runtime import {name}')
print('Static runtime boundary checks passed')
