"""Repository hygiene and syntax preflight for CI/CD.

Fails if prohibited local/draft/secret files are tracked in Git or if Python modules
contain syntax errors. Never prints environment variables or secret file contents.
"""
from __future__ import annotations

import pathlib
import py_compile
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

FORBIDDEN_EXACT = {
    "docs/README.md",
    ".env",
    ".env.admin",
    ".env.mail",
    "compose.override.yaml",
    "compose.admin.override.yaml",
}

FORBIDDEN_PATTERNS = (
    re.compile(r"(^|/)\.env(\.[^.]+)?$"),
    re.compile(r"\.tex$", re.I),
    re.compile(r"\.(?:pem|key|p12|pfx)$", re.I),
    re.compile(r"^certs/"),
    re.compile(r"^faculty-catalog.*\.local\.json$"),
)

ALLOWED_EXAMPLES = {
    ".env.example",
    ".env.admin.example",
    ".env.mail.example",
    "deploy/app.env.example",
    "deploy/admin.env.example",
}

PYTHON_DIRS = ("ai", "backend/evaluation", "database", "data_update", "scripts")


def check_tracked_files() -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True)
    errors: list[str] = []
    for raw in out.splitlines():
        path = raw.strip()
        if not path or path in ALLOWED_EXAMPLES:
            continue
        if path in FORBIDDEN_EXACT or any(p.search(path) for p in FORBIDDEN_PATTERNS):
            errors.append(f"Forbidden file tracked in Git: {path}")
    return errors


def check_python_syntax() -> list[str]:
    errors: list[str] = []
    for rel in PYTHON_DIRS:
        base = ROOT / rel
        if not base.is_dir():
            continue
        for py_file in sorted(base.rglob("*.py")):
            if "__pycache__" in py_file.parts or ".venv" in py_file.parts:
                continue
            try:
                py_compile.compile(str(py_file), doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append(f"Python syntax error in {py_file.relative_to(ROOT)}: {exc.msg}")
    return errors


def main() -> int:
    errors = check_tracked_files() + check_python_syntax()
    if errors:
        for line in errors:
            print(f"[FAIL] {line}", file=sys.stderr)
        return 1
    print("[OK] Repository hygiene and Python syntax checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
