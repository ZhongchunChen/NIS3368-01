"""Check the archived input before deployment and verify the gateway after activation."""
import argparse
import json
import os
import time

import requests

from data_update.update_database import CODE, checked_source, latest_release, read_state, settings


def check(preflight=False):
    history = settings(CODE / "settings.json")["history_dir"]
    release = latest_release(history)
    if not release or len(os.getenv("V2_PUBLISH_TOKEN", "")) < 32:
        raise SystemExit("未找到 history/latest 完整发布包或未配置发布密钥。")
    manifest = json.loads((checked_source(release) / "覆盖与来源.json").read_bytes())
    count = manifest["totals"]["personnel"]
    day = manifest["as_of"]
    print(f"归档 {release.name}，快照 {day}，导师 {count} 人")
    if preflight:
        return
    marker = [release.name, os.environ["EMBEDDING_MODEL"]]
    with requests.Session() as client:
        client.trust_env = False
        for _ in range(240):
            state = read_state(history / "database-update.json")
            if state.get("retry_marker") == marker:
                raise SystemExit("发布失败，查看 ai 和 data-update 日志。调度器将重试。")
            if state.get("published") == marker:
                response = client.get("http://nginx/api/v2/advisors?page_size=1",
                                      headers={"Host": "127.0.0.1:8080"}, timeout=30)
                response.raise_for_status()
                data = response.json()["data"]
                if (data["releaseId"] != state["release_id"] or data["total"] != count
                        or data["snapshotDate"] != day):
                    raise SystemExit("网关返回的版本、人数或日期与发布记录不符。")
                print("v2 已核验", data["releaseId"], day, count)
                return
            time.sleep(5)
    raise SystemExit("等待发布超过 20 分钟，后台任务可能仍在运行。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true")
    check(parser.parse_args().preflight)
