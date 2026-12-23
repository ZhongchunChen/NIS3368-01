"""Package the crawler, configuration and verified baseline into a portable zipapp."""

import argparse
import os
import tempfile
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parent
TITLE = "美国CS研究生Top30"


def build(*, code_only=False):
    paths = [
        ROOT / n
        for n in (
            "refresh_faculty.py",
            "refresh-faculty",
            "README.md",
            "settings.json",
            "requirements.txt",
            "initial-audit.json.gz",
            "school_sources.json",
            "microelectronics_sources.json",
            "microelectronics.html",
            "search_template.html",
            "bundle_entrypoint.py",
            "build_bundle.py",
        )
    ]
    paths.extend(sorted((ROOT / "cs30").glob("*.py")))
    paths.extend(p for p in sorted((ROOT / "tests").glob("test_*.py")) if p.name != "test_update_database.py")
    seed = ROOT.parent / TITLE
    if not seed.is_dir():
        seed = ROOT / "baseline" / TITLE
    if not code_only and len(list((seed / "分校压缩包").glob("*.zip"))) != 30:
        raise ValueError("A verified 30-school baseline is required to build the bundle")
    stamp = sha256()
    sources = {p.relative_to(ROOT).as_posix(): p for p in paths}
    if code_only:
        del sources["initial-audit.json.gz"]
    elif not sources["initial-audit.json.gz"].is_file():
        sources["initial-audit.json.gz"] = seed.parent / "核验状态.json.gz"
    for name, p in sorted(sources.items()):
        stamp.update(name.encode() + b"\0" + sha256(p.read_bytes()).digest())
    seed_files = (
        []
        if code_only
        else [
            p
            for p in sorted(seed.rglob("*"))
            if p.is_file() and not any(s.startswith(".") for s in p.relative_to(seed).parts)
        ]
    )
    for p in seed_files:
        stamp.update(p.relative_to(seed).as_posix().encode() + b"\0" + sha256(p.read_bytes()).digest())
    version = stamp.hexdigest()
    target = ROOT.parent / "faculty-refresh.pyz"
    with tempfile.TemporaryDirectory(dir=target.parent) as d:
        temp = Path(d) / "watch.pyz"
        temp.write_bytes(b"#!/usr/bin/env python3\n")
        with ZipFile(temp, "a", ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("VERSION", version + "\n")
            archive.write(ROOT / "bundle_entrypoint.py", "__main__.py")
            for name, p in sources.items():
                archive.write(p, "data_update/" + name)
            for p in seed_files:
                archive.write(
                    p,
                    "baseline/" + TITLE + "/" + p.relative_to(seed).as_posix(),
                    compress_type=ZIP_STORED if p.suffix == ".zip" else ZIP_DEFLATED,
                )
        with ZipFile(temp) as archive:
            if archive.testzip():
                raise OSError("The zipapp failed its integrity check")
        temp.chmod(0o755)
        os.replace(temp, target)
    (ROOT / "bundle-version.txt").write_text(version + "\n")
    print(str(target), target.stat().st_size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--code-only", action="store_true", help="Ship the crawler without any faculty data or cache"
    )
    build(code_only=parser.parse_args().code_only)
