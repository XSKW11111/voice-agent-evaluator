import argparse
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import sys
from typing import Optional
from uuid import uuid4

from .evaluate import _evaluate_benchmark
from .openai_adapter import OpenAIJudge, OpenRouterJudge
from .records import IDENTITY_FIELDS, benchmark_run_exclusion, confined, is_text, parse_json
from .report import write_reports
from .report_contract import validate_batch
from .run_log import RunLog


ROOT = Path(__file__).resolve().parents[1]
DATASET_ROOT = ROOT / "dataset"
TEST_CASES_ROOT = ROOT / "tests/cases"
RUNS_ROOT = ROOT / "runs"
REPORTS_ROOT = ROOT / "reports"
BENCHMARK = "voice_agent_evaluator_benchmark"


def collect_browser_address(case_dir, batch_id, emit_event):
    from .browser_address_live import collect

    return collect(case_dir, batch_id, emit_event)


RUNNERS = {
    ("voice-agent-evaluator-benchmark-browser-en-001", "BROWSER-ADDRESS-01", 1): collect_browser_address,
}
JUDGES = {"openai": OpenAIJudge, "openrouter": OpenRouterJudge}


@dataclass(frozen=True)
class Case:
    dataset_revision: str
    case_id: str
    case_revision: int
    case_dir: Optional[Path]
    assets_ready: bool

    @property
    def key(self):
        return self.dataset_revision, self.case_id, self.case_revision

    @property
    def identity(self):
        return {field: getattr(self, field) for field in IDENTITY_FIELDS}


def _read_object(path):
    result = parse_json(path.read_bytes())
    if not isinstance(result, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return result


def _catalog_rows(dataset_dir):
    path = confined(dataset_dir, "case-specifications.json")
    catalog = _read_object(path)
    if (catalog.get("format_revision") != 2 or catalog.get("dataset_revision") != dataset_dir.name
            or not isinstance(catalog.get("cases"), dict)):
        raise ValueError(f"Invalid benchmark catalog {path}")
    return catalog["cases"]


def _load_case(dataset_dir, case_id, row):
    dataset = dataset_dir.name
    revision = row["case_revision"]
    if (row["dataset_revision"] != dataset or row["case_id"] != case_id
            or row["collection_purpose"] != BENCHMARK
            or type(revision) is not int or revision < 1
            or row["fixture_status"] not in ("materialized", "catalog_only")):
        raise ValueError(f"Invalid benchmark identity for {case_id!r} in {dataset}")
    input_spec = row["input"]
    case_ref = input_spec["case_record_ref"]
    materialized = row["fixture_status"] == "materialized"
    if case_ref is None and not materialized:
        return Case(dataset, case_id, revision, None, False)
    expected_ref = PurePosixPath("cases", case_id, "case.json")
    if len(expected_ref.parts) != 3 or expected_ref.as_posix() != case_ref:
        raise ValueError(f"Invalid case record reference for {case_id!r} in {dataset}")
    case_file = confined(dataset_dir, case_ref)
    if case_file != dataset_dir / case_ref:
        raise ValueError(f"Case record must be stored at {dataset_dir / case_ref}")

    case_dir = None
    if case_file.is_file():
        case = _read_object(case_file)
        if (type(case.get("schema_revision")) is not int or case["schema_revision"] != 2
                or case.get("collection_purpose") != BENCHMARK
                or case.get("dataset_revision") != dataset or case.get("case_id") != case_id
                or type(case.get("case_revision")) is not int or case["case_revision"] != revision):
            raise ValueError(f"Case record identity mismatch in {case_file}")
        case_dir = case_file.parent

    assets = []
    for turn in input_spec["turns"]:
        assets.append(turn["asset_ref"])
        if turn.get("context_ref") is not None:
            assets.append(turn["context_ref"])
    asset_paths = [confined(dataset_dir, ref) for ref in assets if ref is not None]
    if any(not path.is_relative_to(case_file.parent) for path in asset_paths):
        raise ValueError(f"Turn asset resolves outside the case directory for {case_id!r} in {dataset}")
    assets_ready = (materialized and case_dir is not None and bool(assets)
                    and len(asset_paths) == len(assets) and all(path.is_file() for path in asset_paths))
    return Case(dataset, case_id, revision, case_dir, assets_ready)


def _spoken_cases():
    root = DATASET_ROOT.resolve()
    cases = []
    for path in sorted(root.glob("*/case-specifications.json")):
        dataset_dir = confined(root, path.parent.name)
        if dataset_dir != path.parent:
            raise ValueError(f"Catalog directory must be stored at {path.parent}")
        for case_id, row in _catalog_rows(dataset_dir).items():
            if row["collection_purpose"] == BENCHMARK and any(
                turn["modality"] == "voice" for turn in row["input"]["turns"]
            ):
                cases.append(_load_case(dataset_dir, case_id, row))
    if not cases:
        raise ValueError(f"No spoken benchmark cases found in {root}")
    return sorted(cases, key=lambda case: (case.case_id, case.dataset_revision, case.case_revision))


def _named_case(filename):
    if not is_text(filename) or filename in (".", "..") or "/" in filename or "\\" in filename:
        raise ValueError("Provide one exact test filename from tests/cases")
    root = TEST_CASES_ROOT.resolve()
    matches = sorted(path for path in root.rglob("*") if path.name == filename and not path.is_dir())
    if len(matches) > 1:
        listings = ", ".join(path.relative_to(root).as_posix() for path in matches)
        raise ValueError(f"Ambiguous test filename {filename!r}: {listings}")
    if not matches:
        raise ValueError(f"No test file named {filename!r} under {root}")
    entry = _read_object(confined(root, matches[0].relative_to(root).as_posix()))
    if set(entry) != {"case_file"} or not is_text(entry["case_file"]):
        raise ValueError(f"Invalid test entry {matches[0]}: expected one case_file reference")
    ref = entry["case_file"]
    path = PurePosixPath(ref)
    if len(path.parts) != 4 or path.parts[1] != "cases" or path.name != "case.json":
        raise ValueError(f"Invalid benchmark case_file reference in {matches[0]}")
    dataset_root = DATASET_ROOT.resolve()
    target = confined(dataset_root, ref)
    dataset_dir = dataset_root / path.parts[0]
    if target != dataset_root / path:
        raise ValueError(f"Benchmark case_file must be stored at {dataset_root / path}")
    case_id = path.parts[2]
    row = _catalog_rows(dataset_dir).get(case_id)
    if row is None or row["input"]["case_record_ref"] != path.relative_to(path.parts[0]).as_posix():
        raise ValueError(f"Test entry {matches[0]} must point to a cataloged benchmark case record")
    return _load_case(dataset_dir, case_id, row)


def emit(event, **details):
    print(json.dumps({**details, "schema_revision": 1, "event": event}, allow_nan=False), flush=True)


def _setup(upgrade=False):
    runtime = "codex-desktop"

    def emit_setup(event, **details):
        emit(event, **{**details, "runtime": runtime})

    try:
        from .browser_address_live import setup

        result = setup(emit_setup, upgrade=True) if upgrade else setup(emit_setup)
        status, reason = result.status, result.reason
    except Exception as error:
        status, reason = "failed", str(error)
        print(f"voice-agent-evaluator setup: {error}", file=sys.stderr)
    emit_setup("setup_result", status=status, reason=reason)
    return 0 if status == "completed" else 1


def _save_batch(path, batch):
    validate_batch(batch)
    pending = path.with_name(".batch.json.tmp")
    try:
        pending.write_text(json.dumps(batch, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def _sealed_run(result, case, batch_id):
    if result.run_id is None and result.run_dir is None and result.status != "completed":
        return {}
    if not is_text(result.run_id) or result.run_dir is None:
        raise ValueError("Runner did not return both a sealed run path and run ID")
    run_dir = result.run_dir.resolve()
    manifest_path = confined(run_dir, "manifest.json")
    if manifest_path != run_dir / "manifest.json":
        raise ValueError(f"Run manifest must be stored at {run_dir / 'manifest.json'}")
    manifest = _read_object(manifest_path)
    exclusion = benchmark_run_exclusion(manifest, case=case.identity)
    if exclusion is not None:
        raise ValueError(exclusion["reason"])
    if manifest.get("sealed") is not True:
        raise ValueError("Runner returned an unsealed attempt")
    if manifest.get("batch_id") != batch_id or manifest.get("run_id") != result.run_id:
        raise ValueError("Sealed attempt does not match the dispatched batch and returned run ID")
    return {"run_id": result.run_id, "run_dir": str(run_dir)}


def _collect_case(case, batch_id, log):
    if not case.assets_ready:
        return {"status": "assets_pending", "reason": "Required benchmark assets are missing"}
    runner = RUNNERS.get(case.key)
    if runner is None:
        return {"status": "runner_pending", "reason": "No runner is registered for this case revision"}

    def emit_case(event, **details):
        if log:
            log.record(event, **details)
        emit(event, **{**details, **case.identity, "batch_id": batch_id})

    emit_case("case_started")
    try:
        result = runner(case.case_dir, batch_id, emit_case)
        if result.status not in ("completed", "blocked", "timed_out", "failed"):
            raise ValueError(f"Runner returned invalid collection status {result.status!r}")
        run = _sealed_run(result, case, batch_id)
        return {"status": result.status, "reason": result.reason, **run}
    except Exception as error:
        print(f"voice-agent-evaluator {case.case_id}: {error}", file=sys.stderr)
        return {"status": "failed", "reason": str(error)}


def _write_batch_report(batch, cases, judge_name):
    validate_batch(batch)
    if len(cases) != len(batch["cases"]) or any(
        any(row.get(field) != value for field, value in case.identity.items())
        for case, row in zip(cases, batch["cases"])
    ):
        raise ValueError("dispatched case selection differs from the batch identities")
    pairs = [
        (case.case_dir, Path(row["run_dir"]) if "run_dir" in row else None)
        for case, row in zip(cases, batch["cases"]) if case.case_dir is not None
    ]
    judge = JUDGES[judge_name]() if judge_name else None
    report = _evaluate_benchmark(pairs, "e2e", judge, include_evidence_content=True, allow_empty=True)
    verdicts = {
        (item["dataset_revision"], item["case_id"], item["run_id"]): item["case_grade"]["category"]
        for item in report["end_to_end"]["task_completion"]
    }
    rows = [dict(row) for row in batch["cases"]]
    for row in rows:
        key = row["dataset_revision"], row["case_id"], row.get("run_id")
        if key in verdicts:
            row["verdict"] = verdicts[key]
    report["live_batch"] = {
        "batch_id": batch["batch_id"], "evaluation_id": batch["evaluation_id"], "cases": rows,
    }
    REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    roots = [path for pair in pairs for path in pair if path is not None]
    output = write_reports(report, REPORTS_ROOT / batch["evaluation_id"], roots)
    return rows, {"html": str(output / "report.html"), "json": str(output / "report.json")}


def _evaluate(cases, judge_name):
    batch_id = "batch-" + uuid4().hex
    batch_dir = RUNS_ROOT / batch_id
    index = batch_dir / "batch.json"
    batch = {
        "schema_revision": 1, "batch_id": batch_id, "evaluation_id": "evaluation-" + uuid4().hex,
        "grading_status": "pending", "report_paths": {},
        "cases": [{**case.identity, "status": "planned", "reason": None} for case in cases],
    }
    try:
        validate_batch(batch)
        batch_dir.mkdir(parents=True, exist_ok=False)
        _save_batch(index, batch)
        emit("eval_started", batch_id=batch_id, selected=len(cases), batch_path=str(index))
        logs = {}
        for position, case in enumerate(cases):
            row = batch["cases"][position]
            if case.assets_ready and case.key in RUNNERS:
                log = RunLog(RUNS_ROOT.parent / "docs/run-logs", case.case_id, batch_id)
                logs[position] = log
                emit("run_log", batch_id=batch_id, case_id=case.case_id, path=str(log.path))
            row.update(_collect_case(case, batch_id, logs.get(position)))
            if position in logs:
                logs[position].record("case_result", **row)
            _save_batch(index, batch)
            emit("case_result", batch_id=batch_id, **row)

        try:
            rows, paths = _write_batch_report(batch, cases, judge_name)
        except Exception as error:
            batch.update(grading_status="failed", grading_error=str(error))
            print(f"voice-agent-evaluator report: {error}", file=sys.stderr)
        else:
            batch.update(grading_status="completed", cases=rows, report_paths=paths)
        _save_batch(index, batch)
        for position, log in logs.items():
            log.finish(batch["cases"][position], batch, index)
    except (OSError, ValueError) as error:
        print(f"voice-agent-evaluator batch: {error}", file=sys.stderr)
        emit("eval_failed", batch_id=batch_id, reason=str(error),
             batch_path=str(index) if index.is_file() else None)
        return 1

    complete = batch["grading_status"] == "completed" and all(
        row["status"] == "completed" for row in batch["cases"]
    )
    emit(
        "eval_summary", batch_id=batch_id, evaluation_id=batch["evaluation_id"], selected=len(cases),
        batch_path=str(index), grading_status=batch["grading_status"], report_paths=batch["report_paths"],
        status="completed" if complete else "incomplete",
    )
    return 0 if complete else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="voice-agent-evaluator", description="Run live Voice Agent Evaluator benchmarks.")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="prepare a benchmark runtime", allow_abbrev=False)
    setup.add_argument("--upgrade-helper", action="store_true", help="replace an outdated Mac helper after review")
    setup.add_argument("runtime", choices=("codex-desktop",))
    evaluation = commands.add_parser("eval", help="collect evidence and generate a report", allow_abbrev=False)
    selection = evaluation.add_mutually_exclusive_group(required=True)
    selection.add_argument("filename", metavar="TEST_FILENAME", nargs="?", help="exact test filename under tests/cases")
    selection.add_argument("--all", action="count", default=0, help="select the spoken benchmark catalog")
    evaluation.add_argument("--judge", choices=tuple(JUDGES), action="append",
                            help="allow a hosted judge to receive evidence")
    args = parser.parse_args(argv)
    if args.command == "setup":
        return _setup(args.upgrade_helper)

    if args.all > 1 or len(args.judge or ()) > 1:
        evaluation.error("Give --all and --judge at most once")
    try:
        cases = _spoken_cases() if args.all else [_named_case(args.filename)]
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        evaluation.error(str(error))
    return _evaluate(cases, args.judge[0] if args.judge else None)
