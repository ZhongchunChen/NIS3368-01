"""Unit tests for scientific IR metrics, statistical significance, Go scoring parity,
cross-validated adaptive weight calibration, PII guards, and promotion gates."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from backend.evaluation.blind import cohen_kappa, compare, prepare, read
from backend.evaluation.calibrate import (
    GatePolicy,
    calibrate_weights,
    evaluate_promotion_gate,
    rank_case_go_parity,
    render_markdown_summary,
    score_candidate_go_parity,
    verify_privacy,
)


class ScientificEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.source = read(Path(__file__).with_name("example.json"))

    def _grade(self, source, round_id=1, relevant_id="a", reason_ok=1):
        form, mapping = prepare(source, round_id)
        for row in form["rows"]:
            _, ident, method = mapping[row["token"]]
            row["grade"] = reason_ok if method else (3 if ident == relevant_id else 0)
        return form

    def test_extended_ir_metrics_kappa_and_paired_significance(self):
        first = self._grade(self.source, 1)
        second = self._grade(self.source, 2)
        report = compare(self.source, first, second)

        self.assertEqual(report["repeat"]["agreementRate"], 1.0)
        self.assertEqual(report["repeat"]["cohenKappa"], 1.0)
        self.assertEqual(report["repeat"]["weightedKappa"], 1.0)

        v2 = report["overall"]["v2"]
        v1 = report["overall"]["v1"]
        self.assertEqual(v2["mrr@10"], 1.0)
        self.assertEqual(v1["mrr@10"], 0.0)
        self.assertGreater(v2["err@10"], v1["err@10"])
        self.assertEqual(v2["precision@5"], 0.2)
        self.assertEqual(v2["ndcg@5"], 1.0)

        sig = report["significance"]["v2_vs_v1"]["ndcg@10"]
        self.assertEqual(sig["wins"], 1)
        self.assertEqual(sig["losses"], 0)
        self.assertGreater(sig["meanDelta"], 0.5)

        # Partial disagreement lowers kappa below 1.0
        self.assertLess(cohen_kappa([(3, 3), (0, 0), (3, 0), (2, 2)], [0, 1, 2, 3], quadratic=True), 1.0)

    def test_go_scoring_renormalization_tie_breaking_and_person_deduplication(self):
        order = ("semantic", "school", "activity")
        weights = {"semantic": 50, "school": 30, "activity": 20}

        # Missing activity (-1 / None) renormalizes effective weights to 50/80 and 30/80
        res = score_candidate_go_parity({"semantic": 0.8, "school": 1.0, "activity": None}, weights, order)
        self.assertIsNotNone(res)
        score, sem = res
        self.assertAlmostEqual(score, 100.0 * (50 * 0.8 + 30 * 1.0) / 80.0)
        self.assertAlmostEqual(sem, 0.8)

        # Missing semantic when semantic weight > 0 excludes candidate, matching Go Engine.Score
        self.assertIsNone(score_candidate_go_parity({"semantic": None, "school": 1.0, "activity": 1.0}, weights, order))

        # Tie-breaker prefers higher semantic score, then lexicographical ID, then deduplicates personId
        candidates = {
            "cs__b": {"eligible": True, "personId": "p1", "metrics": {"semantic": 0.9, "school": 0.5, "activity": 0.5}},
            "cs__a": {"eligible": True, "personId": "p1", "metrics": {"semantic": 0.7, "school": 0.8333333, "activity": 0.5}},
            "cs__c": {"eligible": True, "personId": "p2", "metrics": {"semantic": 0.7, "school": 0.8333333, "activity": 0.5}},
            "cs__ineligible": {"eligible": False, "metrics": {"semantic": 1.0, "school": 1.0, "activity": 1.0}},
        }
        ranked = rank_case_go_parity(candidates, weights, order)
        self.assertEqual(ranked[0], "cs__b")
        self.assertNotIn("cs__a", ranked, "duplicate personId must keep only highest-ranked appointment")
        self.assertNotIn("cs__ineligible", ranked)

    def test_cross_validated_adaptive_weight_calibration_improves_out_of_fold_ndcg(self):
        # Construct 6 anonymized school-priority cases where school+semantic outperforms citation-heavy incumbent
        cases = []
        for idx in range(6):
            cases.append({
                "id": f"case_{idx:02d}",
                "group": "院校偏好",
                "candidates": {
                    f"cand_target_{idx}": {
                        "eligible": True,
                        "grade": 3,
                        "metrics": {"semantic": 0.75, "school": 1.0, "citations": 0.15},
                    },
                    f"cand_high_cite_{idx}": {
                        "eligible": True,
                        "grade": 1,
                        "metrics": {"semantic": 0.65, "school": 0.0, "citations": 1.0},
                    },
                    f"cand_irrelevant_{idx}": {
                        "eligible": True,
                        "grade": 0,
                        "metrics": {"semantic": 0.20, "school": 1.0, "citations": 0.90},
                    },
                },
            })
        dataset = {
            "releaseId": "calib-2026-12",
            "discipline": "cs",
            "metrics": ["semantic", "school", "citations"],
            "incumbentWeights": {"semantic": 20, "school": 10, "citations": 70},
            "cases": cases,
        }
        result = calibrate_weights(dataset, step=20, folds=3, min_semantic=20)
        self.assertEqual(sum(result["recommendedWeights"].values()), 100)
        self.assertGreater(result["outOfFoldMetrics"]["ndcg@10"], result["incumbentMetrics"]["ndcg@10"])
        self.assertEqual(result["verdict"], "promote")
        md = render_markdown_summary(result)
        self.assertIn("离线自适应权重标定报告", md)

    def test_promotion_gate_verdicts_and_privacy_guard(self):
        # 1. Clean win -> promote
        multi_source = {
            "releaseId": "gate-01",
            "cases": [
                {
                    "id": f"q{i}",
                    "releaseId": "gate-01",
                    "group": "研究方向" if i % 2 == 0 else "招生",
                    "profile": "研究多模态推理与视觉语言导航。",
                    "candidates": {
                        "a": {"discipline": "cs", "eligible": True, "evidence": ["研究视觉语言导航与具身推理。"]},
                        "b": {"discipline": "cs", "eligible": True, "evidence": ["研究数据库事务调度。"]},
                    },
                    "rankings": {"v1": ["b", "a"], "v2": ["a", "b"], "full": ["a", "b"]},
                    "reasons": {
                        "v2": {"a": {"quote": "研究视觉语言导航与具身推理。", "text": "直接吻合多模态与视觉语言导航方向。"}}
                    },
                }
                for i in range(6)
            ],
        }
        r1 = self._grade(multi_source, 1, relevant_id="a", reason_ok=1)
        r2 = self._grade(multi_source, 2, relevant_id="a", reason_ok=1)
        promoted = evaluate_promotion_gate(multi_source, r1, repeat=r2)
        self.assertEqual(promoted["verdict"], "promote")
        self.assertIn("PASS", render_markdown_summary(promoted))

        # 2. Unfaithful LLM explanations -> reject
        bad_reasons = self._grade(multi_source, 1, relevant_id="a", reason_ok=0)
        rejected = evaluate_promotion_gate(multi_source, bad_reasons, policy=GatePolicy(min_reason_accuracy=0.85))
        self.assertEqual(rejected["verdict"], "reject")

        # 3. Noisy repeat annotations (inverted second round) -> hold
        noisy_r2 = self._grade(multi_source, 2, relevant_id="b", reason_ok=1)
        held = evaluate_promotion_gate(multi_source, r1, repeat=noisy_r2)
        self.assertEqual(held["verdict"], "hold")

        # 4. PII guard rejects leaked emails, IPs, phones, and JWTs
        for leaked in (
            {"profile": "联系我 student@sjtu.edu.cn"},
            {"profile": "来源 IP 192.168.1.15"},
            {"profile": "手机号 13812345678"},
            {"token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlMTIzNDU"},
        ):
            with self.assertRaises(ValueError):
                verify_privacy(json.loads(json.dumps(leaked)))


if __name__ == "__main__":
    unittest.main()
