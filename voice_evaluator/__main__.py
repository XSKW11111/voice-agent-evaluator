import argparse
import sys
from pathlib import Path, PurePosixPath

from .compare import write_comparison
from .evaluate import SUITES, _evaluate_benchmark, _evaluate_fixtures
from .judge import RecordingJudge, ReplayJudge
from .openai_adapter import OpenAIJudge, OpenRouterJudge
from .records import benchmark_run_exclusion, is_text, parse_json
from .report import permitted_destination, write_reports


def _directories(root, filename, *, benchmark_issues=None):
    known, invalid = {}, []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        local = directory.resolve()
        metadata = (local / filename).resolve()
        if not local.is_relative_to(root) or not metadata.is_relative_to(local):
            raise ValueError("batch pair directory or metadata resolves outside its root")
        try:
            data = parse_json(metadata.read_bytes())
        except (OSError, ValueError):
            data = None
        case_id = data.get("case_id") if isinstance(data, dict) else None
        if benchmark_issues is not None:
            exclusion = benchmark_run_exclusion(data, metadata.relative_to(root).as_posix())
            if exclusion is not None:
                benchmark_issues.append(exclusion)
                continue
        if not is_text(case_id):
            invalid.append(local)
        elif benchmark_issues is not None:
            known.setdefault(case_id, []).append(local)
        elif case_id in known:
            raise ValueError(f"batch metadata contains duplicate case identity {case_id!r}")
        else:
            known[case_id] = local
    return known, invalid


def _inventory_directory(value, base, container, filename):
    if not is_text(value) or "\\" in value:
        return None
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or len(path.parts) < 3:
        return None
    if path.parts[-3] != container or path.parts[-1] != filename:
        return None
    directory = (base / path.parts[-2]).resolve()
    return directory if directory.is_relative_to(base) else None


def _catalog(dataset_root):
    catalog = (dataset_root / "manifest.json").resolve()
    if not catalog.is_relative_to(dataset_root):
        raise ValueError("dataset inventory resolves outside its root")
    try:
        manifest = parse_json(catalog.read_bytes())
    except (OSError, ValueError):
        return {}
    return manifest if isinstance(manifest, dict) else {}


def _inventory_pairs(manifest, case_base, runs_root):
    if not isinstance(manifest, dict) or not isinstance(manifest.get("cases"), list):
        return ()
    result = []
    for row in manifest["cases"]:
        if not isinstance(row, dict) or not is_text(row.get("case_id")):
            continue
        case = _inventory_directory(row.get("case_file"), case_base, "cases", "case.json")
        run_path = row.get("run_manifest")
        path_parts = PurePosixPath(run_path).parts if is_text(run_path) else ()
        if len(path_parts) < 3:
            continue
        run = _inventory_directory(run_path, runs_root, path_parts[-3], "manifest.json")
        if case is not None and run is not None:
            result.append((row["case_id"], case, run))
    return tuple(result)


def _benchmark_pairs(catalog, case_base, runs_root, issues):
    if type(catalog.get("schema_revision")) is not int or catalog["schema_revision"] != 2 or (
        not is_text(catalog.get("dataset_revision"))
    ) or not isinstance(catalog.get("cases"), list) or not catalog["cases"]:
        raise ValueError("benchmark assets are not ready: the schema-2 task inventory is missing or invalid")
    catalog_cases = {}
    for row in catalog["cases"]:
        case_id = row.get("case_id") if isinstance(row, dict) else None
        path = row.get("case_file") if isinstance(row, dict) else None
        case = _inventory_directory(path, case_base, "cases", "case.json")
        if not is_text(case_id) or case_id in catalog_cases or case is None or case in catalog_cases.values():
            raise ValueError("benchmark task inventory contains an invalid or duplicate identity or path")
        if not (case / "case.json").is_file():
            raise ValueError(f"benchmark assets are not ready: missing case metadata for {case_id}")
        metadata = (case / "case.json").resolve()
        if not metadata.is_relative_to(case):
            raise ValueError("benchmark case metadata resolves outside its case directory")
        try:
            actual_case = parse_json(metadata.read_bytes())
        except (OSError, ValueError):
            raise ValueError(f"benchmark assets are not ready: unreadable case metadata for {case_id}") from None
        if not isinstance(actual_case, dict) or (
            actual_case.get("schema_revision") != 2
            or actual_case.get("collection_purpose") != catalog["collection_purpose"]
            or actual_case.get("dataset_revision") != catalog["dataset_revision"]
            or actual_case.get("case_id") != case_id
        ):
            raise ValueError(f"benchmark asset identity does not match the inventory for {case_id}")
        catalog_cases[case_id] = case
    runs, invalid_runs = (
        _directories(runs_root, "manifest.json", benchmark_issues=issues) if runs_root.exists() else ({}, [])
    )
    if invalid_runs or runs.keys() - catalog_cases.keys():
        raise ValueError("run metadata does not match the benchmark inventory unambiguously; use explicit pairs")
    return tuple(
        (case, run) for case_id, case in catalog_cases.items() for run in runs.get(case_id, (None,))
    )


def _dataset_pairs(dataset_root, runs_root, issues, *, fixture):
    dataset_root, runs_root = dataset_root.resolve(), runs_root.resolve()
    case_base = (dataset_root / "cases").resolve()
    if not case_base.is_relative_to(dataset_root):
        raise ValueError("dataset cases directory resolves outside its root")
    catalog = _catalog(dataset_root)
    if not fixture:
        if catalog.get("collection_purpose") != "voice_agent_evaluator_benchmark":
            raise ValueError("live Codex benchmark requires a voice_agent_evaluator_benchmark task inventory")
        return _benchmark_pairs(catalog, case_base, runs_root, issues)
    if not case_base.is_dir():
        raise ValueError("dataset assets are not ready: the cases directory is missing")
    cases, bad_cases = _directories(case_base, "case.json")
    runs, bad_runs = _directories(runs_root, "manifest.json")
    pairs = [(case, runs[case_id]) for case_id, case in cases.items() if case_id in runs]
    remaining_cases = set(cases.values()).union(bad_cases)
    remaining_runs = set(runs.values()).union(bad_runs)
    for case, run in pairs:
        remaining_cases.remove(case)
        remaining_runs.remove(run)
    for case_id, case, run in _inventory_pairs(catalog, case_base, runs_root):
        if case in remaining_cases and run in remaining_runs and (
            case in bad_cases or run in bad_runs
        ) and cases.get(case_id, case) == case and runs.get(case_id, run) == run:
            pairs.append((case, run))
            remaining_cases.remove(case)
            remaining_runs.remove(run)
    if len(remaining_cases) == len(remaining_runs) == 1:
        case, run = next(iter(remaining_cases)), next(iter(remaining_runs))
        if case in bad_cases or run in bad_runs:
            pairs.append((case, run))
            remaining_cases.clear()
            remaining_runs.clear()
    if not pairs or remaining_cases or remaining_runs:
        raise ValueError("dataset and run batch identities do not match unambiguously; supply known --case/--run pairs")
    return tuple(sorted(pairs))

def _main(argv, *, fixture):
    description = "Exercise grading on engineering fixtures." if fixture else (
        "Grade saved live Codex attempts with sealed execution evidence."
    )
    parser = argparse.ArgumentParser(
        description=description,
        epilog=None if fixture else "Use 'python -m voice_evaluator compare --help' to compare saved reports.",
    )
    parser.add_argument("--case", type=Path, action="append", help="case directory, repeat for batches")
    parser.add_argument("--run", type=Path, action="append", help="corresponding run directory")
    parser.add_argument("--dataset", type=Path, help="dataset root containing cases/")
    parser.add_argument("--runs", type=Path, help="run root containing one attempt directory per case")
    parser.add_argument("--suite", choices=SUITES, default="all")
    parser.add_argument("--report-dir", type=Path, required=True, help="new output directory with an existing parent")
    adapters = parser.add_mutually_exclusive_group()
    if fixture:
        adapters.add_argument("--judge-replay", type=Path, help="explicitly simulated adapter response JSON")
    adapters.add_argument("--judge-openai", action="store_true", help="send evidence to OpenAI for transcription and text judging")
    adapters.add_argument("--judge-openrouter", action="store_true",
                          help="send evidence to OpenRouter for Voxtral transcription and DeepSeek text judging")
    parser.add_argument("--openrouter-transcription-model", default=OpenRouterJudge.default_transcription_model)
    parser.add_argument("--openrouter-judge-model", default=OpenRouterJudge.default_judge_model)
    parser.add_argument("--openai-transcription-model", default="gpt-transcribe")
    parser.add_argument("--openai-judge-model", default="gpt-4.1-mini")
    parser.add_argument("--export-judge-requests", action="store_true", help="write projected judge request JSON")
    parser.add_argument("--include-evidence-content", action="store_true",
                        help="include prompt text and cited text artifacts in the HTML and JSON reports")
    args = parser.parse_args(argv)
    try:
        discovery_issues = []
        if args.dataset or args.runs:
            if not args.dataset or not args.runs or args.case or args.run:
                raise ValueError("use --dataset and --runs together, or use matched --case and --run flags")
            pairs = _dataset_pairs(args.dataset, args.runs, discovery_issues, fixture=fixture)
            roots = [args.dataset, args.runs]
        else:
            if not args.case or not args.run or len(args.case) != len(args.run):
                raise ValueError("use one --case flag for each --run flag")
            pairs = tuple(zip(args.case, args.run))
            roots = [path for pair in pairs for path in pair]
        permitted_destination(args.report_dir, roots)
        judge = None
        if args.judge_openai:
            judge = OpenAIJudge(
                transcription_model=args.openai_transcription_model, judge_model=args.openai_judge_model,
            )
        elif args.judge_openrouter:
            judge = OpenRouterJudge(
                transcription_model=args.openrouter_transcription_model,
                judge_model=args.openrouter_judge_model,
            )
        elif fixture and args.judge_replay:
            roots.append(args.judge_replay)
            judge = ReplayJudge(args.judge_replay)
        if args.export_judge_requests:
            judge = RecordingJudge(judge)
        pairs = tuple(pairs)
        evaluate = _evaluate_fixtures if fixture else _evaluate_benchmark
        options = {} if fixture else {"catalog": args.dataset is not None}
        report = evaluate(pairs, args.suite, judge, include_evidence_content=args.include_evidence_content, **options)
        report["evaluation_issues"].extend(discovery_issues)
        if args.dataset and args.include_evidence_content:
            roots.extend(path for pair in pairs for path in pair if path is not None)
        destination = write_reports(
            report, args.report_dir, roots, judge.report() if args.export_judge_requests else None,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f"voice evaluator: {exc}\n")
    print(destination)
    return 0


def _compare_main(argv):
    parser = argparse.ArgumentParser(
        prog="python -m voice_evaluator compare", description="Compare two saved end-to-end Codex benchmark reports.",
    )
    parser.add_argument("--baseline-report", type=Path, required=True)
    parser.add_argument("--candidate-report", type=Path, required=True)
    parser.add_argument("--report-dir", type=Path, required=True, help="new output directory with an existing parent")
    args = parser.parse_args(argv)
    try:
        destination = write_comparison(args.baseline_report, args.candidate_report, args.report_dir)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f"voice evaluator: {exc}\n")
    print(destination)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "compare":
        return _compare_main(argv[1:])
    return _main(argv, fixture=False)


def _fixture_main(argv=None):
    return _main(argv, fixture=True)


if __name__ == "__main__":
    raise SystemExit(main())
