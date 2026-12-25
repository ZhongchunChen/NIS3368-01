"""Offline adaptive recommendation preset calibration and scientific promotion gate.

Strictly offline and deterministic: no network, database, or live service access.
Enforces privacy redaction invariants before running calibration or promotion checks.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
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
        eligible_grades = sorted(
            (int(v["grade"]) for v in candidates.values() if v.get("eligible", True)),
            reverse=True,
        )
        ideal = dcg(eligible_grades, 10)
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
        "ndcg@10": round(mean_ndcg, 6),
        "mrr@10": round(mean_mrr, 6),
        "err@10": round(mean_err, 6),
        "hit@5": round(mean_hit, 6),
        "objective": round(objective, 6),
        "perCaseNdcg": per_case_ndcg,
    }


def simplex_grid(keys: tuple[str, ...], step: int = 10, min_semantic: int = 10) -> list[dict[str, int]]:
    """Generate integer weight vectors on the 100-point simplex."""
    check(1 <= step <= 50 and 100 % step == 0, "step must divide 100")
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


def calibrate_weights(
    dataset: dict,
    *,
    step: int = 10,
    folds: int = 5,
    min_semantic: int = 10,
) -> dict:
    """Cross-validated offline weight calibration preventing overfitting on small label sets."""
    verify_privacy(dataset)
    metric_order = tuple(dataset["metrics"])
    cases = list(dataset["cases"])
    incumbent = {k: int(dataset["incumbentWeights"][k]) for k in metric_order}
    check(len(metric_order) >= 2 and len(cases) >= 2, "need >=2 metrics and >=2 cases")
    check(sum(incumbent.values()) == 100, "incumbentWeights must sum to 100")

    for case in cases:
        check(case.get("id") and case.get("candidates"), "invalid calibration case")
        for item in case["candidates"].values():
            g = item.get("grade")
            check(type(g) is int and 0 <= g <= 3, "candidate grade must be int in 0..3")

    grid = simplex_grid(metric_order, step=step, min_semantic=min_semantic)
    k_folds = min(max(2, folds), len(cases))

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
        oof_mrrs.append(val_eval["mrr@10"])
        oof_hits.append(val_eval["hit@5"])

    recommended = pick_best(ordered_cases)
    incumbent_eval = evaluate_ranked_cases(ordered_cases, incumbent, metric_order)
    full_fit_eval = evaluate_ranked_cases(ordered_cases, recommended, metric_order)

    shared_ids = sorted(set(oof_by_case).intersection(incumbent_eval["perCaseNdcg"]))
    oof_deltas = [oof_by_case[cid] - incumbent_eval["perCaseNdcg"][cid] for cid in shared_ids]
    bootstrap = paired_bootstrap(oof_deltas, digest([dataset.get("releaseId", ""), "calibrate"]))

    oof_mean_ndcg = round(mean(oof_ndcgs), 6) if oof_ndcgs else 0.0
    verdict = "hold"
    if recommended != incumbent:
        if bootstrap["meanDelta"] is not None and bootstrap["meanDelta"] > 0 and (bootstrap["ci95"][0] or 0) >= -0.01:
            verdict = "promote"
        elif bootstrap["meanDelta"] is not None and bootstrap["meanDelta"] < -0.01:
            verdict = "reject"

    return {
        "releaseId": dataset.get("releaseId", "offline"),
        "discipline": dataset.get("discipline", "mixed"),
        "folds": k_folds,
        "gridSize": len(grid),
        "incumbentWeights": incumbent,
        "recommendedWeights": recommended,
        "incumbentMetrics": {k: v for k, v in incumbent_eval.items() if k != "perCaseNdcg"},
        "inSampleMetrics": {k: v for k, v in full_fit_eval.items() if k != "perCaseNdcg"},
        "outOfFoldMetrics": {
            "ndcg@10": oof_mean_ndcg,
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

    report = compare(source, labels, repeat)
    check(candidate in report["overall"] and baseline in report["overall"], "unknown candidate or baseline method")

    cand_overall = report["overall"][candidate]
    base_overall = report["overall"][baseline]
    checks_out: list[dict] = []
    hard_fail = False
    needs_hold = False

    # 1. Annotation reliability gate (when repeat round is supplied)
    if "repeat" in report:
        w_kappa = report["repeat"]["weightedKappa"]
        passed = w_kappa is None or w_kappa >= policy.min_weighted_kappa
        if not passed:
            needs_hold = True
        checks_out.append({
            "gate": "annotation_reliability",
            "passed": passed,
            "observed": w_kappa,
            "threshold": f">= {policy.min_weighted_kappa}",
        })

    # 2. Overall NDCG@10 non-inferiority / improvement & CI gate
    cand_ndcg = cand_overall["ndcg@10"]
    base_ndcg = base_overall["ndcg@10"]
    ndcg_delta = (cand_ndcg - base_ndcg) if (cand_ndcg is not None and base_ndcg is not None) else 0.0
    sig_key = f"{candidate}_vs_{baseline}"
    ci_low = None
    if sig_key in report["significance"]:
        ci_low = report["significance"][sig_key]["ndcg@10"]["ci95"][0]
    ndcg_ok = ndcg_delta >= policy.min_ndcg_delta and (ci_low is None or ci_low >= policy.ci95_lower_tolerance)
    if ndcg_delta < -abs(policy.ci95_lower_tolerance):
        hard_fail = True
    elif not ndcg_ok:
        needs_hold = True
    checks_out.append({
        "gate": "overall_ndcg10",
        "passed": ndcg_ok,
        "observed": {"delta": round(ndcg_delta, 6), "ci95Low": ci_low},
        "threshold": f"delta >= {policy.min_ndcg_delta} and ci95Low >= {policy.ci95_lower_tolerance}",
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
    for group_name, by_method in report["groups"].items():
        g_cand = by_method[candidate]["ndcg@10"]
        g_base = by_method[baseline]["ndcg@10"]
        if g_cand is not None and g_base is not None:
            drop = g_base - g_cand
            if drop > worst_drop:
                worst_drop = drop
                worst_group = group_name
    stratum_ok = worst_drop <= policy.max_group_ndcg_drop
    if not stratum_ok:
        hard_fail = True
    checks_out.append({
        "gate": "stratum_non_regression",
        "passed": stratum_ok,
        "observed": {"worstGroup": worst_group, "maxDrop": round(worst_drop, 6)},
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
        return 0 if out["verdict"] != "reject" else 1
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
