"""将可读源码、配置和首次运行基线打包为可直接执行的 Python zipapp。"""

import os
import tempfile
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parent
TITLE = "美国CS研究生Top30"


def build():
    paths = [
        ROOT / n
        for n in (
            "导师更新.py",
            "更新导师",
            "README.md",
            "settings.json",
            "requirements.txt",
            "初始核验.json.gz",
            "学校来源.json",
            "检索页模板.html",
            "独立脚本入口.py",
            "构建单文件.py",
        )
    ]
    paths.extend(sorted((ROOT / "cs30").glob("*.py")))
    paths.extend(sorted((ROOT / "tests").glob("test_*.py")))
    seed = ROOT.parent / TITLE
    if not seed.is_dir():
        seed = ROOT / "基线" / TITLE
    if len(list((seed / "分校压缩包").glob("*.zip"))) != 30:
        raise ValueError("打包需要可验证的 30 校旧版基线")
    stamp = sha256()
    sources = {p.relative_to(ROOT).as_posix(): p for p in paths}
    if not sources["初始核验.json.gz"].is_file():
        sources["初始核验.json.gz"] = ROOT / "基线" / "核验状态.json.gz"
    for name, p in sorted(sources.items()):
        stamp.update(name.encode() + b"\0" + sha256(p.read_bytes()).digest())
    seed_files = [
        p
        for p in sorted(seed.rglob("*"))
        if p.is_file() and not any(s.startswith(".") for s in p.relative_to(seed).parts)
    ]
    for p in seed_files:
        stamp.update(p.relative_to(seed).as_posix().encode() + b"\0" + sha256(p.read_bytes()).digest())
    version = stamp.hexdigest()
    target = ROOT.parent / "导师自动更新.pyz"
    with tempfile.TemporaryDirectory(dir=target.parent) as d:
        temp = Path(d) / "watch.pyz"
        temp.write_bytes(b"#!/usr/bin/env python3\n")
        with ZipFile(temp, "a", ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("VERSION", version + "\n")
            archive.write(ROOT / "独立脚本入口.py", "__main__.py")
            for name, p in sources.items():
                archive.write(p, "自动更新/" + name)
            for p in seed_files:
                archive.write(
                    p,
                    "基线/" + TITLE + "/" + p.relative_to(seed).as_posix(),
                    compress_type=ZIP_STORED if p.suffix == ".zip" else ZIP_DEFLATED,
                )
        with ZipFile(temp) as archive:
            if archive.testzip():
                raise OSError("生成的 zipapp 校验失败")
        temp.chmod(0o755)
        os.replace(temp, target)
    (ROOT / "包版本.txt").write_text(version + "\n")
    print(str(target), target.stat().st_size)


if __name__ == "__main__":
    build()
