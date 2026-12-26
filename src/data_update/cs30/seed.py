"""Import baseline data from current and legacy portable bundles."""

import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .engine import CODE, TITLE, dataset


def import_bundle(path, dest=None):
    dest = Path(dest) if dest else CODE / "baseline"
    if dest.exists():
        raise ValueError(f"Baseline directory already exists: {dest}")
    with ZipFile(path) as archive, TemporaryDirectory(prefix=".baseline-import-", dir=dest.parent) as tmp:
        stage = Path(tmp) / "seed"
        stage.mkdir()
        if "data_update/initial-audit.json.gz" in archive.namelist():
            audit = archive.read("data_update/initial-audit.json.gz")
            prefix = "baseline/"
        else:
            audit = archive.read("自动更新/初始核验.json.gz")
            prefix = "基线/"
        decisions = json.loads(gzip.decompress(audit))
        for info in archive.infolist():
            if not info.filename.startswith(prefix + TITLE + "/") or info.is_dir():
                continue
            relative = Path(info.filename[len(prefix):])
            if relative.is_absolute() or ".." in relative.parts or "\\" in info.filename:
                raise ValueError(f"Invalid baseline member {info.filename!r}")
            out = stage / relative
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(archive.read(info))
        manifest, people, _ = dataset(stage / TITLE)
        if set(people) != set(decisions) or any(
            {rid for rid, decision in decisions[key]["decisions"].items() if decision["result"] == "keep"} != set(records)
            for key, records in people.items()
        ):
            raise ValueError("The appointment audit does not match the bundled baseline")
        (stage / "核验状态.json.gz").write_bytes(audit)
        os.rename(stage, dest)
        return dict(baseline=str(dest / TITLE), schools=len(people), faculty=manifest["totals"]["personnel"])
