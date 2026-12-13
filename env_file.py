"""Load NAME=value settings from a .env file into the environment (no extra package needed).

Rules:
- Blank lines and lines starting with # are skipped; an optional leading "export " is allowed.
- Values may be wrapped in single or double quotes.
- Non-empty values in .env take priority over variables already set (for example in Windows).
- Empty values are skipped, so an empty ANTHROPIC_API_KEY= falls back to the Windows variable.
- Values are never printed or logged.
"""
import os
from pathlib import Path


def parse_env(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not name.replace("_", "").isalnum():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[name] = value
    return values


def load_env_file(path):
    """Apply the file's non-empty values to os.environ. Returns the names that were set."""
    path = Path(path)
    if not path.is_file():
        return []
    applied = []
    for name, value in parse_env(path.read_text(encoding="utf-8-sig")).items():
        if value:
            os.environ[name] = value
            applied.append(name)
    return applied
