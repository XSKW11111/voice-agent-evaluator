"""One durable Markdown timeline per dispatched case, including blocked starts."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path


class RunLog:
    def __init__(self, root, case_id, batch_id):
        now = datetime.now(timezone.utc)
        self.path = root / f"{now:%Y%m%dT%H%M%S.%fZ}-{case_id}-{batch_id}.md"
        root.mkdir(parents=True, exist_ok=True)
        with self.path.open("x", encoding="utf-8") as out:
            print(f"# {case_id} · {now.isoformat()}\n\nBatch `{batch_id}`\n", file=out)
            print("## Observations\n", file=out)
        self.error = None
        self.record("launcher", terminal=os.getenv("TERM_PROGRAM"), pid=os.getpid(),
                    parent_pid=os.getppid(), tty=os.ttyname(0) if os.isatty(0) else None)

    def record(self, event, **details):
        when = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        payload = json.dumps(details, ensure_ascii=False, indent=2)
        try:
            with self.path.open("a", encoding="utf-8") as out:
                print(f"### {when} · {event}\n\n    " + payload.replace("\n", "\n    ") + "\n", file=out)
        except OSError as error:
            self.error = error

    def finish(self, row, batch, index):
        def link(label, target):
            return f"[{label}](<{os.path.relpath(target, self.path.parent)}>)"

        links = [link("Batch", index)]
        if row.get("run_dir"):
            links.append(link("Evidence", Path(row["run_dir"]) / "evidence"))
        for fmt, path in batch["report_paths"].items():
            links.append(link(fmt.upper(), path))
        self.record("report", grading_status=batch["grading_status"], error=batch.get("grading_error"),
                    verdict=row.get("verdict"))
        if self.error:
            raise self.error
        with self.path.open("a", encoding="utf-8") as out:
            print("## Result\n", file=out)
            print(f"Run `{row.get('run_id') or 'unmeasured'}` · Collection **{row['status']}** · "
                  f"Verdict **{row.get('verdict') or 'ungraded'}**\n", file=out)
            print(" · ".join(links), file=out)
