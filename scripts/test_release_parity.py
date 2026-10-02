"""Unit tests of evidence validation, NOT Mac/Windows app acceptance.

All artifacts/screens and successful reports below are synthetic fixtures in a
temporary directory. They are intentionally not distributed as release evidence.
"""
from __future__ import annotations

import base64
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import check_release_parity as gate

COMMIT = "a" * 40
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jBbkAAAAASUVORK5CYII=")


class ParityGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wenxianqiao-parity-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.policy = gate.read_json(gate.POLICY)
        self.policy_hash = gate.digest(gate.POLICY)
        self.report, self.spec = gate.template(self.policy, self.policy_hash)
        # Test-only arbitrary values, not a recommended change to app defaults.
        self.spec["defaults"] = {
            k: (False if t == "boolean" else "local" if t == "string" else 1)
            for k, t in self.policy["defaults"].items()
        }
        self.spec["defaults"].update(max_dois=30, reward=10, per_paper_cap=120)
        self.spec["labels"] = {k: "测试文案" for k in self.policy["labels"]}
        self.spec["tokens"] = {k: 8 for k in self.policy["tokens"]}
        self.spec["minimum_client_size"] = [880, 660]
        self.report["spec"] = self.put_json("product-spec.json", self.spec)
        fixture = self.put("fixtures/mock-response.txt", b"synthetic response")
        self.report["fixture_manifest"] = self.put_json("fixtures.json", {"schema_version": 1, "files": [fixture]})
        engine_file = self.put("engine/mock-module.py", b"# synthetic, not application code\n")
        self.engine = {"schema_version": 1, "source_commit": COMMIT, "files": [engine_file]}
        self.report["engine_manifest"] = self.put_json("engine.json", self.engine)
        self.report["release"] = {
            "source_commit": COMMIT, "product_version": "1.0.0", "engine_version": "1.0.0",
            "protocol_version": 1, "engine_source_sha256": self.report["engine_manifest"]["sha256"]
        }
        self.report["unresolved_gaps"] = []
        self.bindings = {}
        for platform, target in self.policy["platforms"].items():
            row = self.report["platforms"][platform]
            row["environment"] = dict(system=target["system"], architecture=target["architecture"],
                                      native=True, os_version="synthetic-test", runner_id="unit-test-only")
            ext = "exe" if platform == "windows" else "zip"
            row["artifact"] = self.put(platform + "/synthetic." + ext, b"MZ-not-a-real-installer")
            binding = dict(source_commit=COMMIT, platform=platform,
                           artifact_sha256=row["artifact"]["sha256"], policy_sha256=self.policy_hash,
                           spec_sha256=self.report["spec"]["sha256"],
                           fixture_sha256=self.report["fixture_manifest"]["sha256"])
            self.bindings[platform] = binding
            row["runtime_observation"] = self.put_json(platform + "/observation.json", {
                "binding": binding, "installed_artifact": True, "release": self.report["release"],
                "spec": self.spec, "environment": row["environment"], "engine_files": self.engine["files"]
            })
            for case in row["checks"]:
                payload = self.payload(binding, case)
                if case == "suite.performance_and_soak":
                    payload["metrics"] = dict(filter_p95_ms=100, stop_feedback_p95_ms=120,
                                              samples=30, soak_seconds=900, unexpected_stops=0)
                row["checks"][case] = dict(status="pass", evidence=self.put_json(platform + "/" + case + ".json", payload))
            for case in row["visuals"]:
                row["visuals"][case] = dict(
                    status="pass", evidence=self.put_json(platform + "/" + case + ".json",
                        self.payload(binding, case, self.policy["ui_assertions"])),
                    screenshot=self.put(platform + "/" + case + ".png", PNG))
        review_binding = dict(source_commit=COMMIT, policy_sha256=self.policy_hash,
                              spec_sha256=self.report["spec"]["sha256"],
                              fixture_sha256=self.report["fixture_manifest"]["sha256"],
                              artifacts={p: row["artifact"]["sha256"] for p, row in self.report["platforms"].items()})
        review = self.payload(review_binding, "cross_platform_review", self.policy["review_assertions"])
        review.update(reviewer="synthetic unit-test reviewer", native_differences=[])
        self.report["review"] = dict(status="pass", evidence=self.put_json("review.json", review))

    def put(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return {"path": name, "sha256": gate.digest(path)}

    def put_json(self, name, data):
        return self.put(name, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def edit(self, ref, update):
        value = gate.read_json(self.root / ref["path"])
        update(value)
        ref.update(self.put_json(ref["path"], value))

    @staticmethod
    def payload(binding, case, assertions=("synthetic_assertion",)):
        return dict(binding=binding, case_id=case, status="pass", assertions={k: True for k in assertions})

    def row(self, platform="windows"):
        return self.report["platforms"][platform]

    def case(self, case="feature.login"):
        return self.row()["checks"][case]

    def validate(self):
        return gate.validate_report(self.report, self.policy, self.policy_hash, self.root, COMMIT)

    def blocked(self):
        with self.assertRaises((gate.GateError, OSError, KeyError, TypeError, ValueError)):
            self.validate()

    def test_complete_synthetic_evidence_passes(self):
        self.assertEqual(self.validate()["status"], "evidence_gate_passed")

    def test_policy_is_valid(self):
        gate.validate_policy(self.policy)

    def test_pending_template_cannot_pass(self):
        self.report, _ = gate.template(self.policy, self.policy_hash)
        self.blocked()

    def test_missing_platform(self):
        del self.report["platforms"]["macos"]
        self.blocked()

    def test_wrong_commit(self):
        self.report["release"]["source_commit"] = "b" * 40
        self.blocked()

    def test_short_expected_commit(self):
        with self.assertRaises(gate.GateError):
            gate.validate_report(self.report, self.policy, self.policy_hash, self.root, "abcdef0")

    def test_wrong_policy(self):
        self.report["policy_sha256"] = "0" * 64
        self.blocked()

    def test_engine_manifest_bound_to_commit(self):
        self.edit(self.report["engine_manifest"], lambda x: x.update(source_commit="b" * 40))
        self.blocked()

    def test_engine_file_tampering(self):
        (self.root / self.engine["files"][0]["path"]).write_bytes(b"changed")
        self.blocked()

    def test_fixture_file_tampering(self):
        (self.root / "fixtures/mock-response.txt").write_bytes(b"changed")
        self.blocked()

    def test_empty_manifest(self):
        self.edit(self.report["fixture_manifest"], lambda x: x.update(files=[]))
        self.blocked()

    def test_duplicate_manifest(self):
        ref = self.report["fixture_manifest"]
        self.edit(ref, lambda x: x["files"].extend(deepcopy(x["files"])))
        self.blocked()

    def test_installed_version_drift(self):
        self.edit(self.row()["runtime_observation"], lambda x: x["release"].update(engine_version="0.0.1"))
        self.blocked()

    def test_installed_engine_hash_drift(self):
        self.edit(self.row()["runtime_observation"], lambda x: x["engine_files"][0].update(sha256="b" * 64))
        self.blocked()

    def test_defaults_labels_tokens_features_and_size_drift(self):
        ref = self.row()["runtime_observation"]
        original = gate.read_json(self.root / ref["path"])
        variants = [
            lambda s: s["defaults"].update(batch_cap=500),
            lambda s: s["labels"].update(start="Start"),
            lambda s: s["tokens"].update(accent="#123456"),
            lambda s: s.update(features=s["features"][:-1]),
            lambda s: s.update(minimum_client_size=[860, 620]),
            lambda s: s["defaults"].update(auto_checkin=0),
        ]
        for index, mutation in enumerate(variants):
            with self.subTest(index=index):
                value = deepcopy(original)
                mutation(value["spec"])
                ref.update(self.put_json(ref["path"], value))
                self.blocked()

    def test_source_only_observation(self):
        self.edit(self.row()["runtime_observation"], lambda x: x.update(installed_artifact=False))
        self.blocked()

    def test_wrong_os_or_non_native_environment(self):
        env = self.row()["environment"]
        for key, value in (("system", "Linux"), ("architecture", "arm64"), ("native", False), ("runner_id", "")):
            with self.subTest(key=key):
                original = env[key]
                env[key] = value
                self.blocked()
                env[key] = original

    def test_missing_feature_suite_or_layout(self):
        for group, key in (("checks", "feature.login"), ("checks", "suite.native_zotero"),
                           ("visuals", "layout.compact-200"), ("visuals", "scene.signed_out")):
            with self.subTest(key=key):
                row = self.row()[group].pop(key)
                self.blocked()
                self.row()[group][key] = row

    def test_status_must_be_pass(self):
        for status in ("pending", "skipped", "failed", None):
            with self.subTest(status=status):
                self.case()["status"] = status
                self.blocked()

    def test_false_string_or_empty_assertions(self):
        for assertions in ({}, {"ran": False}, {"ran": "true"}, {"ran": 1}):
            with self.subTest(assertions=assertions):
                self.edit(self.case()["evidence"], lambda x: x.update(assertions=assertions))
                self.blocked()

    def test_payload_must_itself_pass(self):
        self.edit(self.case()["evidence"], lambda x: x.update(status="failed"))
        self.blocked()

    def test_old_artifact_platform_or_spec_evidence(self):
        ref = self.case()["evidence"]
        for key, value in (("platform", "macos"), ("artifact_sha256", "0" * 64),
                           ("spec_sha256", "0" * 64), ("source_commit", "0" * 40)):
            with self.subTest(key=key):
                self.edit(ref, lambda x: x["binding"].update({key: value}))
                self.blocked()
                self.edit(ref, lambda x: x.update(binding=self.bindings["windows"]))

    def test_cannot_reuse_other_case_evidence(self):
        self.case()["evidence"] = self.case("feature.auto_checkin")["evidence"]
        self.blocked()

    def test_missing_ui_assertion(self):
        self.edit(self.row()["visuals"]["scene.signed_out"]["evidence"],
                  lambda x: x["assertions"].pop("sidebar_without_scroll"))
        self.blocked()

    def test_wrong_screenshot_type(self):
        visual = self.row()["visuals"]["scene.signed_out"]
        visual["screenshot"] = self.put("bad.png", b"not a screenshot")
        self.blocked()

    def test_missing_screenshot(self):
        self.row()["visuals"]["scene.signed_out"]["screenshot"] = None
        self.blocked()

    def test_changed_installer_hash(self):
        ref = self.row()["artifact"]
        (self.root / ref["path"]).write_bytes(b"MZ-other artifact")
        self.blocked()

    def test_not_executable_installer(self):
        self.row()["artifact"] = self.put("windows/invalid.exe", b"source package")
        self.blocked()

    def test_unresolved_gaps(self):
        self.report["unresolved_gaps"] = ["G-01"]
        self.blocked()

    def test_unapproved_native_difference(self):
        self.report["native_differences"] = ["missing_checkin_feature"]
        self.blocked()

    def test_approved_exception_requires_same_review(self):
        self.report["native_differences"] = ["font_rasterization"]
        self.blocked()
        self.edit(self.report["review"]["evidence"],
                  lambda x: x.update(native_differences=["font_rasterization"]))
        self.validate()

    def test_review_required_assertion(self):
        self.edit(self.report["review"]["evidence"], lambda x: x["assertions"].pop("defaults_identical"))
        self.blocked()

    def test_reviewer_required(self):
        self.edit(self.report["review"]["evidence"], lambda x: x.update(reviewer=""))
        self.blocked()

    def test_performance_constraints(self):
        ref = self.case("suite.performance_and_soak")["evidence"]
        original = gate.read_json(self.root / ref["path"])
        for key, value in (("filter_p95_ms", 201), ("stop_feedback_p95_ms", -1),
                           ("samples", 29), ("samples", True), ("soak_seconds", 899),
                           ("unexpected_stops", 1), ("unexpected_stops", False)):
            with self.subTest(key=key, value=value):
                payload = deepcopy(original)
                payload["metrics"][key] = value
                ref.update(self.put_json(ref["path"], payload))
                self.blocked()

    def test_security_and_budget_defaults(self):
        for key, value in (("allow_unverified", True), ("max_dois", 31), ("reward", 121),
                           ("per_paper_cap", 121), ("destination", "anywhere"), ("reward", True)):
            with self.subTest(key=key):
                spec = deepcopy(self.spec)
                spec["defaults"][key] = value
                with self.assertRaises(gate.GateError):
                    gate.validate_spec(spec, self.policy)

    def test_boolean_schema_not_accepted(self):
        self.report["schema_version"] = True
        self.blocked()

    def test_relative_and_utf8_evidence_paths(self):
        ref = self.put("中文 文件夹/观察记录.txt", b"safe")
        self.assertTrue(gate.evidence_file(self.root, ref).is_file())

    def test_path_escape_and_windows_paths(self):
        for name in ("../outside", "/etc/passwd", "C:/test/file", "dir\\file", "dir/../file", "./file", "a//b"):
            with self.subTest(name=name):
                with self.assertRaises(gate.GateError):
                    gate.evidence_file(self.root, {"path": name, "sha256": "0" * 64})

    def test_symlink_rejected(self):
        target = self.root / "target"
        target.write_bytes(b"fixture")
        link = self.root / "linked"
        try:
            link.symlink_to(target)
        except OSError:
            # Windows accounts may lack symlink privilege. This remains a unit
            # test of rejection, not a claim about native filesystem acceptance.
            with patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaises(gate.GateError):
                    gate.evidence_file(self.root, {"path": "target", "sha256": gate.digest(target)})
            return
        with self.assertRaises(gate.GateError):
            gate.evidence_file(self.root, {"path": "linked", "sha256": gate.digest(target)})

    def test_json_duplicate_and_nonfinite_rejected(self):
        for content in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":Infinity}', b'{"x":1e999}'):
            with self.subTest(content=content):
                ref = self.put("invalid.json", content)
                with self.assertRaises(gate.GateError):
                    gate.read_json(self.root / ref["path"])

    def test_empty_file_and_large_json_rejected(self):
        ref = self.put("empty", b"")
        with self.assertRaises(gate.GateError):
            gate.evidence_file(self.root, ref)
        ref = self.put("large.json", b" " * (4 * 1024 * 1024 + 1))
        with self.assertRaises(gate.GateError):
            gate.read_json(self.root / ref["path"])

    def test_cli_init_exclusive_and_pending(self):
        destination = self.root / "new"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(gate.main(["--init-dir", str(destination)]), 0)
            report_path = destination / "report.json"
            original = report_path.read_bytes()
            self.assertEqual(gate.main(["--init-dir", str(destination)]), 1)
            self.assertEqual(report_path.read_bytes(), original)
            self.assertEqual(gate.main(["--report", str(report_path), "--evidence-root", str(destination),
                                       "--expected-commit", COMMIT]), 1)

    def test_cli_malformed_reports_block_without_traceback(self):
        variants = [None, [], {}, {"schema_version": 1},
                    dict(self.report, platforms={"windows": [], "macos": []})]
        for data in variants:
            with self.subTest(data_type=type(data).__name__):
                path = self.root / "malformed.json"
                self.put_json(path.name, data)
                with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                    self.assertEqual(gate.main(["--report", str(path), "--evidence-root", str(self.root),
                                               "--expected-commit", COMMIT]), 1)


if __name__ == "__main__":
    unittest.main()
