"""End-to-end integration tests for pipeline, CLI commands, and live ThreadingHTTPServer."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from membrane_filter_query.server import FilterPipelineRuntime, create_http_server


REPO_ROOT = Path(__file__).resolve().parents[1]


class TestEndToEnd(unittest.TestCase):
    """End-to-end tests covering full pipeline, , CLI, and live HTTP server."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.runtime = FilterPipelineRuntime(
            db_path=self.tmp_dir / "e2e.db",
            config_dir=REPO_ROOT / "configs",
            sample_dir=REPO_ROOT / "sample_data",
            manifest_dir=self.tmp_dir,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_pipeline_mce_acetone_rewrite_and_swell_block(self) -> None:
        """Fullwidth/Greek MCE + acetone alias rewrites safely to PTFE with inhibition sheet."""
        res = self.runtime.process_query("０．２２μｍ 混纤 MCE 针头滤器 25mm 过滤阿西酮")
        self.assertEqual(res["compatibility"]["overall_verdict"], "FORBIDDEN")
        self.assertTrue(res["swell_inhibition"]["inhibition_sheet"]["has_hazard"])
        self.assertIn("PTFE", res["swell_inhibition"]["inhibition_sheet"]["safe_replacements"])
        self.assertFalse(res["ranking"]["is_ood"])
        top_sku = res["ranking"]["ranked_skus"][0]
        self.assertEqual(top_sku["polymer"], "PTFE")
        self.assertEqual(top_sku["pore_um"], 0.22)

    def test_hot_release_config_hash_propagation(self) -> None:
        """Hot release propagates config_hash across 3 modules and alters query result."""
        v1_state = self.runtime.release_service.get_active_state()
        before = self.runtime.process_query("0.45μm 尼龙66 25mm 醋酐")
        self.assertFalse(before["swell_inhibition"]["inhibition_sheet"]["has_hazard"])

        v2_payload = copy.deepcopy(self.runtime.defaults_cfg)
        v2_payload["solvent_aliases"]["ACETIC_ANHYDRIDE"] = ["乙酸酐", "醋酐"]
        v2_payload["solvent_alias_edges"].extend([["乙酸酐", "醋酐"], ["醋酐", "乙酸酐"]])
        v2_payload["swell_block_rules"].append(
            {
                "rule_id": "SWL-NYLON-AC2O",
                "polymer": "NYLON66",
                "solvents": ["ACETIC_ANHYDRIDE"],
                "severity": "DEGRADE",
                "swell_ratio": 3.4,
                "extractable_ppm": 430.0,
                "replacement": "PTFE",
                "reason": "尼龙在醋酐中发生酰化降解",
            }
        )
        receipt = self.runtime.release_service.release(
            version="dict-e2e-v2",
            payload=v2_payload,
            expected_revision=v1_state.active_revision,
        )
        hashes = self.runtime.release_service.inspect_module_hashes()
        self.assertEqual(hashes["solvent_alias_net"]["config_hash"], receipt.config_hash)
        self.assertEqual(hashes["acid_swell_blocker"]["config_hash"], receipt.config_hash)
        self.assertEqual(hashes["filter_query_trail"]["config_hash"], receipt.config_hash)

        # Re-querying after hot release picks up newly published swell rule immediately
        after = self.runtime.process_query(
            "0.45μm 尼龙66 25mm 醋酐",
            explicit_solvents=("ACETIC_ANHYDRIDE",),
        )
        self.assertEqual(after["config_hash"], receipt.config_hash)
        self.assertTrue(after["swell_inhibition"]["inhibition_sheet"]["has_hazard"])

    def test_cli_demo_outputs_valid_json(self) -> None:
        """CLI demo subcommand exits 0 and emits valid structured JSON."""
        proc = subprocess.run(
            [sys.executable, "-m", "membrane_filter_query.cli", "demo"],
            cwd=str(REPO_ROOT),
            env={"PYTHONPATH": str(REPO_ROOT / "src")},
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["mode"], "demo")
        self.assertGreaterEqual(data["queries_processed"], 6)
        self.assertEqual(data["hot_release"]["action"], "PUBLISH")
        self.assertEqual(data["rollback"]["action"], "ROLLBACK")

    def test_cli_degraded_outputs_valid_json(self) -> None:
        """CLI degraded subcommand exits 0 and verifies OOD and boundary guards."""
        proc = subprocess.run(
            [sys.executable, "-m", "membrane_filter_query.cli", "degraded"],
            cwd=str(REPO_ROOT),
            env={"PYTHONPATH": str(REPO_ROOT / "src")},
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["mode"], "degraded")
        by_id = {item["case_id"]: item for item in data["outcomes"]}
        self.assertTrue(by_id["DIRTY-OOD-01"]["is_ood"])
        self.assertTrue(by_id["DIRTY-OOD-02"]["is_ood"])
        self.assertTrue(by_id["DIRTY-EMPTY-03"]["is_ood"])
        self.assertGreaterEqual(len(by_id["DIRTY-PORE-BOUNDARY-04"]["blocked_transitions"]), 1)

    def test_live_http_server_rewrite_release_and_trail(self) -> None:
        """Live ThreadingHTTPServer on port 0 handles health, rewrite, release, and trail."""
        server = create_http_server(host="127.0.0.1", port=0, runtime=self.runtime)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(f"{base}/healthz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                health = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(health["status"], "ok")

            req = urllib.request.Request(
                f"{base}/api/v1/filter/rewrite",
                data=json.dumps({"query": "0.22μm PES 33mm 缓冲液"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                rw = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(rw["ranking"]["ranked_skus"][0]["sku_id"], "FLT-PES-022-33")

            with urllib.request.urlopen(f"{base}/api/v1/filter/trail/recent?limit=5", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                trail = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(trail["entries"]), 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_live_http_server_optimistic_lock_409_and_rollback(self) -> None:
        """HTTP /dict/release returns 409 on stale revision and /dict/rollback restores v1."""
        server = create_http_server(host="127.0.0.1", port=0, runtime=self.runtime)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"
            v1_state = self.runtime.release_service.get_active_state()
            payload = copy.deepcopy(self.runtime.defaults_cfg)

            # Stale revision -> HTTP 409 Conflict
            bad_req = urllib.request.Request(
                f"{base}/api/v1/filter/dict/release",
                data=json.dumps(
                    {
                        "version": "dict-http-bad",
                        "payload": payload,
                        "expected_revision": v1_state.active_revision + 99,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req, timeout=3)
            self.assertEqual(ctx.exception.code, 409)

            # Valid release -> HTTP 200
            good_req = urllib.request.Request(
                f"{base}/api/v1/filter/dict/release",
                data=json.dumps(
                    {
                        "version": "dict-http-v2",
                        "payload": payload,
                        "expected_revision": v1_state.active_revision,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(good_req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                pub_body = json.loads(resp.read().decode("utf-8"))
                new_rev = pub_body["receipt"]["active_revision"]

            # Rollback -> HTTP 200
            rb_req = urllib.request.Request(
                f"{base}/api/v1/filter/dict/rollback",
                data=json.dumps(
                    {
                        "target_version": v1_state.active_version,
                        "expected_revision": new_rev,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(rb_req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                rb_body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(rb_body["receipt"]["config_hash"], v1_state.config_hash)
        finally:
            server.shutdown()
            server.server_close()


    def test_tandem_mixed_pore_end_to_end(self) -> None:
        """Tandem mesh+micron query: prefilter preserved, main push in-stock and boundary-safe."""
        res = self.runtime.process_query("400目 预滤 后接 0.22μm 除菌 PTFE 25mm 乙酸乙酯")
        intent = res["tokens"]["pore_intent"]
        self.assertEqual(intent["mode"], "TANDEM")
        self.assertEqual(intent["primary_pore_um"], 0.22)
        self.assertIn(38.0, intent["prefilter_pore_um_values"])
        # 串联意图经改写阶段回显, 预滤级不丢失
        self.assertEqual(res["rewrites"]["pore_intent"]["mode"], "TANDEM")
        self.assertIn(38.0, res["rewrites"]["pore_intent"]["prefilter_pore_um_values"])
        for cand in res["rewrites"]["candidates"]:
            self.assertLessEqual(cand["pore_um"], 0.22)
        # 主推规格: 有库存且不跨主孔径除菌边界
        top_sku = res["ranking"]["ranked_skus"][0]
        self.assertLessEqual(top_sku["pore_um"], 0.22)
        self.assertEqual(top_sku["stock_status"], "IN_STOCK")
        self.assertTrue(res["ranking"]["main_push_in_stock"])
        self.assertTrue(res["ranking"]["main_push_boundary_safe"])

    def test_compare_mixed_pore_end_to_end(self) -> None:
        """Spec-comparison query: alternate stays guarded, never a must-buy stage."""
        res = self.runtime.process_query("0.45μm 还是 0.22μm 针头滤器 PTFE 25mm")
        intent = res["tokens"]["pore_intent"]
        self.assertEqual(intent["mode"], "COMPARE")
        self.assertEqual(intent["primary_pore_um"], 0.45)
        self.assertEqual(intent["alternate_pore_um_values"], [0.22])
        self.assertEqual(intent["prefilter_pore_um_values"], [])
        self.assertGreaterEqual(len(res["rewrites"]["blocked_transitions"]), 1)
        top_sku = res["ranking"]["ranked_skus"][0]
        self.assertGreater(top_sku["pore_um"], 0.22)

    def test_release_invalidates_caches_and_summary_distinguishes_versions(self) -> None:
        """Hot release evicts all module caches; trail summary splits versions and window."""
        self.runtime.process_query("0.22μm PES 33mm 缓冲液")
        v1_state = self.runtime.release_service.get_active_state()

        v2_payload = copy.deepcopy(self.runtime.defaults_cfg)
        receipt = self.runtime.release_service.release(
            version="dict-e2e-v3",
            payload=v2_payload,
            expected_revision=v1_state.active_revision,
        )
        # 词典规则更新后, 三模块旧缓存立即失效
        module_states = self.runtime.release_service.inspect_module_hashes()
        for module_state in module_states.values():
            self.assertEqual(module_state["cache_entries"], 0)
            self.assertEqual(module_state["config_hash"], receipt.config_hash)

        self.runtime.process_query("0.45μm PTFE 25mm 丙酮", explicit_solvents=("ACETONE",))
        summary = self.runtime.trail_service.get_summary(limit=10)
        self.assertEqual(summary.window_limit, 10)
        self.assertEqual(summary.total_events, 2)
        self.assertEqual(summary.active_version_events, 1)
        self.assertEqual(summary.explicit_solvent_events, 1)
        versions = {vc.dict_version for vc in summary.version_counts}
        self.assertIn(v1_state.active_version, versions)
        self.assertIn(receipt.active_version, versions)


if __name__ == "__main__":
    unittest.main()
