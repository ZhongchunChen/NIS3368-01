"""Import only the baseline data from the user's portable bundle into a source checkout."""

import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .engine import CODE, TITLE, dataset


def import_bundle(path, dest=None):
    dest = Path(dest) if dest else CODE / "基线"
    if dest.exists():
        raise ValueError("基线目录已存在，导入仅适用于尚未初始化的源码目录。")
    with ZipFile(path) as z, TemporaryDirectory(prefix=".基线导入-", dir=dest.parent) as tmp:
        stage = Path(tmp) / "seed"
        stage.mkdir()
        audit = z.read("自动更新/初始核验.json.gz")
        decisions = json.loads(gzip.decompress(audit))
        prefix = "基线/" + TITLE + "/"
        for info in z.infolist():
            if not info.filename.startswith(prefix) or info.is_dir():
                continue
            relative = Path(info.filename[len("基线/") :])
            if relative.is_absolute() or ".." in relative.parts or "\\" in info.filename:
                raise ValueError("基线路径无效")
            out = stage / relative
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(info))
        reg, pp, _ = dataset(stage / TITLE)
        if set(pp) != set(decisions) or any(
            {rid for rid, d in decisions[k]["decisions"].items() if d["result"] == "keep"} != set(records)
            for k, records in pp.items()
        ):
            raise ValueError("旧版任职核验与基线记录不一致")
        (stage / "核验状态.json.gz").write_bytes(audit)
        os.rename(stage, dest)
        return dict(baseline=str(dest / TITLE), schools=len(pp), faculty=reg["totals"]["personnel"])
