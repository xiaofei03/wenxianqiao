#!/usr/bin/env python3
"""Read-only release evidence gate. Does not run, install or publish the app.

All claims originate in trusted test runners/reviewers; this validator detects
missing evidence, drift and integrity errors, not fabricated successful tests.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "desktop/parity/policy.json"
SHA256 = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?")


class GateError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise GateError(message)


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "JSON contains a duplicate key: " + key)
        result[key] = value
    return result


def read_json(path):
    path = Path(path)
    require(path.stat().st_size <= 4 * 1024 * 1024, "JSON exceeds 4 MiB")
    def finite_float(raw):
        value = float(raw)
        require(math.isfinite(value), "Non-finite JSON number")
        return value

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates, parse_float=finite_float,
                      parse_constant=lambda _: (_ for _ in ()).throw(GateError("Non-finite JSON number")))


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def text(value):
    return isinstance(value, str) and bool(value.strip())


def exact_keys(value, expected, where):
    require(isinstance(value, dict), where + ": expected an object")
    require(set(value) == set(expected), where + ": missing or unexpected entries")


def id_list(value, where):
    require(isinstance(value, list) and bool(value), where + ": empty/not a list")
    require(all(text(x) for x in value), where + ": invalid identifier")
    require(len(value) == len(set(value)), where + ": duplicate identifier")


def validate_policy(policy):
    require(isinstance(policy, dict) and type(policy.get("schema_version")) is int and
            policy["schema_version"] == 1, "Unsupported policy")
    exact_keys(policy["platforms"], ("macos", "windows"), "platforms")
    require(policy["platforms"]["macos"]["system"] == "Darwin", "macOS must use Darwin")
    require(policy["platforms"]["windows"]["system"] == "Windows", "Windows must be native")
    require(isinstance(policy["features"], dict) and bool(policy["features"]), "Empty features")
    require(all(text(k) and text(v) for k, v in policy["features"].items()), "Invalid features")
    for key in ("suites", "scenes", "labels", "tokens", "allowed_differences",
                "ui_assertions", "review_assertions"):
        id_list(policy[key], key)
    exact_keys(policy["layouts"], policy["platforms"], "layouts")
    for os_name, rows in policy["layouts"].items():
        id_list(rows, "layouts." + os_name)
    require(isinstance(policy["defaults"], dict) and bool(policy["defaults"]), "Empty defaults")
    require(set(policy["defaults"].values()) <= {"integer", "boolean", "string"}, "Invalid default types")


def same(left, right):
    # JSON type-sensitive: True must not pass as 1.
    dump = lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return dump(left) == dump(right)


def evidence_file(root, ref):
    require(isinstance(ref, dict) and text(ref.get("path")), "Missing evidence file path")
    name = ref["path"]
    rel = PurePosixPath(name)
    require(not rel.is_absolute() and "\\" not in name and ":" not in name and
            all(p not in ("", ".", "..") for p in name.split("/")), "Unsafe evidence path")
    require(SHA256.fullmatch(str(ref.get("sha256", ""))) is not None, "Missing/invalid SHA256")
    base = Path(root).resolve(strict=True)
    current = base
    for part in rel.parts:
        current = current / part
        require(not current.is_symlink(), "Symlink evidence is not accepted")
    path = current.resolve(strict=True)
    require(path.is_relative_to(base) and path.is_file(), "Evidence is outside root/not a file")
    require(path.stat().st_size > 0, "Empty evidence file")
    require(digest(path) == ref["sha256"], "Evidence SHA256 mismatch: " + name)
    return path


def evidence_json(root, ref):
    return read_json(evidence_file(root, ref))


def manifest(root, ref):
    value = evidence_json(root, ref)
    require(isinstance(value, dict) and type(value.get("schema_version")) is int and
            value["schema_version"] == 1, "Invalid manifest")
    files = value.get("files")
    require(isinstance(files, list) and bool(files), "Empty manifest")
    paths = []
    for row in files:
        evidence_file(root, row)
        paths.append(row["path"])
    require(len(paths) == len(set(paths)), "Duplicate manifest path")
    return value


def validate_spec(spec, policy):
    require(isinstance(spec, dict) and type(spec.get("schema_version")) is int and
            spec["schema_version"] == 1, "Invalid product spec")
    exact_keys(spec["defaults"], policy["defaults"], "spec.defaults")
    types = {"integer": int, "boolean": bool, "string": str}
    for key, kind in policy["defaults"].items():
        value = spec["defaults"][key]
        require(type(value) is types[kind], "Unset/invalid default: " + key)
        if kind == "integer":
            require(value > 0, "Non-positive default: " + key)
        if kind == "string":
            require(text(value), "Empty default: " + key)
    require(spec["defaults"]["allow_unverified"] is False, "Upload authority must default off")
    require(spec["defaults"]["max_dois"] == 30, "Batch limit must remain 30")
    require(spec["defaults"]["reward"] <= spec["defaults"]["per_paper_cap"] <= 120, "Invalid paper budget")
    require(spec["defaults"]["destination"] in ("local", "zotero"), "Invalid destination")
    exact_keys(spec["labels"], policy["labels"], "spec.labels")
    require(all(text(x) and re.search(r"[\u4e00-\u9fff]", x) for x in spec["labels"].values()),
            "Required UI labels must contain Chinese")
    exact_keys(spec["tokens"], policy["tokens"], "spec.tokens")
    for key, value in spec["tokens"].items():
        require(value is not None and not isinstance(value, bool) and
                (text(value) or type(value) in (int, float)), "Unset design token: " + key)
    require(same(spec["features"], list(policy["features"])), "Feature contract differs")
    size = spec["minimum_client_size"]
    require(isinstance(size, list) and len(size) == 2 and
            all(type(x) is int and x > 0 for x in size), "Unset minimum client size")


def assert_success(payload, binding, case_id, required=()):
    require(isinstance(payload, dict), case_id + ": malformed evidence")
    require(same(payload.get("binding"), binding), case_id + ": stale/cross-platform evidence")
    require(payload.get("case_id") == case_id and payload.get("status") == "pass",
            case_id + ": not passed")
    assertions = payload.get("assertions")
    require(isinstance(assertions, dict) and bool(assertions), case_id + ": no assertions")
    require(set(required) <= set(assertions), case_id + ": missing required assertions")
    require(all(v is True for v in assertions.values()), case_id + ": failed/non-boolean assertion")


def verify_case(root, row, binding, case_id, required=()):
    require(isinstance(row, dict) and row.get("status") == "pass", case_id + ": pending/failed/skipped")
    payload = evidence_json(root, row.get("evidence"))
    assert_success(payload, binding, case_id, required)
    return payload


def validate_report(report, policy, policy_hash, evidence_root, expected_commit):
    validate_policy(policy)
    require(COMMIT.fullmatch(str(expected_commit)) is not None, "Expected commit must be a full Git SHA")
    require(isinstance(report, dict) and type(report.get("schema_version")) is int and
            report["schema_version"] == 1, "Unsupported report")
    require(report.get("policy_sha256") == policy_hash, "Report uses a different policy")
    release = report["release"]
    exact_keys(release, ("source_commit", "product_version", "engine_version", "protocol_version",
                         "engine_source_sha256"), "release")
    require(release["source_commit"] == expected_commit, "Release commit mismatch")
    for key in ("product_version", "engine_version"):
        require(VERSION.fullmatch(str(release[key])) is not None, "Unset/invalid " + key)
    require(type(release["protocol_version"]) is int and release["protocol_version"] > 0,
            "Unset/invalid protocol version")
    require(SHA256.fullmatch(str(release["engine_source_sha256"])) is not None, "Missing engine manifest hash")
    spec = evidence_json(evidence_root, report["spec"])
    validate_spec(spec, policy)
    manifest(evidence_root, report["fixture_manifest"])
    engine = manifest(evidence_root, report["engine_manifest"])
    require(engine.get("source_commit") == expected_commit, "Stale engine manifest")
    require(report["engine_manifest"]["sha256"] == release["engine_source_sha256"],
            "Engine manifest hash differs from release")
    differences = report["native_differences"]
    require(isinstance(differences, list) and len(differences) == len(set(differences)) and
            set(differences) <= set(policy["allowed_differences"]), "Unapproved native differences")
    require(report.get("unresolved_gaps") == [], "Unresolved parity gaps")
    exact_keys(report["platforms"], policy["platforms"], "report.platforms")
    hashes = {}
    for platform_name, target in policy["platforms"].items():
        row = report["platforms"][platform_name]
        require(isinstance(row, dict), platform_name + ": malformed platform evidence")
        env = row["environment"]
        require(isinstance(env, dict), platform_name + ": malformed environment")
        require(env.get("system") == target["system"] and env.get("architecture") == target["architecture"],
                platform_name + ": wrong native OS/architecture")
        require(env.get("native") is True and text(env.get("os_version")) and text(env.get("runner_id")),
                platform_name + ": no native environment provenance")
        artifact = evidence_file(evidence_root, row["artifact"])
        allowed = (".exe",) if platform_name == "windows" else (".zip", ".dmg", ".pkg")
        require(artifact.suffix.lower() in allowed, platform_name + ": not an installable package")
        if platform_name == "windows":
            with artifact.open("rb") as stream:
                require(stream.read(2) == b"MZ", "Windows artifact has no PE executable header")
        hashes[platform_name] = row["artifact"]["sha256"]
        binding = dict(source_commit=expected_commit, platform=platform_name,
                       artifact_sha256=hashes[platform_name], policy_sha256=policy_hash,
                       spec_sha256=report["spec"]["sha256"], fixture_sha256=report["fixture_manifest"]["sha256"])
        observation = evidence_json(evidence_root, row["runtime_observation"])
        require(isinstance(observation, dict), platform_name + ": malformed runtime observation")
        require(same(observation.get("binding"), binding), platform_name + ": stale runtime observation")
        require(observation.get("installed_artifact") is True, platform_name + ": source-only observation")
        require(same(observation.get("release"), release), platform_name + ": installed versions/engine drift")
        require(same(observation.get("engine_files"), engine["files"]),
                platform_name + ": installed engine file hashes differ")
        require(same(observation.get("spec"), spec), platform_name + ": defaults/labels/design/function drift")
        require(same(observation.get("environment"), env), platform_name + ": runtime environment mismatch")
        required_checks = ["feature." + x for x in policy["features"]] + ["suite." + x for x in policy["suites"]]
        exact_keys(row["checks"], required_checks, platform_name + ".checks")
        for case in required_checks:
            payload = verify_case(evidence_root, row["checks"][case], binding, case)
            if case == "suite.performance_and_soak":
                metrics = payload.get("metrics", {})
                require(isinstance(metrics, dict), case + ": malformed metrics")
                for key in ("filter_p95_ms", "stop_feedback_p95_ms"):
                    value = metrics.get(key)
                    require(type(value) in (int, float) and 0 <= value <= 200, case + ": UI feedback exceeds 200ms")
                require(type(metrics.get("samples")) is int and metrics["samples"] >= 30, case + ": insufficient samples")
                require(type(metrics.get("soak_seconds")) in (int, float) and metrics["soak_seconds"] >= 900,
                        case + ": less than 15 minutes of lifecycle observation")
                require(metrics.get("unexpected_stops") == 0 and type(metrics.get("unexpected_stops")) is int,
                        case + ": unexpected stop")
        scenes = ["scene." + x for x in policy["scenes"]] + ["layout." + x for x in policy["layouts"][platform_name]]
        exact_keys(row["visuals"], scenes, platform_name + ".visuals")
        for case in scenes:
            visual = row["visuals"][case]
            verify_case(evidence_root, visual, binding, case, policy["ui_assertions"])
            screenshot = evidence_file(evidence_root, visual.get("screenshot"))
            with screenshot.open("rb") as stream:
                require(stream.read(8) == b"\x89PNG\r\n\x1a\n", case + ": screenshot must be PNG")
    review_binding = dict(source_commit=expected_commit, policy_sha256=policy_hash,
                          spec_sha256=report["spec"]["sha256"], fixture_sha256=report["fixture_manifest"]["sha256"],
                          artifacts=hashes)
    review = verify_case(evidence_root, report["review"], review_binding,
                         "cross_platform_review", policy["review_assertions"])
    require(text(review.get("reviewer")), "No cross-platform reviewer")
    require(same(review.get("native_differences"), differences), "Review exceptions differ")
    return {"status": "evidence_gate_passed", "source_commit": expected_commit, "artifacts": hashes,
            "notice": "Evidence checked; application tests and trustworthy review are not executed by this tool."}


def ref():
    return {"path": None, "sha256": None}


def pending():
    return {"status": "pending", "evidence": ref()}


def template(policy, policy_hash):
    report = dict(schema_version=1, policy_sha256=policy_hash,
                  release=dict(source_commit=None, product_version=None, engine_version=None,
                               protocol_version=None, engine_source_sha256=None),
                  spec=ref(), fixture_manifest=ref(), engine_manifest=ref(), platforms={},
                  native_differences=[], unresolved_gaps=["First dual-platform alignment has not been verified"],
                  review=pending())
    for platform, target in policy["platforms"].items():
        checks = ["feature." + x for x in policy["features"]] + ["suite." + x for x in policy["suites"]]
        scenes = ["scene." + x for x in policy["scenes"]] + ["layout." + x for x in policy["layouts"][platform]]
        report["platforms"][platform] = {
            "environment": dict(system=target["system"], architecture=target["architecture"],
                                native=False, os_version=None, runner_id=None),
            "artifact": ref(), "runtime_observation": ref(),
            "checks": {case: pending() for case in checks},
            "visuals": {case: dict(**pending(), screenshot=ref()) for case in scenes}}
    spec = dict(schema_version=1, defaults={key: None for key in policy["defaults"]},
                labels={key: None for key in policy["labels"]},
                tokens={key: None for key in policy["tokens"]},
                features=list(policy["features"]), minimum_client_size=None)
    return report, spec


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path, default=POLICY)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-policy", action="store_true")
    mode.add_argument("--init-dir", type=Path, help="Create a NEW private pending-report directory; never overwrite")
    mode.add_argument("--report", type=Path)
    parser.add_argument("--evidence-root", type=Path)
    parser.add_argument("--expected-commit")
    args = parser.parse_args(argv)
    try:
        policy = read_json(args.policy)
        validate_policy(policy)
        policy_hash = digest(args.policy)
        if args.check_policy:
            print("POLICY VALID — this is NOT a dual-platform application acceptance result.")
        elif args.init_dir:
            report, spec = template(policy, policy_hash)
            args.init_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
            for name, data in (("report.json", report), ("product-spec.json", spec)):
                with (args.init_dir / name).open("x", encoding="utf-8", newline="\n") as stream:
                    json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
            print("Created PENDING templates only. No test has passed and nothing may be published.")
        else:
            require(args.evidence_root is not None and args.expected_commit is not None,
                    "--report requires --evidence-root and --expected-commit")
            result = validate_report(read_json(args.report), policy, policy_hash,
                                     args.evidence_root, args.expected_commit)
            print(json.dumps(result, ensure_ascii=False))
        return 0
    except (GateError, OSError, KeyError, TypeError, ValueError) as error:
        print("BLOCKED: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
