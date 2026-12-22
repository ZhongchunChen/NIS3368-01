"""Offline comparison of anonymized rankings. No provider, database or network access."""
import argparse
import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def check(condition, error):
    if not condition:
        raise ValueError(error)


def tasks(source):
    """Pool the union of top tens. Score relevance separately from explanations."""
    check(source["releaseId"] and source["cases"], "missing release or cases")
    methods = set(source["cases"][0]["rankings"])
    check({"v1", "v2", "full"} <= methods, "missing comparison method")
    check(all(isinstance(m, str) and m.strip() for m in methods), "invalid method")
    seen = set()
    pool = {}
    for case in source["cases"]:
        key, group = case["id"], case["group"]
        check(isinstance(case["profile"], str) and case["profile"].strip(), "invalid profile")
        check(key and key not in seen and group, "missing group or duplicate case")
        seen.add(key)
        check(case["releaseId"] == source["releaseId"], "mixed releases")
        items, rankings = case["candidates"], case["rankings"]
        check(set(rankings) == methods, "inconsistent methods")
        check(set(case.get("reasons", {})) <= methods, "unknown method")
        eligible = set()
        for ident, item in items.items():
            check(item["discipline"] and type(item["eligible"]) is bool, "invalid candidate")
            check(isinstance(item["evidence"], list) and all(isinstance(s, str) and s.strip()
                  for s in item["evidence"]), "invalid evidence")
            if item["eligible"]:
                eligible.add(ident)
        check(set(rankings["full"]) == eligible, "full ranking must cover eligible candidates exactly")
        for method, ids in rankings.items():
            check(isinstance(ids, list) and len(set(ids)) == len(ids), "duplicate or invalid result")
            check(set(ids) <= eligible, "hard filter violation")
            for ident in ids[:10]:
                item = items[ident]
                pool[key, ident, ""] = dict(profile=case["profile"], evidence=item["evidence"])
            reasons = case.get("reasons", {}).get(method, {})
            check(set(reasons) <= set(ids[:5]), "explanation outside top five")
            for ident, reason in reasons.items():
                check(reason["quote"] in items[ident]["evidence"], "unattributed quote")
                check(reason["text"].strip(), "empty reason")
                pool[key, ident, method] = dict(profile=case["profile"], quote=reason["quote"],
                                                reason=reason["text"])
    return pool


def prepare(source, round_id):
    fingerprint = digest(source)
    result = []
    mapping = {}
    for key, data in sorted(tasks(source).items()):
        token = digest([fingerprint, round_id, key])[:24]
        mapping[token] = key
        result.append(dict(token=token, **data, grade=None))
    random.Random(digest([fingerprint, round_id])).shuffle(result)
    return dict(round=round_id, fingerprint=fingerprint, rows=result), mapping


def grades(source, labels):
    expected, mapping = prepare(source, labels["round"])
    check(labels["fingerprint"] == expected["fingerprint"], "wrong source")
    actual = {}
    for row in labels["rows"]:
        token, grade = row["token"], row["grade"]
        check(token in mapping and token not in actual, "duplicate or foreign token")
        maximum = 1 if mapping[token][2] else 3
        check(type(grade) is int and 0 <= grade <= maximum, "missing or invalid grade")
        actual[token] = dict(row, grade=None)
    check(actual == {row["token"]: row for row in expected["rows"]}, "incomplete or edited tasks")
    return {mapping[row["token"]]: row["grade"] for row in labels["rows"]}


def dcg(values):
    return sum((2 ** v - 1) / math.log2(i + 2) for i, v in enumerate(values[:10]))


def compare(source, labels, repeat=None):
    scored = grades(source, labels)
    groups = defaultdict(list)
    for case in source["cases"]:
        groups[case["group"]].append(case)
    report = {"releaseId": source["releaseId"], "fingerprint": digest(source), "groups": {}}
    if repeat is not None:
        check(labels["round"] != repeat["round"], "use a different repeat round")
        again = grades(source, repeat)
        report["repeat"] = {"labels": len(scored), "disagreements": sum(
            grade != again[key] for key, grade in scored.items())}
    for group, cases in groups.items():
        by_method = report["groups"][group] = {}
        for method in sorted(cases[0]["rankings"]):
            hits, ndcg, recall, supported = [], [], [], []
            shown, available = Counter(), Counter()
            for case in cases:
                key = case["id"]
                rows = case["rankings"][method][:10]
                full = case["rankings"]["full"][:10]
                values = [scored[key, ident, ""] for ident in rows]
                pool = set().union(*(ids[:10] for ids in case["rankings"].values()))
                ideal = dcg(sorted((scored[key, ident, ""] for ident in pool), reverse=True))
                if ideal:
                    ndcg.append(dcg(values) / ideal)
                if full:
                    recall.append(len(set(rows).intersection(full)) / len(full))
                hits.append(any(v >= 2 for v in values[:5]))
                supported.extend(scored[key, ident, method]
                                 for ident in case.get("reasons", {}).get(method, {}))
                items = case["candidates"]
                available.update({v["discipline"] for v in items.values() if v["eligible"]})
                shown.update({items[i]["discipline"] for i in rows})
            by_method[method] = {
                "cases": len(cases), "hit@5": mean(hits),
                "ndcg@10": mean(ndcg) if ndcg else None, "ndcgCases": len(ndcg),
                "recall@10": mean(recall) if recall else None, "recallCases": len(recall),
                "reasonAccuracy": mean(supported) if supported else None, "reasons": len(supported),
                "disciplineCoverage": {k: shown[k] / n for k, n in sorted(available.items())},
            }
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    command = parser.add_subparsers(dest="mode", required=True)
    prep = command.add_parser("prepare")
    prep.add_argument("output", type=Path)
    prep.add_argument("--round", type=int, default=1)
    report = command.add_parser("report")
    report.add_argument("labels", type=Path)
    report.add_argument("--repeat", type=Path)
    args = parser.parse_args()
    source = read(args.source)
    if args.mode == "prepare":
        bundle, _ = prepare(source, args.round)
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(bundle, handle, ensure_ascii=False, indent=2)
    else:
        result = compare(source, read(args.labels), read(args.repeat) if args.repeat else None)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
