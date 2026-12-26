"""Bootstrap the portable zipapp, using Python's standard library on macOS."""

import fcntl
import os
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

TITLE = "美国CS研究生Top30"


def main():
    bundle = Path(sys.argv[0]).resolve()
    parent = bundle.parent
    source = parent / "data_update"
    with ZipFile(bundle) as archive:
        build = archive.read("VERSION").decode().strip()
        with (parent / ".bundle-install.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            marker = source / "bundle-version.txt"
            if source.exists() and not (marker.is_file() and marker.read_text().strip() == build):
                source = parent / ("data_update-" + build[:12])
            if not source.exists():
                with tempfile.TemporaryDirectory(prefix=".bundle-stage-", dir=parent) as temp:
                    stage = Path(temp) / "data_update"
                    for member in archive.infolist():
                        if member.filename.startswith("data_update/"):
                            archive.extract(member, temp)
                    (stage / "refresh-faculty").chmod(0o755)
                    (stage / "bundle-version.txt").write_text(build + "\n")
                    os.rename(stage, source)
            if (source / "bundle-version.txt").read_text().strip() != build:
                raise SystemExit("The bundle version does not match the installed crawler. Move the .pyz into a new folder.")
            # New copies use the embedded historical seed, so even the first comparison works offline.
            fallback = source / "baseline"
            if (
                "data_update/initial-audit.json.gz" in archive.namelist()
                and not (parent / TITLE / "覆盖与来源.json").is_file()
                and not (fallback / TITLE / "覆盖与来源.json").is_file()
            ):
                with tempfile.TemporaryDirectory(prefix=".baseline-stage-", dir=source) as temp:
                    for member in archive.infolist():
                        if member.filename.startswith("baseline/"):
                            archive.extract(member, temp)
                    os.rename(Path(temp) / "baseline", fallback)
    entry = source / "refresh-faculty"
    args = sys.argv[1:] or ["--help"]
    preferred = parent / "data_update" / "settings.json"
    if (
        source != preferred.parent
        and preferred.is_file()
        and not any(a == "--config" or a.startswith("--config=") for a in args)
    ):
        args = ["--config", str(preferred), *args]
    if sys.version_info >= (3, 10):
        os.environ.setdefault("CS30_PYTHON", sys.executable)
    os.execv("/bin/sh", ["sh", str(entry), *args])


if __name__ == "__main__":
    main()
