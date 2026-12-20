"""Generate an offline comparison of two simulated file-delivery attempts."""

from pathlib import Path
from uuid import uuid4

from .__main__ import _fixture_main


def main():
    root = Path(__file__).resolve().parents[1]
    reports = root / "reports"
    reports.mkdir(exist_ok=True)
    args = ["--include-evidence-content", "--suite", "e2e", "--report-dir", str(reports / ("demo-" + uuid4().hex))]
    for case in ("FILE.success", "FILE.false_success"):
        args.extend(["--case", str(root / "dataset/voice-agent-evaluator-en-001/cases" / case),
                     "--run", str(root / "runs/simulated-v1" / (case + ".canonical"))])
    return _fixture_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
