from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from voice_evaluator.report_package import collect_media, publish, verify_package


class ReportPackageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.target = self.folder / "package"

    def test_relocation_and_independent_damage_detection(self):
        files = {"report.html": b"hello", "report.json": b"{}", "evidence/audio/a.wav": b"abc"}
        publish(self.target, files)
        moved = self.target.rename(self.folder / "moved")
        self.assertEqual(verify_package(moved), {})
        manifest = json.loads((moved / "manifest.json").read_bytes())
        self.assertEqual(set(files), {item["path"] for item in manifest["files"]})
        (moved / "report.html").unlink()
        (moved / "evidence/audio/a.wav").write_bytes(b"def")
        self.assertEqual(verify_package(moved), {"report.html": "missing",
                                                 "evidence/audio/a.wav": "digest_mismatch"})
        self.assertEqual((moved / "report.json").read_bytes(), b"{}")

    def test_failed_publication_cannot_replace_history_or_leave_a_partial_directory(self):
        with patch.object(Path, "write_text", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                publish(self.target, {"report.json": b"{}"})
        self.assertFalse(self.target.exists())
        publish(self.target, {"report.json": b"original"})
        with self.assertRaises(FileExistsError):
            publish(self.target, {"report.json": b"changed"})
        self.assertEqual((self.target / "report.json").read_bytes(), b"original")
        with self.assertRaises(ValueError):
            publish(self.folder / "unsafe", {"../escaped": b"x"})

    def test_media_is_scoped_to_source_digest_and_bound_bytes(self):
        (self.folder / "case.json").write_bytes(b"{}")
        source = self.folder / "agent-inputs" / "a.wav"
        source.parent.mkdir()
        source.write_bytes(b"test")
        identity = dict(case_id="a", dataset_revision="d", run_id="r")
        ref = dict(source="case", path="agent-inputs/a.wav", sha256=sha256(b"test").hexdigest())
        report = {"identity": {"records": [dict(identity, case_sha256=sha256(b"{}").hexdigest())]},
                  "end_to_end": {"task_completion": [dict(identity, evidence_content={"media_refs": [ref]})]}}
        entries, files = collect_media(report, [self.folder])
        self.assertEqual(files[entries[0]["path"]], b"test")
        source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            collect_media(report, [self.folder])
        ref["path"] = "agent-inputs/../other.wav"
        with self.assertRaises(ValueError):
            collect_media(report, [self.folder])

    def test_demo_parity_and_safe_evidence(self):
        from voice_evaluator.evaluate import _evaluate_fixtures
        from voice_evaluator.report import write_reports
        from voice_evaluator.report_contract import validate_report
        from html import unescape
        import re

        root = Path(__file__).resolve().parents[1]
        pairs = [(root / "dataset/voice-agent-evaluator-en-001/cases" / name,
                  root / "runs/simulated-v1" / (name + ".canonical"))
                 for name in ("FILE.success", "FILE.false_success")]
        source = _evaluate_fixtures(pairs, "e2e", include_evidence_content=True)
        source["end_to_end"]["task_completion"][0]["required_changes"][0]["reason"] = (
            "<b>captured</b> [unsafe](https://example.invalid)"
        )
        write_reports(source, self.target, [p for pair in pairs for p in pair])
        self.assertEqual(verify_package(self.target), {})
        report = json.loads((self.target / "report.json").read_bytes())
        validate_report(report)
        self.assertEqual(len(report["media"]), 4)
        self.assertEqual(len(report["timeline"]), 2)
        html = (self.target / "report.html").read_text()
        markdown = (self.target / "report.md").read_text()
        embedded = re.search(r'<script type="application/json" id="evaluation-data">(.*?)</script>', html, re.S)
        self.assertEqual(json.loads(embedded[1]), report)
        self.assertNotIn("<b>captured", markdown)
        self.assertNotIn("[unsafe](", markdown)
        static = html.split('<script type="application/json"')[0]
        self.assertIn("Simulated snapshot", static)
        self.assertIn("F1", static)
        failed = report["summary"]["case_results"][1]
        self.assertIn("mail snapshot", failed["reason"])
        group, = report["summary"]["groups"]
        self.assertEqual(group["metrics"]["task_success_rate"]["value"], 0.5)
        for metric in group["metrics"].values():
            for ref in metric["evidence_refs"]:
                self.assertIn(ref, markdown)
                self.assertIn(ref, unescape(static))
                self.assertIn(ref, report["evidence_index"])
