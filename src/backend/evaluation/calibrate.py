"""Offline adaptive recommendation preset calibration and scientific promotion gate.

Strictly offline and deterministic: no network, database, or live service access.
Enforces privacy redaction invariants before running calibration or promotion checks.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import itertools
import json
import math
from pathlib import Path
import re
from statistics import mean
import sys

from backend.evaluation.blind import (
    check,
    compare,
    dcg,
    digest,
    expected_reciprocal_rank,
    paired_bootstrap,
    read,
    reciprocal_rank,
)

# Conservative PII patterns rejected in evaluation/calibration artifacts.
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
_CN_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_SECRET_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9]{16,}\b")


def verify_privacy(payload: object) -> None:
    """Reject evaluation bundles containing raw PII, credentials, or session tokens."""
    strings: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, str):
            strings.append(node)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for k, v in node.items():
                strings.append(str(k))
                walk(v)

    walk(payload)
    for text in strings:
        if _EMAIL_RE.search(text):
            raise ValueError("privacy check failed: email address detected in evaluation input")
        if _JWT_RE.search(text):
            raise ValueError("privacy check failed: JWT token detected in evaluation input")
        if _IPV4_RE.search(text):
            raise ValueError("privacy check failed: IPv4 address detected in evaluation input")
        if _CN_PHONE_RE.search(text):
            raise ValueError("privacy check failed: phone number detected in evaluation input")
        if _SECRET_KEY_RE.search(text):
            raise ValueError("privacy check failed: API secret key detected in evaluation input")


def score_candidate_go_parity(
    metrics: dict[str, float | None],
    weights: dict[str, float],
    metric_order: tuple[str, ...],
) -> tuple[float, float] | None:
    """Reproduce Go Engine.Score missing-metric weight renormalization 1-for-1.

    Returns (match_score_0_100, semantic_0_1) or None if excluded by Go rules.
    """
    used = 0.0
    valid_values: dict[str, float] = {}
    for key in metric_order:
        w = float(weights.get(key, 0.0))
        val = metrics.get(key)
        if val is None or not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        fval = float(val)
        if math.isnan(fval) or math.isinf(fval) or fval < 0.0:
            continue
        clamped = min(1.0, fval)
        valid_values[key] = clamped
        used += w

    sem_weight = float(weights.get("semantic", 0.0))
    if used <= 0.0 or (sem_weight > 0.0 and "semantic" not in valid_values):
        return None

    score = 0.0
    for key, val in valid_values.items():
        w = float(weights.get(key, 0.0))
        if w > 0.0:
            score += 100.0 * (w / used) * val
    score = min(100.0, score)
    sem_val = valid_values.get("semantic", -1.0)
    return score, sem_val


def rank_case_go_parity(
    candidates: dict[str, dict],
    weights: dict[str, float],
    metric_order: tuple[str, ...],
) -> list[str]:
    """Rank eligible candidates and deduplicate by personId matching Go handler/personal.go."""
    scored_rows: list[tuple[float, float, str, str]] = []
    for ident, item in candidates.items():
        if not item.get("eligible", True):
            continue
        res = score_candidate_go_parity(item.get("metrics", {}), weights, metric_order)
        if res is None:
            continue
        score, sem_val = res
        person_id = str(item.get("personId") or "")
        scored_rows.append((score, sem_val, ident, person_id))

    scored_rows.sort(key=lambda r: (-r[0], -r[1], r[2]))
    seen_people: set[str] = set()
    ordered: list[str] = []
    for _score, _sem, ident, person_id in scored_rows:
        if person_id:
            if person_id in seen_people:
                continue
            seen_people.add(person_id)
        ordered.append(ident)
    return ordered


def evaluate_ranked_cases(cases: list[dict], weights: dict[str, float], metric_order: tuple[str, ...]) -> dict:
    """Compute composite and IR metrics for a weight vector over graded calibration cases."""
    ndcgs, mrrs, errs, hits = [], [], [], []
    per_case_ndcg: dict[str, float] = {}
    for case in cases:
        candidates = case["candidates"]
        ranked = rank_case_go_parity(candidates, weights, metric_order)[:10]
        rel = [int(candidates[i]["grade"]) for i in ranked]
        # The ranked result contains at most one appointment per known person.
        # The ideal list must be attainable under the same constraint.
        best = {}
        for ident, item in candidates.items():
            if item.get("eligible", True):
                key = ("person", item["personId"]) if item.get("personId") else ("appointment", ident)
                best[key] = max(best.get(key, 0), item["grade"])
        ideal = dcg(sorted(best.values(), reverse=True), 10)
        if ideal > 0:
            val = dcg(rel, 10) / ideal
            ndcgs.append(val)
            per_case_ndcg[case["id"]] = val
        mrrs.append(reciprocal_rank(rel))
        errs.append(expected_reciprocal_rank(rel))
        hits.append(float(any(g >= 2 for g in rel[:5])))

    mean_ndcg = mean(ndcgs) if ndcgs else 0.0
    mean_mrr = mean(mrrs) if mrrs else 0.0
    mean_hit = mean(hits) if hits else 0.0
    mean_err = mean(errs) if errs else 0.0
    objective = 0.70 * mean_ndcg + 0.20 * mean_mrr + 0.10 * mean_hit
    return {
        "cases": len(cases),
        "ndcg@10": round(mean_ndcg, 6) if ndcgs else None,
        "ndcgCases": len(ndcgs),
        "mrr@10": round(mean_mrr, 6),
        "err@10": round(mean_err, 6),
        "hit@5": round(mean_hit, 6),
        "objective": round(objective, 6),
        "perCaseNdcg": per_case_ndcg,
    }


def simplex_grid(keys: tuple[str, ...], step: int = 10, min_semantic: int = 10) -> list[dict[str, int]]:
    """Generate integer weight vectors on the 100-point simplex."""
    check(type(step) is int and 1 <= step <= 50 and 100 % step == 0, "step must divide 100")
    check(type(min_semantic) is int and 0 <= min_semantic <= 100, "invalid semantic floor")
    check(2 <= len(keys) <= 10 and len(set(keys)) == len(keys), "invalid or duplicate metrics")
    check(math.comb(100 // step + len(keys) - 1, len(keys) - 1) <= 100000,
          "weight grid is too large, increase step")
    units = 100 // step
    k = len(keys)
    vectors: list[dict[str, int]] = []

    def generate(idx: int, remaining: int, current: list[int]) -> None:
        if idx == k - 1:
            vec = dict(zip(keys, [u * step for u in (*current, remaining)]))
            if "semantic" not in vec or vec["semantic"] >= min_semantic:
                vectors.append(vec)
            return
        for u in range(remaining + 1):
            generate(idx + 1, remaining - u, [*current, u])

    generate(0, units, [])
    check(bool(vectors), "empty weight simplex under constraints")
    return vectors


def validate_calibration(dataset):
    release = dataset.get("releaseId")
    check(isinstance(release, str) and release.strip(), "missing calibration releaseId")
    metrics = dataset.get("metrics")
    check(isinstance(metrics, list) and all(isinstance(k, str) and k.strip() == k and k for k in metrics)
          and len(set(metrics)) == len(metrics) >= 2, "invalid or duplicate metrics")
    incumbent = dataset.get("incumbentWeights")
    check(isinstance(incumbent, dict) and set(incumbent) == set(metrics)
          and all(type(w) is int and 0 <= w <= 100 for w in incumbent.values())
          and sum(incumbent.values()) == 100, "invalid incumbentWeights")
    cases = dataset.get("cases")
    check(isinstance(cases, list) and len(cases) >= 2, "need at least two calibration cases")
    seen, observations = set(), set()
    for case in cases:
        key = case.get("id")
        check(isinstance(key, str) and key.strip() == key and key and key not in seen,
              "missing or duplicate calibration case ID")
        seen.add(key)
        check(case.get("releaseId", release) == release, "mixed calibration releases")
        candidates = case.get("candidates")
        check(isinstance(candidates, dict) and candidates, "missing calibration candidates")
        for ident, item in candidates.items():
            check(isinstance(ident, str) and ident.strip() and isinstance(item, dict), "invalid candidate")
            check(type(item.get("eligible", True)) is bool and isinstance(item.get("personId", ""), str),
                  "invalid eligibility or person ID")
            g = item.get("grade")
            check(type(g) is int and 0 <= g <= 3, "candidate grade must be int in 0..3")
            values = item.get("metrics")
            check(isinstance(values, dict) and values.keys() <= set(metrics), "unexpected candidate metrics")
            for value in values.values():
                check(value is None or (type(value) in (float, int) and (value == -1 or 0 <= value <= 1)),
                      "metrics must be normalized scores or unknown")
        # A renamed copy of the same query and observations is not independent.
        profile = case.get("profile", "")
        check(isinstance(profile, str), "invalid profile")
        observations_key = sorted(digest([item.get("eligible", True),
                                          [item["metrics"].get(k) for k in metrics]])
                                  for item in candidates.values())
        fingerprint = digest([" ".join(profile.casefold().split()), observations_key])
        check(fingerprint not in observations, "duplicate calibration observations")
        observations.add(fingerprint)
    return tuple(metrics), cases, incumbent


# Six non-tied pairs are the minimum for a two-sided exact sign test to
# reach 5% even when every comparison favors the same method.
MIN_PAIRS = 6
MAX_P_VALUE = 0.05


def sufficient_evidence(stat, minimum=MIN_PAIRS, max_p=MAX_P_VALUE):
    return (stat["pairs"] >= minimum and stat["meanDelta"] is not None
            and stat["ci95"][0] is not None and stat["pValue"] is not None
            and stat["pValue"] <= max_p and stat["wins"] > stat["losses"])


def calibrate_weights(
    dataset: dict,
    *,
    step: int = 10,
    folds: int = 5,
    min_semantic: int = 10,
) -> dict:
    """Cross-validated offline weight calibration preventing overfitting on small label sets."""
    verify_privacy(dataset)
    metric_order, cases, incumbent = validate_calibration(dataset)
    check(type(folds) is int and folds >= 2, "folds must be at least two")
    grid = simplex_grid(metric_order, step=step, min_semantic=min_semantic)
    k_folds = min(folds, len(cases))
    if incumbent not in grid and incumbent.get("semantic", min_semantic) >= min_semantic:
        grid.append(incumbent)

    # Deterministic stratified assignment across groups so every fold stays balanced.
    ordered_cases = sorted(cases, key=lambda c: (str(c.get("group", "")), str(c["id"])))
    fold_buckets: list[list[dict]] = [[] for _ in range(k_folds)]
    for idx, case in enumerate(ordered_cases):
        fold_buckets[idx % k_folds].append(case)

    def pick_best(train_cases: list[dict]) -> dict[str, int]:
        best_w = incumbent
        best_key = (-1.0, -1.0, ())
        for cand_w in grid:
            ev = evaluate_ranked_cases(train_cases, cand_w, metric_order)
            # Break ties in favor of smaller L1 distance from incumbent preset for stability.
            l1_dist = sum(abs(cand_w[m] - incumbent[m]) for m in metric_order)
            tie_key = (ev["objective"], -l1_dist, tuple(cand_w[m] for m in metric_order))
            if tie_key > best_key:
                best_key = tie_key
                best_w = cand_w
        return best_w

    oof_ndcgs: list[float] = []
    oof_mrrs: list[float] = []
    oof_hits: list[float] = []
    oof_by_case: dict[str, float] = {}
    fold_weights: list[dict[str, int]] = []

    for fold_idx in range(k_folds):
        val_cases = fold_buckets[fold_idx]
        train_cases = list(itertools.chain.from_iterable(
            b for i, b in enumerate(fold_buckets) if i != fold_idx
        ))
        chosen = pick_best(train_cases)
        fold_weights.append(chosen)
        val_eval = evaluate_ranked_cases(val_cases, chosen, metric_order)
        for cid, val in val_eval["perCaseNdcg"].items():
            oof_by_case[cid] = val
            oof_ndcgs.append(val)
        oof_mrrs.extend([val_eval["mrr@10"]] * len(val_cases))
        oof_hits.extend([val_eval["hit@5"]] * len(val_cases))

    recommended = pick_best(ordered_cases)
    incumbent_eval = evaluate_ranked_cases(ordered_cases, incumbent, metric_order)
    full_fit_eval = evaluate_ranked_cases(ordered_cases, recommended, metric_order)

    shared_ids = sorted(set(oof_by_case).intersection(incumbent_eval["perCaseNdcg"]))
    oof_deltas = [oof_by_case[cid] - incumbent_eval["perCaseNdcg"][cid] for cid in shared_ids]
    bootstrap = paired_bootstrap(oof_deltas, digest([dataset.get("releaseId", ""), "calibrate"]))

    oof_mean_ndcg = round(mean(oof_ndcgs), 6) if oof_ndcgs else None
    verdict = "hold"
    if recommended != incumbent:
        if (sufficient_evidence(bootstrap) and bootstrap["meanDelta"] > 0
                and bootstrap["ci95"][0] >= -0.01):
            verdict = "promote"
        elif bootstrap["meanDelta"] is not None and bootstrap["meanDelta"] < -0.01:
            verdict = "reject"

    return {
        "releaseId": dataset["releaseId"],
        "fingerprint": digest(dataset),
        "discipline": dataset.get("discipline", "mixed"),
        "folds": k_folds,
        "gridSize": len(grid),
        "incumbentWeights": incumbent,
        "recommendedWeights": recommended,
        "incumbentMetrics": {k: v for k, v in incumbent_eval.items() if k != "perCaseNdcg"},
        "inSampleMetrics": {k: v for k, v in full_fit_eval.items() if k != "perCaseNdcg"},
        "outOfFoldMetrics": {
            "ndcg@10": oof_mean_ndcg,
            "ndcgCases": len(oof_ndcgs),
            "mrr@10": round(mean(oof_mrrs), 6) if oof_mrrs else 0.0,
            "hit@5": round(mean(oof_hits), 6) if oof_hits else 0.0,
        },
        "outOfFoldVsIncumbent": bootstrap,
        "foldSelectedWeights": fold_weights,
        "verdict": verdict,
    }


@dataclass(frozen=True)
class GatePolicy:
    min_ndcg_delta: float = 0.0
    ci95_lower_tolerance: float = -0.02
    max_group_ndcg_drop: float = 0.05
    max_hit5_drop: float = 0.02
    min_reason_accuracy: float = 0.85
    min_weighted_kappa: float = 0.60
    min_pairs: int = MIN_PAIRS
    max_p_value: float = MAX_P_VALUE


def evaluate_promotion_gate(
    source: dict,
    labels: dict,
    *,
    repeat: dict | None = None,
    candidate: str = "v2",
    baseline: str = "v1",
    policy: GatePolicy = GatePolicy(),
) -> dict:
    """Evaluate a blind-graded candidate ranking against hard promotion guardrails."""
    verify_privacy(source)
    verify_privacy(labels)
    if repeat is not None:
        verify_privacy(repeat)

    check(candidate != baseline, "candidate and baseline must differ")
    report = compare(source, labels, repeat, baseline=baseline)
    check(candidate in report["overall"] and baseline in report["overall"], "unknown candidate or baseline method")

    cand_overall = report["overall"][candidate]
    base_overall = report["overall"][baseline]
    checks_out: list[dict] = []
    hard_fail = False
    needs_hold = False

    # 1. Annotation reliability gate (when repeat round is supplied)
    if "repeat" in report:
        w_kappa = report["repeat"]["weightedKappa"]
        passed = w_kappa is not None and w_kappa >= policy.min_weighted_kappa
        if not passed:
            needs_hold = True
        checks_out.append({
            "gate": "annotation_reliability",
            "passed": passed,
            "observed": w_kappa,
            "threshold": f">= {policy.min_weighted_kappa}",
        })

    # 2. Overall NDCG@10 non-inferiority / improvement & CI gate
    comparison = report["significance"][f"{candidate}_vs_{baseline}"]["ndcg@10"]
    ndcg_delta = comparison["meanDelta"]
    ci_low = comparison["ci95"][0]
    independent = {digest([" ".join(c["profile"].casefold().split()),
                           sorted(digest(item) for item in c["candidates"].values())])
                   for c in source["cases"]}
    unique = len(independent) == len(source["cases"])
    ndcg_ok = (unique and sufficient_evidence(comparison, policy.min_pairs, policy.max_p_value)
               and ndcg_delta >= policy.min_ndcg_delta and ci_low >= policy.ci95_lower_tolerance)
    if ndcg_delta is not None and ndcg_delta < -abs(policy.ci95_lower_tolerance):
        hard_fail = True
    elif not ndcg_ok:
        needs_hold = True
    checks_out.append({
        "gate": "overall_ndcg10",
        "passed": ndcg_ok,
        "observed": {"delta": ndcg_delta, "ci95Low": ci_low, "pairs": comparison["pairs"],
                     "pValue": comparison["pValue"], "uniqueObservations": unique},
        "threshold": (f"unique pairs >= {policy.min_pairs}, wins > losses, p <= {policy.max_p_value}, "
                      f"delta >= {policy.min_ndcg_delta}, ci95Low >= {policy.ci95_lower_tolerance}"),
    })

    # 3. Top-5 Hit gate
    hit_delta = cand_overall["hit@5"] - base_overall["hit@5"]
    hit_ok = hit_delta >= -policy.max_hit5_drop
    if not hit_ok:
        hard_fail = True
    checks_out.append({
        "gate": "overall_hit5",
        "passed": hit_ok,
        "observed": round(hit_delta, 6),
        "threshold": f"delta >= {-policy.max_hit5_drop}",
    })

    # 4. Per-stratum non-regression guardrail
    worst_group = None
    worst_drop = 0.0
    unmeasured = []
    for group_name, by_method in report["groups"].items():
        g_cand = by_method[candidate]["ndcg@10"]
        g_base = by_method[baseline]["ndcg@10"]
        if g_cand is not None and g_base is not None:
            drop = g_base - g_cand
            if drop > worst_drop:
                worst_drop = drop
                worst_group = group_name
        else:
            unmeasured.append(group_name)
    stratum_ok = not unmeasured and worst_drop <= policy.max_group_ndcg_drop
    if worst_drop > policy.max_group_ndcg_drop:
        hard_fail = True
    if unmeasured:
        needs_hold = True
    checks_out.append({
        "gate": "stratum_non_regression",
        "passed": stratum_ok,
        "observed": {"worstGroup": worst_group, "maxDrop": round(worst_drop, 6), "unmeasured": unmeasured},
        "threshold": f"maxDrop <= {policy.max_group_ndcg_drop}",
    })

    # 5. Explanation faithfulness gate
    reason_acc = cand_overall["reasonAccuracy"]
    reason_ok = reason_acc is None or reason_acc >= policy.min_reason_accuracy
    if not reason_ok:
        hard_fail = True
    checks_out.append({
        "gate": "explanation_faithfulness",
        "passed": reason_ok,
        "observed": reason_acc,
        "threshold": f"null or >= {policy.min_reason_accuracy}",
    })

    verdict = "reject" if hard_fail else ("hold" if needs_hold else "promote")
    return {
        "releaseId": report["releaseId"],
        "fingerprint": report["fingerprint"],
        "candidate": candidate,
        "baseline": baseline,
        "verdict": verdict,
        "checks": checks_out,
        "candidateOverall": cand_overall,
        "baselineOverall": base_overall,
        "repeat": report.get("repeat"),
    }


def render_markdown_summary(result: dict) -> str:
    """Render a concise human-reviewable Markdown card for PR/audit archival."""
    if "recommendedWeights" in result:
        lines = [
            f"## 离线自适应权重标定报告 (`{result['releaseId']}` · `{result['discipline']}`)",
            "",
            f"- **标定结论**: `{result['verdict']}`（{result['folds']} 折交叉验证，网格规模 {result['gridSize']}）",
            f"- **现行权重**: `{json.dumps(result['incumbentWeights'], ensure_ascii=False)}`",
            f"- **推荐权重**: `{json.dumps(result['recommendedWeights'], ensure_ascii=False)}`",
            f"- **现行 NDCG@10 / MRR@10 / Hit@5**: `{result['incumbentMetrics']['ndcg@10']}` / `{result['incumbentMetrics']['mrr@10']}` / `{result['incumbentMetrics']['hit@5']}`",
            f"- **折外 (OOF) NDCG@10 / MRR@10 / Hit@5**: `{result['outOfFoldMetrics']['ndcg@10']}` / `{result['outOfFoldMetrics']['mrr@10']}` / `{result['outOfFoldMetrics']['hit@5']}`",
            f"- **折外 ΔNDCG@10 (95% CI)**: `{result['outOfFoldVsIncumbent']['meanDelta']}` (`{result['outOfFoldVsIncumbent']['ci95']}`)",
        ]
        return "\n".join(lines)

    lines = [
        f"## 推荐算法盲评准入门禁报告 (`{result['releaseId']}` · `{result['candidate']}` vs `{result['baseline']}`)",
        "",
        f"- **准入裁决**: `{result['verdict']}`",
        "",
        "| 门禁项 | 状态 | 观测值 | 阈值 |",
        "| --- | --- | --- | --- |",
    ]
    for item in result["checks"]:
        mark = "PASS" if item["passed"] else "FAIL"
        lines.append(f"| `{item['gate']}` | {mark} | `{json.dumps(item['observed'], ensure_ascii=False)}` | `{item['threshold']}` |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_priv = sub.add_parser("check-privacy", help="verify an evaluation JSON file contains no PII or credentials")
    p_priv.add_argument("input", type=Path)

    p_gate = sub.add_parser("gate", help="run promotion gate on blind-graded evaluation labels")
    p_gate.add_argument("source", type=Path)
    p_gate.add_argument("labels", type=Path)
    p_gate.add_argument("--repeat", type=Path)
    p_gate.add_argument("--candidate", default="v2")
    p_gate.add_argument("--baseline", default="v1")
    p_gate.add_argument("--markdown", action="store_true")

    p_fit = sub.add_parser("fit", help="run K-fold cross-validated weight preset calibration")
    p_fit.add_argument("dataset", type=Path)
    p_fit.add_argument("--step", type=int, default=10)
    p_fit.add_argument("--folds", type=int, default=5)
    p_fit.add_argument("--min-semantic", type=int, default=10)
    p_fit.add_argument("--markdown", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "check-privacy":
        verify_privacy(read(args.input))
        print(json.dumps({"ok": True, "file": str(args.input)}, ensure_ascii=False))
        return 0
    if args.command == "gate":
        out = evaluate_promotion_gate(
            read(args.source),
            read(args.labels),
            repeat=read(args.repeat) if args.repeat else None,
            candidate=args.candidate,
            baseline=args.baseline,
        )
        print(render_markdown_summary(out) if args.markdown else json.dumps(out, ensure_ascii=False, indent=2))
        return {"promote": 0, "hold": 3, "reject": 1}[out["verdict"]]
    out = calibrate_weights(
        read(args.dataset),
        step=args.step,
        folds=args.folds,
        min_semantic=args.min_semantic,
    )
    print(render_markdown_summary(out) if args.markdown else json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
