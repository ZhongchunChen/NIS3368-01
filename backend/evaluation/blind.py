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
        check(isinstance(key, str) and key.strip() == key and key and key not in seen
              and isinstance(group, str) and group.strip(), "missing group or duplicate case")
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


def dcg(values, limit=10):
    return sum((2 ** v - 1) / math.log2(i + 2) for i, v in enumerate(values[:limit]))


def reciprocal_rank(values, threshold=2):
    for idx, val in enumerate(values[:10]):
        if val >= threshold:
            return 1.0 / (idx + 1)
    return 0.0


def expected_reciprocal_rank(values, max_grade=3):
    """Cascade graded relevance metric ERR@10 where R(g) = (2^g - 1) / 2^max_grade."""
    denom = float(2 ** max_grade)
    p_stop = 1.0
    total = 0.0
    for idx, val in enumerate(values[:10]):
        rel = (2 ** val - 1) / denom
        total += p_stop * rel / (idx + 1)
        p_stop *= 1.0 - rel
    return total


def cohen_kappa(pairs, categories, quadratic=False):
    """Compute unweighted or quadratic-weighted Cohen's kappa over paired integer ratings."""
    if not pairs:
        return None
    n = len(pairs)
    k = len(categories)
    if k <= 1:
        return 1.0
    index = {cat: i for i, cat in enumerate(categories)}
    matrix = [[0] * k for _ in range(k)]
    row_totals = [0] * k
    col_totals = [0] * k
    for a, b in pairs:
        ia, ib = index[a], index[b]
        matrix[ia][ib] += 1
        row_totals[ia] += 1
        col_totals[ib] += 1

    span = float((k - 1) ** 2) if quadratic else 1.0
    obs_disagree = 0.0
    exp_disagree = 0.0
    for i in range(k):
        for j in range(k):
            if i == j:
                continue
            weight = ((i - j) ** 2) / span if quadratic else 1.0
            obs_disagree += weight * (matrix[i][j] / n)
            exp_disagree += weight * (row_totals[i] * col_totals[j]) / (n * n)
    if exp_disagree == 0.0:
        return None  # No variation in the labels, chance-corrected agreement is undefined.
    return round(1.0 - obs_disagree / exp_disagree, 6)


def exact_sign_test_pvalue(wins: int, losses: int) -> float:
    """Two-sided exact binomial sign-test p-value without external dependencies."""
    trials = wins + losses
    if trials == 0:
        return 1.0
    tail = min(wins, losses)
    prob = sum(math.comb(trials, k) for k in range(tail + 1)) / (2 ** trials)
    return round(min(1.0, 2.0 * prob), 6)


def paired_bootstrap(deltas: list[float], seed: str, resamples: int = 1000) -> dict:
    if not deltas:
        return {
            "pairs": 0, "meanDelta": None, "ci95": [None, None],
            "pValue": None, "wins": 0, "losses": 0, "ties": 0,
        }
    wins = sum(1 for d in deltas if d > 1e-12)
    losses = sum(1 for d in deltas if d < -1e-12)
    ties = len(deltas) - wins - losses
    rng = random.Random(seed)
    n = len(deltas)
    means = sorted(
        sum(deltas[rng.randrange(n)] for _ in range(n)) / n
        for _ in range(resamples)
    )
    low = means[max(0, int(0.025 * resamples))]
    high = means[min(resamples - 1, int(0.975 * resamples))]
    return {
        "pairs": n,
        "meanDelta": round(mean(deltas), 6),
        "ci95": [round(low, 6), round(high, 6)],
        "pValue": exact_sign_test_pvalue(wins, losses),
        "wins": wins,
        "losses": losses,
        "ties": ties,
    }


def _summarize_cases(cases, method, scored):
    hits, ndcg10, ndcg5, mrr10, err10, prec5, recall, supported = [], [], [], [], [], [], [], []
    per_case_ndcg10 = {}
    per_case_hit5 = {}
    shown, available = Counter(), Counter()
    for case in cases:
        key = case["id"]
        rows = case["rankings"][method][:10]
        full = case["rankings"]["full"][:10]
        values = [scored[key, ident, ""] for ident in rows]
        pool = set().union(*(ids[:10] for ids in case["rankings"].values()))
        pooled_sorted = sorted((scored[key, ident, ""] for ident in pool), reverse=True)
        ideal10 = dcg(pooled_sorted, 10)
        ideal5 = dcg(pooled_sorted, 5)
        if ideal10:
            val10 = dcg(values, 10) / ideal10
            ndcg10.append(val10)
            per_case_ndcg10[key] = val10
        if ideal5:
            ndcg5.append(dcg(values, 5) / ideal5)
        if full:
            recall.append(len(set(rows).intersection(full)) / len(full))
        hit = any(v >= 2 for v in values[:5])
        hits.append(hit)
        per_case_hit5[key] = float(hit)
        mrr10.append(reciprocal_rank(values))
        err10.append(expected_reciprocal_rank(values))
        prec5.append(sum(1 for v in values[:5] if v >= 2) / 5.0)
        supported.extend(scored[key, ident, method]
                         for ident in case.get("reasons", {}).get(method, {}))
        items = case["candidates"]
        available.update({v["discipline"] for v in items.values() if v["eligible"]})
        shown.update({items[i]["discipline"] for i in rows})
    summary = {
        "cases": len(cases),
        "hit@5": mean(hits),
        "precision@5": mean(prec5),
        "mrr@10": mean(mrr10),
        "err@10": mean(err10),
        "ndcg@5": mean(ndcg5) if ndcg5 else None,
        "ndcg@10": mean(ndcg10) if ndcg10 else None,
        "ndcgCases": len(ndcg10),
        "recall@10": mean(recall) if recall else None,
        "recallCases": len(recall),
        "reasonAccuracy": mean(supported) if supported else None,
        "reasons": len(supported),
        "disciplineCoverage": {k: shown[k] / n for k, n in sorted(available.items())},
    }
    return summary, per_case_ndcg10, per_case_hit5


def compare(source, labels, repeat=None, *, baseline='v1'):
    scored = grades(source, labels)
    fingerprint = digest(source)
    groups = defaultdict(list)
    for case in source["cases"]:
        groups[case["group"]].append(case)
    report = {"releaseId": source["releaseId"], "fingerprint": fingerprint, "groups": {}, "overall": {}, "significance": {}}
    if repeat is not None:
        check(labels["round"] != repeat["round"], "use a different repeat round")
        again = grades(source, repeat)
        disagreements = sum(grade != again[key] for key, grade in scored.items())
        rel_pairs = [(grade, again[key]) for key, grade in scored.items() if not key[2]]
        reason_pairs = [(grade, again[key]) for key, grade in scored.items() if key[2]]
        report["repeat"] = {
            "labels": len(scored),
            "disagreements": disagreements,
            "agreementRate": round(1.0 - disagreements / len(scored), 6) if scored else 1.0,
            "cohenKappa": cohen_kappa(rel_pairs, [0, 1, 2, 3], quadratic=False),
            "weightedKappa": cohen_kappa(rel_pairs, [0, 1, 2, 3], quadratic=True),
            "reasonKappa": cohen_kappa(reason_pairs, [0, 1], quadratic=False),
        }

    all_methods = sorted(source["cases"][0]["rankings"])
    overall_ndcg = {}
    overall_hits = {}
    for method in all_methods:
        summary, case_ndcg, case_hit = _summarize_cases(source["cases"], method, scored)
        report["overall"][method] = summary
        overall_ndcg[method] = case_ndcg
        overall_hits[method] = case_hit

    for group, cases in groups.items():
        by_method = report["groups"][group] = {}
        for method in all_methods:
            summary, _, _ = _summarize_cases(cases, method, scored)
            by_method[method] = summary

    check(baseline in overall_ndcg, "unknown baseline method")
    report["baseline"] = baseline
    for method in all_methods:
        if method == baseline:
            continue
        comparison = report["significance"][f"{method}_vs_{baseline}"] = {}
        for metric, values in (("ndcg@10", overall_ndcg), ("hit@5", overall_hits)):
            shared = sorted(values[baseline].keys() & values[method].keys())
            deltas = [values[method][k] - values[baseline][k] for k in shared]
            comparison[metric] = paired_bootstrap(deltas, digest([fingerprint, metric, baseline, method]))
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
    report.add_argument("--baseline", default="v1")
    args = parser.parse_args()
    source = read(args.source)
    if args.mode == "prepare":
        bundle, _ = prepare(source, args.round)
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(bundle, handle, ensure_ascii=False, indent=2)
    else:
        result = compare(source, read(args.labels), read(args.repeat) if args.repeat else None, baseline=args.baseline)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
