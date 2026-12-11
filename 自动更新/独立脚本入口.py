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
    source = parent / "自动更新"
    with ZipFile(bundle) as archive:
        build = archive.read("VERSION").decode().strip()
        with (parent / ".导师脚本安装锁").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            marker = source / "包版本.txt"
            if source.exists() and not (marker.is_file() and marker.read_text().strip() == build):
                source = parent / ("自动更新-" + build[:12])
            if not source.exists():
                with tempfile.TemporaryDirectory(prefix=".导师脚本准备-", dir=parent) as temp:
                    stage = Path(temp) / "自动更新"
                    for member in archive.infolist():
                        if member.filename.startswith("自动更新/"):
                            archive.extract(member, temp)
                    (stage / "更新导师").chmod(0o755)
                    (stage / "包版本.txt").write_text(build + "\n")
                    os.rename(stage, source)
            if (source / "包版本.txt").read_text().strip() != build:
                raise SystemExit("该脚本的安装目录与包版本不符。请将 .pyz 放到新建的文件夹运行。")
            # New copies use the embedded historical seed, so even the first comparison works offline.
            fallback = source / "基线"
            if (
                not (parent / TITLE / "覆盖与来源.json").is_file()
                and not (fallback / TITLE / "覆盖与来源.json").is_file()
            ):
                with tempfile.TemporaryDirectory(prefix=".基线准备-", dir=source) as temp:
                    for member in archive.infolist():
                        if member.filename.startswith("基线/"):
                            archive.extract(member, temp)
                    os.rename(Path(temp) / "基线", fallback)
    entry = source / "更新导师"
    args = sys.argv[1:] or ["--help"]
    preferred = parent / "自动更新" / "settings.json"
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
