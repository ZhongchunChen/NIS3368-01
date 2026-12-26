"""Build a source deployment bundle from HEAD without reading the working tree."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tempfile

from scripts.check_repo_hygiene import ALLOWED_EXAMPLES, ROOT, forbidden

REQUIRED = ALLOWED_EXAMPLES | {
    "compose.yaml", "compose.app.yaml", "compose.dev.yaml", "compose.mail.yaml",
    "compose.admin.yaml", "compose.admin.local.yaml",
    "deploy/app.yaml", "deploy/admin.yaml", "deploy/https.conf",
    "nginx/nginx.conf", "nginx/admin.conf", "admin/public/index.html", "frontend/public/index.html",
    "frontend/public/assets/logo.svg",
    "backend/Dockerfile", "backend/.dockerignore", "backend/go.mod", "backend/go.sum",
    "backend/internal/subjects/subjects.json", "backend/cmd/server/main.go",
    "backend/cmd/admin/main.go", "backend/cmd/mail-worker/main.go",
    "ai/.dockerignore", "ai/Dockerfile", "ai/requirements.lock", "ai/requirements.txt",
    "data_update/Dockerfile", "data_update/Dockerfile.dockerignore", "data_update/refresh-faculty",
    "data_update/requirements.lock", "data_update/requirements.txt", "data_update/settings.json",
    "data_update/update_database.py",
    "nginx/Dockerfile", "nginx/Dockerfile.dockerignore", "database/schema.sql", "database/roles.sql",
    "database/governance.sql", "database/governance_roles.sql",
    "scripts/doctor.py", "scripts/check_compose.py", "scripts/check_admin_db.py",
}


def runtime_file(path: str) -> bool:
    p = PurePosixPath(path)
    if (not path or p.is_absolute() or ".." in p.parts or str(p) != path or "\\" in path
            or not path.isprintable() or forbidden(path) or "tests" in p.parts or "mock" in p.parts
            or p.name.startswith("test_") or p.name.endswith("_test.go")):
        return False
    if path in REQUIRED:
        return True
    if path.startswith(("frontend/public/", "admin/public/")):
        return p.suffix in {".css", ".html", ".js", ".svg", ".png"}
    if path.startswith(("backend/cmd/", "backend/pkg/", "backend/internal/")):
        return p.suffix == ".go"
    if path.startswith(("ai/app/", "ai/worker/", "backend/evaluation/")):
        return p.suffix == ".py"
    if path.startswith("database/"):
        return p.suffix in {".sql", ".py"}
    return path.startswith("data_update/") and p.suffix in {".html", ".json", ".py"}


def bundle(output: Path) -> Path:
    def git(*args):
        return subprocess.check_output(["git", "--literal-pathspecs", "-c", "tar.umask=0022", *args], cwd=ROOT)

    commit = git("rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    names = git("ls-tree", "-r", "-z", "--name-only", commit).decode().split("\0")
    # Retain the flat deployment layout for both old and new commits.
    nested = "src/compose.yaml" in names
    selected = {path: path.removeprefix("src/") for path in names
                if not nested or path.startswith(("src/", "scripts/"))}
    files = sorted(path for path, name in selected.items() if runtime_file(name))
    missing = REQUIRED.difference(selected[path] for path in files)
    if missing:
        raise ValueError(f"Missing runtime files: {sorted(missing)}")
    prefix = f"jiaoliu-{commit}/"
    raw = git("archive", "--format=tar", commit, "--", *files)
    packed = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar, tarfile.open(fileobj=packed, mode="w") as out:
        actual = set()
        for member in tar:
            if member.isdir():
                continue
            if not member.isfile() or member.name not in files:
                raise ValueError("Only selected regular files are permitted in a release")
            name = selected[member.name]
            if name in actual:
                raise ValueError(f"Duplicate release path: {name}")
            actual.add(name)
            member.name = prefix + name
            out.addfile(member, tar.extractfile(member))
        if actual != {selected[path] for path in files}:
            raise ValueError("Git archive does not match the selected files")
    raw = packed.getvalue()
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / f"jiaoliu-{commit}.tar.gz"
    checksum = artifact.name + ".sha256"
    with tempfile.TemporaryDirectory(dir=output) as stage:
        tmp = Path(stage) / artifact.name
        with tmp.open("wb") as stream, gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as archive:
            archive.write(raw)
        digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
        (Path(stage) / checksum).write_text(f"{digest}  {artifact.name}\n", encoding="ascii")
        os.replace(tmp, artifact)
        os.replace(Path(stage) / checksum, output / checksum)
    return artifact


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    print(bundle(parser.parse_args().output))
