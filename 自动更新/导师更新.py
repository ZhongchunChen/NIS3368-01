#!/usr/bin/env python3
"""更新、验证或定时运行 30 校导师资料库。"""

import argparse
import json
import sys
from pathlib import Path

from cs30.compatibility import verify_reference
from cs30.engine import CODE
from cs30.runner import run, settings
from cs30.schedule import manage
from cs30.seed import import_bundle
from cs30.verify import verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CODE / "settings.json", help="配置 JSON 的路径")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="立即全面复查和打包")
    check = sub.add_parser("verify", help="逐项校验已发布的版本")
    check.add_argument("--version", type=Path, help="版本目录，默认取最新")
    check.add_argument("--baseline", type=Path, help="逐校与这个旧版解压目录比较文件名、结构与必需字段")
    init = sub.add_parser("init", help="从已有单文件脚本导入对比基线至源码目录")
    init.add_argument("--from-bundle", required=True, type=Path)
    timer = sub.add_parser("schedule", help="管理当前用户的 macOS 定时任务")
    timer.add_argument("action", choices=["preview", "install", "status", "remove"])
    timer.add_argument("--days", help="例如 daily、sat 或 tue,fri")
    timer.add_argument("--time", help="24 小时 HH:MM")
    args = parser.parse_args()
    config = args.config.expanduser().resolve()
    s = settings(config)
    if args.cmd == "run":
        result = run(s)
    elif args.cmd == "verify":
        version = args.version or s["history_dir"] / "最新"
        result = verify(version)
        if args.baseline:
            result["format_compatibility"] = verify_reference(version, args.baseline)
    elif args.cmd == "init":
        result = import_bundle(args.from_bundle)
    else:
        result = manage(args.action, s, config, args.days, args.time)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, RuntimeError, ValueError, KeyError) as err:
        sys.exit("更新工具：" + str(err))
