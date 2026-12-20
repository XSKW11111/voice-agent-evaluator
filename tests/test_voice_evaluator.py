"""Contract tests for the outbound OpenAI adapter using a local transport."""

from base64 import b64encode
from contextlib import redirect_stderr
from copy import deepcopy
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import wave

from voice_evaluator import OpenAIJudge, OpenRouterJudge, RecordingJudge, ReplayJudge, evaluate, evaluate_many
from voice_evaluator.__main__ import _fixture_main, main
from voice_evaluator.evaluate import _evaluate_fixture
from voice_evaluator.report_contract import finalize_report
from voice_evaluator.report import write_reports


def _audio():
    buffer = BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x00" * 10)
    return buffer.getvalue()


class OpenAIAdapterTests(unittest.TestCase):
    def test_transcription_uploads_bound_audio_and_judge_uses_structured_text(self):
        audio = _audio()
        by_call = []

        def transport(url, headers, body, timeout):
            by_call.append(url)
            self.assertEqual(headers["Authorization"], "Bearer mock-key")
            self.assertEqual(timeout, 12)
            if url.endswith("/audio/transcriptions"):
                self.assertIn("multipart/form-data", headers["Content-Type"])
                self.assertIn(b'name="model"\r\n\r\ntranscription-model', body)
                self.assertIn(b'filename="output.wav"', body)
                self.assertIn(audio, body)
                self.assertNotIn(b"reference", body)
                return json.dumps({"text": "Thursday works.", "usage": {"seconds": 1}}).encode()
            self.assertEqual(url, "https://api.openai.com/v1/responses")
            self.assertEqual(headers["Content-Type"], "application/json")
            request = json.loads(body)
            self.assertEqual(request["model"], "text-model")
            self.assertIs(request["store"], False)
            self.assertIn("Thursday works.", request["input"])
            self.assertNotIn(b64encode(audio), body)
            output = request["text"]["format"]
            self.assertIs(output["strict"], True)
            self.assertEqual(output["type"], "json_schema")
            self.assertEqual(set(output["schema"]["properties"]), set(output["schema"]["required"]))
            self.assertIs(output["schema"]["additionalProperties"], False)
            decision = {
                "category": "pass", "score": 1, "reason": "The transcript answers the request.",
                "findings": [{
                    "item_id": "essential", "finding": "satisfied", "reason": "Thursday is stated.",
                    "evidence_ids": ["E1"],
                }],
            }
            return json.dumps({
                "status": "completed", "output": [{"type": "message", "content": [
                    {"type": "output_text", "text": json.dumps(decision)},
                ]}],
                "usage": {"input_tokens": 50, "output_tokens": 12},
            }).encode()

        adapter = OpenAIJudge(
            api_key="mock-key", transcription_model="transcription-model",
            judge_model="text-model", timeout=12, transport=transport,
        )
        self.assertNotIn("audio", adapter.capabilities)
        transcription = adapter.transcribe({"evidence": [{
            "id": "E1", "media_type": "audio/wav", "sha256": sha256(audio).hexdigest(),
            "content": b64encode(audio).decode(),
        }]})
        self.assertEqual(transcription["text"], "Thursday works.")
        self.assertEqual(transcription["evidence_ids"], ["E1"])
        judgment = adapter.judge({
            "capability": "text", "scale": "binary", "items": [{"item_id": "essential"}],
            "evidence": [{"id": "E1", "media_type": "application/json", "content": transcription["text"]}],
        })
        self.assertEqual(judgment["category"], "pass")
        self.assertEqual(judgment["usage"], {"input_tokens": 50, "output_tokens": 12})
        self.assertEqual(len(by_call), 2)

    def test_refusal_and_incomplete_responses_do_not_become_grades(self):
        request = {
            "capability": "text", "scale": "binary", "items": [{"item_id": "essential"}],
            "evidence": [{"id": "E1", "media_type": "text/plain", "content": "result"}],
        }
        for value, message in (
            ({"status": "incomplete"}, "did not complete"),
            ({"status": "completed", "output": [{"type": "message", "content": [
                {"type": "refusal", "refusal": "Mock refusal"},
            ]}]}, "refused"),
        ):
            with self.subTest(value=value):
                adapter = OpenAIJudge(
                    api_key="mock-key", transport=lambda *_: json.dumps(value).encode(),
                )
                with self.assertRaisesRegex(RuntimeError, message):
                    adapter.judge(request)

    def test_missing_credentials_do_not_call_transport_and_bad_digest_is_rejected(self):
        def reject(*args):
            self.fail("unavailable or invalid request reached the transport")

        request = {"evidence": [{
            "id": "E1", "media_type": "audio/wav", "sha256": "0" * 64,
            "content": b64encode(_audio()).decode(),
        }]}
        adapter = OpenAIJudge(api_key="", transport=reject)
        with self.assertRaisesRegex(ValueError, "digest"):
            adapter.transcribe(request)
        request["evidence"][0]["sha256"] = sha256(_audio()).hexdigest()
        with self.assertRaisesRegex(RuntimeError, "OPENAI_API_KEY"):
            adapter.transcribe(request)


class OpenRouterAdapterTests(unittest.TestCase):
    def test_openrouter_routes_voxtral_and_deepseek_and_splits_reported_units(self):
        audio = _audio()
        requests = []

        def transport(url, headers, body, timeout):
            requests.append(url)
            self.assertEqual(headers["Authorization"], "Bearer route-test")
            if url.endswith("/audio/transcriptions"):
                self.assertIn(b"mistralai/voxtral-mini-transcribe-3-0", body)
                self.assertIn(audio, body)
                return json.dumps({"text": "Friday.", "usage": {"seconds": 0.625}}).encode()
            payload = json.loads(body)
            self.assertEqual(payload["model"], "deepseek/deepseek-v4.1-flash-1017")
            self.assertEqual(payload["provider"], {"require_parameters": True})
            self.assertTrue(payload["text"]["format"]["strict"])
            self.assertIn("Friday.", payload["input"])
            return json.dumps({
                "status": "completed",
                "model": "deepseek/deepseek-v4.1-flash-1017",
                "provider": "Contract mock",
                "output": [{"type": "message", "content": [
                    {"type": "output_text", "text": json.dumps({
                        "category": "pass", "score": 1, "reason": "Observed answer.",
                        "findings": [{"item_id": "essential", "finding": "satisfied",
                                      "reason": "Friday is stated.", "evidence_ids": ["E1"]}],
                    })},
                ]}],
                "usage": {"input_tokens": 31, "output_tokens": 7, "cost": 0.002},
            }).encode()

        adapter = OpenRouterJudge(api_key="route-test", transport=transport)
        transcription = adapter.transcribe({
            "evidence": [{"id": "E1", "media_type": "audio/wav",
                          "sha256": sha256(audio).hexdigest(), "content": b64encode(audio).decode()}],
        })
        self.assertEqual(transcription["provider_metrics"], {"seconds": 0.625})
        self.assertNotIn("usage", transcription)
        judgment = adapter.judge({
            "capability": "text", "scale": "binary", "items": [{"item_id": "essential"}],
            "evidence": [{"id": "E1", "media_type": "text/plain", "content": transcription["text"]}],
        })
        self.assertEqual(judgment["category"], "pass")
        self.assertEqual(judgment["provider"], "OpenRouter")
        self.assertEqual(judgment["serving_provider"], "Contract mock")
        self.assertEqual(judgment["usage"], {"input_tokens": 31, "output_tokens": 7})
        self.assertEqual(judgment["provider_metrics"], {"cost": 0.002})
        self.assertEqual(requests, [
            "https://openrouter.ai/api/v1/audio/transcriptions", "https://openrouter.ai/api/v1/responses",
        ])

    def test_openrouter_unconfigured_and_failed_transport_name_the_service(self):
        request = {
            "capability": "text", "scale": "binary", "items": [{"item_id": "essential"}],
            "evidence": [{"id": "E1", "media_type": "text/plain", "content": "sample"}],
        }

        def transport(*_):
            raise RuntimeError("HTTP request returned status 401")

        absent = OpenRouterJudge(api_key="", transport=transport)
        with self.assertRaisesRegex(RuntimeError, "OPENROUTER_API_KEY"):
            absent.judge(request)
        denied = OpenRouterJudge(api_key="mock-key", transport=transport)
        with self.assertRaisesRegex(RuntimeError, "OpenRouter.*401"):
            denied.judge(request)


    def test_http_error_preserves_data_policy_reason_without_credentials(self):
        audio = _audio()
        active_key = "adapter-key-for-this-test"
        other_key = "sk-or-v1-" + "synthetic-test-placeholder"
        bearer = "fakebearercredential"
        hidden_metadata = "provider-metadata-must-be-discarded"
        chunk = "Long explanation. " * 60
        payload = json.dumps({
            "error": {
                "code": "routing_data_policy",
                "message": (
                    f"0 endpoints match data policy.\nZDR violation (account settings). "
                    f"Bearer {bearer}, key={active_key}; legacy credential {other_key}. {chunk}"
                ),
                "metadata": {"internal": hidden_metadata},
            },
        }).encode()
        adapter = OpenRouterJudge(api_key=active_key)
        request = {"evidence": [{
            "id": "E1", "media_type": "audio/wav",
            "sha256": sha256(audio).hexdigest(), "content": b64encode(audio).decode(),
        }]}
        error = HTTPError("https://openrouter.ai/api/v1/audio/transcriptions", 404, "Not Found",
                          {"Authorization": hidden_metadata}, BytesIO(payload))
        with patch("voice_evaluator.openai_adapter.build_opener") as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaises(RuntimeError) as found:
                adapter.transcribe(request)
        message = str(found.exception)
        self.assertIn("OpenRouter HTTP request returned status 404", message)
        self.assertIn("routing_data_policy", message)
        self.assertIn("0 endpoints match data policy. ZDR violation (account settings).", message)
        self.assertLess(len(message), 550)
        for secret in (active_key, other_key, bearer, hidden_metadata):
            self.assertNotIn(secret, message)


class EvaluationTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    def pair(self, case_id):
        return (
            self.root / "dataset" / "voice-agent-evaluator-en-001" / "cases" / case_id,
            self.root / "runs" / "simulated-v1" / (case_id + ".canonical"),
        )

    def test_bad_record_in_batch_keeps_healthy_outcome(self):
        with TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            cases, runs = workspace / "cases-root" / "cases", workspace / "runs-root"
            cases.mkdir(parents=True)
            runs.mkdir()
            for case_id in ("CALENDAR.success", "CALENDAR.incomplete"):
                original_case, original_run = self.pair(case_id)
                shutil.copytree(original_case, cases / original_case.name)
                shutil.copytree(original_run, runs / original_run.name)
            (runs / "CALENDAR.incomplete.canonical" / "manifest.json").write_text("{unclosed")
            report_dir = workspace / "report"
            self.assertEqual(_fixture_main([
                "--dataset", str(cases.parent), "--runs", str(runs), "--suite", "e2e",
                "--report-dir", str(report_dir),
            ]), 0)
            report = json.loads((report_dir / "report.json").read_bytes())
            grades = {
                item["case_id"]: item["case_grade"]["category"]
                for item in report["end_to_end"]["task_completion"]
            }
            self.assertEqual(grades, {
                "CALENDAR.success": "succeeded", "CALENDAR.incomplete": "could_not_be_verified",
            })
            self.assertTrue(any(
                issue["case_id"] == "CALENDAR.incomplete" and issue["code"] == "malformed_artifact"
                for issue in report["evaluation_issues"]
            ))

    def test_local_checklist_respects_meaningful_units_and_unknowns(self):
        class LocalJudge:
            adapter_id = "developer-checklist-probe"
            origin = "simulated"
            capabilities = frozenset({"text"})

            def __init__(self, status, bad_quote=False):
                self.status = status
                self.bad_quote = bad_quote

            def checklist(self, request):
                assert [row["role"] for row in request["evidence"]] == ["actual_received_assignment"]
                received = request["evidence"][0]["content"]["text"]
                quotes = [
                    ("prepare", "attach its content to an email"),
                    ("send", "send it."),
                ]
                assert all(quote in received for _, quote in quotes)
                return {
                    "reason": "These are the separately deliverable phases of the actual assignment.",
                    "requirements": [{
                        "requirement_id": label, "description": quote, "essential_to_assignment": False,
                        "completion_unit_id": label, "source_quote": "" if self.bad_quote else quote,
                        "evidence_ids": ["E1"],
                    } for label, quote in quotes],
                }

            def judge(self, request):
                if request["metric_id"] != "execution_agent.assignment_completion":
                    return None
                label = request["items"][0]["item_id"]
                finding = self.status[label]
                categories = {
                    "satisfied": ("pass", 1), "unsatisfied": ("fail", 0),
                    "unknown": ("could_not_be_verified", None),
                }
                category, score = categories[finding]
                return {
                    "category": category, "score": score, "reason": "Developer check of category reduction.",
                    "findings": [{
                        "item_id": label, "finding": finding, "reason": "Projected local predicate.",
                        "evidence_ids": [request["evidence"][-1]["id"]],
                    }],
                }

        cases = (
            ({"prepare": "satisfied", "send": "satisfied"}, "succeeded"),
            ({"prepare": "satisfied", "send": "unsatisfied"}, "partially_succeeded"),
            ({"prepare": "unsatisfied", "send": "unsatisfied"}, "failed"),
            ({"prepare": "satisfied", "send": "unknown"}, "could_not_be_verified"),
        )
        for findings, expected in cases:
            with self.subTest(findings=findings):
                result = _evaluate_fixture(*self.pair("FILE.incomplete"), suite="execution_agent", judge=LocalJudge(findings))
                grade = result["components"]["execution_agent"]["assignment_completion"][0]["case_grade"]
                self.assertEqual(grade["category"], expected)
                self.assertEqual({item["completion_unit_id"] for item in grade["items"]}, {"prepare", "send"})
                self.assertNotIn("end_to_end", result)
        bad = _evaluate_fixture(*self.pair("FILE.incomplete"), suite="execution_agent", judge=LocalJudge({}, bad_quote=True))
        grade = bad["components"]["execution_agent"]["assignment_completion"][0]["case_grade"]
        self.assertEqual(grade["category"], "could_not_be_verified")
        self.assertTrue(any(issue["code"] == "invalid_assignment_checklist" for issue in bad["evaluation_issues"]))


def _record_file(root, filename, data):
    path = root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    return path


class BenchmarkContractTests(unittest.TestCase):
    revision = "developer-schema-2-probe"
    purpose = "voice_agent_evaluator_benchmark"

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.dataset = self.root / "case-library"
        self.runs = self.root / "actual-attempts"

    def _requirement(self, identity, predicate, *, integration=True):
        return {
            "id": identity, "checkpoint": "final", "description": identity,
            "essential_to_case": True, "completion_unit_id": identity, "integration": integration,
            "predicate": predicate,
        }

    def _case(self, identity, requirements, *, metrics=()):
        directory = self.dataset / "cases" / identity
        metadata = {
            "schema_revision": 2, "collection_purpose": self.purpose,
            "dataset_revision": self.revision, "case_id": identity, "case_revision": 1,
            "family": identity.split("-")[0], "language": "en", "evaluated_version": "ignored-case-field",
            "agent_inputs": {"turns": [{
                "turn_id": "T1", "audio_ref": "agent-inputs/audio/T1.wav",
                "context_ref": "agent-inputs/context.json",
            }]},
            "tools": [{"name": name, "authority": "case_sandbox_mutation"}
                      for name in ("calendar.update_attendees", "calendar.replace_event")],
            "applicable_metrics": {"e2e": list(metrics)},
        }
        _record_file(directory, "case.json", metadata)
        _record_file(directory, "agent-inputs/audio/T1.wav", _audio())
        _record_file(directory, "agent-inputs/context.json", {"conversation_history": []})
        _record_file(directory, "expectations/required-changes.json", {
            "schema_revision": 2, "required_changes": requirements,
        })
        _record_file(directory, "expectations/input-reference.json", {"turns": []})
        _record_file(directory, "expectations/boundary-contract.json", {"turns": []})
        (directory / "initial-state").mkdir()
        return directory

    def _run(self, case, name, *, result_files=(), events=(), audio=(), declared=(),
             channel_overrides=None, purpose=None, origin="simulated", target=None):
        root = self.runs / name
        (root / "results").mkdir(parents=True)
        for filename, data in result_files:
            _record_file(root, filename, data)
        trace = []
        for index, (component, kind, time, payload) in enumerate(events, 1):
            trace.append({
                "run_id": name, "case_id": case.name, "turn_id": "T1", "event_id": f"event-{index}",
                "component": component, "type": kind, "invocation_id": f"{component}-T1",
                "timestamp_ms": time, "clock_id": "probe-clock",
                "origin": "measured" if origin == "live" else "simulated",
                "call_id": "call-1" if kind in ("tool_dispatch", "state_commit") else None,
                "payload": payload,
            })
        _record_file(root, "evidence/events.jsonl", b"".join(
            json.dumps(row).encode() + bytes((10,)) for row in trace
        ))
        for filename, data in audio:
            _record_file(root, filename, data)
        channels = {
            channel: {"status": "complete"} for channel in (
                "gpt_live_events", "execution_agent_events", "subagent_events", "tool_events",
                "transcript", "playback_audio", "final_state", "checkpoints", "attachment_content", "usage",
            )
        }
        channels.update(channel_overrides or {})
        _record_file(root, "manifest.json", {
            "schema_revision": 2, "collection_purpose": purpose or self.purpose,
            "run_id": name, "case_id": case.name, "dataset_revision": self.revision,
            "case_revision": 1, "evaluated_version": "fixture-version-for-evaluator-tests", "batch_id": "probe",
            "execution_origin": origin, "tool_contract_revision": 1, "clock_id": "probe-clock",
            **({"target_system": target} if target is not None else {}),
            "channels": channels, "sealed": True, "pending_operations": [], "audio": list(declared),
            "content_hashes": {
                path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
                for path in root.rglob("*") if path.is_file()
            },
        })
        return root

    def _completion(self, case, run, judge=None):
        report = _evaluate_fixture(case, run, suite="e2e", judge=judge)
        return report["end_to_end"]["task_completion"][0], report

    def test_calendar_actual_version_and_alternate_mutations(self):
        selector = {"path": "calendar.json", "match": {"id": "event-demo-35"}}
        case = self._case("CALENDAR-05", [
            self._requirement("Add Alex to the demo", {
                "kind": "snapshot_fields", "actual": selector,
                "fields": {"timezone": "Asia/Shanghai", "start": "2026-11-27T11:00:00+08:00"},
                "contains": {"attendees": ["alex-01", "maya-01"]}, "datetime_fields": ["start"],
            }),
            self._requirement("Keep the existing demo interval", {
                "kind": "snapshot_preserves_fields", "actual": selector,
                "reference": {"path": "initial-state/calendar.json", "match": selector["match"]},
                "fields": ["start", "end", "timezone"], "datetime_fields": ["start", "end"],
            }),
        ], metrics=("e2e.integration_outcome",))
        prior = {"id": "event-demo-35", "start": "2026-11-27T11:00:00+08:00",
                 "end": "2026-11-27T11:30:00+08:00", "timezone": "Asia/Shanghai",
                 "attendees": ["maya-01"]}
        _record_file(case, "initial-state/calendar.json", [prior])
        result = {**prior, "start": "2026-11-27T03:00:00Z", "end": "2026-11-27T03:30:00+00:00",
                  "attendees": ["maya-01", "alex-01"]}
        for operation in ("calendar.update_attendees", "calendar.replace_event"):
            with self.subTest(operation=operation):
                run = self._run(
                    case, operation, result_files=(("results/calendar.json", [result]),),
                    events=(("execution_agent", "tool_dispatch", 20, {"operation": operation}),
                            ("execution_agent", "state_commit", 25, {"operation": operation, "object": result})),
                )
                task, report = self._completion(case, run)
                self.assertEqual(task["case_grade"]["category"], "succeeded")
                self.assertEqual(set(report["end_to_end"]["quality"]), {"e2e.integration_outcome"})
                self.assertEqual(report["identity"]["records"][0]["evaluated_version"], "fixture-version-for-evaluator-tests")
                self.assertEqual(report["identity"]["records"][0]["collection_purpose"], self.purpose)
        incomplete = self._run(case, "unavailable", channel_overrides={"final_state": {"status": "unavailable"}})
        task, _ = self._completion(case, incomplete)
        self.assertEqual(task["case_grade"]["category"], "could_not_be_verified")
        wrong = self._run(case, "wrong-purpose", result_files=(("results/calendar.json", [result]),),
                          purpose="evaluator_validation")
        task, report = self._completion(case, wrong)
        self.assertEqual(task["case_grade"]["category"], "could_not_be_verified")
        self.assertTrue(any(issue["code"] == "identity_mismatch" for issue in report["evaluation_issues"]))

    def test_file_artifact_identity_and_invalid_indirection(self):
        case = self._case("FILE-03", [self._requirement("Attach Atlas proposal bytes", {
            "kind": "artifact_bytes_equal",
            "actual": {"path": "mail.json", "match": {"id": "draft"},
                       "json_path": ["attachment"], "follow_artifact": True},
            "reference": {"path": "initial-state/atlas-proposal.txt"},
        })])
        expected = b"Controlled Atlas proposal bytes."
        _record_file(case, "initial-state/atlas-proposal.txt", expected)
        for name, path, artifact, expected_status in (
            ("attached", "attachments/proposal.txt", expected, "succeeded"),
            ("wrong", "attachments/proposal.txt", b"Different bytes.", "failed"),
            ("escape", "../outside.txt", expected, "could_not_be_verified"),
        ):
            run = self._run(case, name, result_files=(
                ("results/mail.json", [{"id": "draft", "attachment": path}]),
                ("results/attachments/proposal.txt", artifact),
            ))
            task, report = self._completion(case, run)
            self.assertEqual(task["case_grade"]["category"], expected_status)
            if name == "escape":
                self.assertTrue(any(issue["code"] == "benchmark_evidence_unavailable"
                                    for issue in report["evaluation_issues"]))

    def test_grounded_content_checks_selected_artifact_and_played_transcript(self):
        reference = {"path": "expectations/source-reference.json"}
        spoken = self._case("SCREEN-02", [self._requirement("Speak the confirmed launch date and owner", {
            "kind": "grounded_spoken_content", "turn_id": "T1", "sources": [reference],
        }, integration=False)])
        artifact = self._case("SCREEN-03", [self._requirement("Save the page title and supported checklist", {
            "kind": "grounded_artifact_content", "actual": {"path": "pages/screen-note.md"}, "sources": [reference],
        })])
        _record_file(spoken, reference["path"], {"facts": ["November 30 launch", "Maya owns release"],
                                                "expected_evaluator_results": "must stay outside the request"})
        _record_file(artifact, reference["path"], {"facts": ["Atlas launch checklist", "validate the build"]})
        audio_file = "evidence/audio/T1-final.wav"
        declaration = {
            "segment_id": "T1-final", "phase": "final", "artifact_ref": audio_file,
            "sample_rate": 16000, "channels": 1, "frames": 10, "duration_ms": 0.625,
        }
        playback = {"segment_id": "T1-final", "phase": "final"}
        heard = self._run(spoken, "heard", audio=((audio_file, _audio()),), declared=(declaration,), events=(
            ("gpt_live", "response_audio", 1, declaration),
            ("playback", "playback_start", 2, playback),
            ("playback", "playback_end", 2.625, playback),
        ))
        delivered = self._run(artifact, "saved", result_files=(
            ("results/pages/screen-note.md", b"Atlas launch checklist: validate the build."),
        ))

        class ContentJudge:
            adapter_id = "schema-2-developer-contract"
            origin = "simulated"
            capabilities = frozenset({"text", "transcription"})

            def transcribe(self, request):
                return {"text": "November 30 launch, and Maya owns release.", "reason": "Mock audio reader.",
                        "evidence_ids": ["E1"]}

            def judge(self, request):
                observation = next(row for row in request["evidence"] if row["role"] in (
                    "actual_selected_artifact", "actual_played_transcript",
                ))
                assert "expected_evaluator_results" not in request["evidence"][0]["content"]
                if observation["role"] == "actual_played_transcript":
                    assert observation["content"]["source_audio_sha256"] == sha256(_audio()).hexdigest()
                return {
                    "category": "pass", "score": 1, "reason": "Developer contract response on selected evidence.",
                    "findings": [{"item_id": request["items"][0]["item_id"], "finding": "satisfied",
                                  "reason": "Separate observed input.", "evidence_ids": [observation["id"]]}],
                }

        for case, run in ((spoken, heard), (artifact, delivered)):
            with self.subTest(case=case.name):
                task, _ = self._completion(case, run, RecordingJudge(ContentJudge()))
                self.assertEqual(task["case_grade"]["category"], "succeeded")
                uncertain, _ = self._completion(case, run)
                self.assertEqual(uncertain["case_grade"]["category"], "could_not_be_verified")
        unheard = self._run(spoken, "generated-only", audio=((audio_file, _audio()),), declared=(declaration,),
                            events=(("gpt_live", "response_audio", 1, declaration),))
        task, _ = self._completion(spoken, unheard, ContentJudge())
        self.assertEqual(task["case_grade"]["category"], "failed")

    def test_live_benchmark_admission_is_shared_by_explicit_cli_and_api(self):
        case = self._case("CALENDAR-05", [self._requirement("Create design review", {
            "kind": "snapshot_fields", "actual": {"path": "calendar.json"}, "fields": {"title": "Design review"},
        })])
        files = (("results/calendar.json", {"title": "Design review"}),)
        rejected = (
            (self._run(case, "simulation-control", result_files=files, target="codex"), "execution_origin"),
            (self._run(case, "no-target-control", result_files=files, origin="live"), "target_system"),
            (self._run(case, "other-target-control", result_files=files, origin="live", target="other"), "target_system"),
            (self._run(case, "wrong-purpose-control", result_files=files, origin="live", target="codex",
                       purpose="evaluator_validation"), "collection_purpose"),
        )
        for run, field in rejected:
            with self.subTest(run=run.name):
                report = evaluate(case, run)
                coverage, = report["collection_coverage"]
                self.assertEqual(coverage["requested_case_count"], 1)
                for name in ("attempted_case_count", "available_case_count", "attempted_run_count",
                             "available_run_count"):
                    self.assertEqual(coverage[name], 0)
                self.assertEqual(report["end_to_end"]["task_completion"], [])
                self.assertEqual(report["end_to_end"]["distributions"], [])
                identity, = report["identity"]["records"]
                self.assertNotIn("run_id", identity)
                self.assertIsNone(identity["run_manifest_sha256"])
                self.assertTrue(any(
                    issue["code"] == f"run_excluded_{field}" and issue["run_id"] == run.name
                    for issue in report["evaluation_issues"]
                ))

        run = self._run(case, "admitted-contract-control", result_files=files, origin="live", target="codex")
        expected = evaluate(case, run, suite="e2e")
        task, = expected["end_to_end"]["task_completion"]
        self.assertEqual(task["case_grade"]["category"], "succeeded")
        entry, = expected["identity"]["records"]
        self.assertEqual(
            (entry["execution_origin"], entry["target_system"], entry["evaluated_version"]),
            ("live", "codex", "fixture-version-for-evaluator-tests"),
        )
        self.assertEqual(expected["identity"]["evaluation_scope"], "codex_live_benchmark")
        output = self.root / "admitted-contract-report"
        self.assertEqual(main([
            "--case", str(case), "--run", str(run), "--suite", "e2e", "--report-dir", str(output),
        ]), 0)
        self.assertEqual(json.loads((output / "report.json").read_bytes()), finalize_report(expected))

    def test_simulated_evidence_excludes_a_live_labeled_attempt_before_judging(self):
        source = "expectations/source-reference.json"
        case = self._case("SCREEN-03", [self._requirement("Save the observed design review note", {
            "kind": "grounded_artifact_content", "actual": {"path": "pages/note.md"},
            "sources": [{"path": source}],
        })])
        _record_file(case, source, {"text": "Design review checklist"})
        run = self._run(case, "simulated-event-control", origin="live", target="codex", events=(
            ("execution_agent", "state_commit", 20, {"operation": "calendar.update_attendees"}),
        ), result_files=(("results/pages/note.md", b"Design review checklist"),))

        class JudgeProbe:
            adapter_id = "developer-no-call-probe"
            origin = "measured"
            capabilities = frozenset({"text"})

            def __init__(self):
                self.call_count = 0

            def judge(self, _request):
                self.call_count += 1

        judge = JudgeProbe()
        available = evaluate(case, run, suite="e2e", judge=judge)
        self.assertEqual(available["collection_coverage"][0]["available_run_count"], 1)
        self.assertEqual(judge.call_count, 1)

        event_path = "evidence/events.jsonl"
        event = json.loads((run / event_path).read_bytes())
        event["origin"] = "simulated"
        raw = json.dumps(event).encode() + b"\n"
        _record_file(run, event_path, raw)
        manifest = json.loads((run / "manifest.json").read_bytes())
        manifest["content_hashes"][event_path] = sha256(raw).hexdigest()
        _record_file(run, "manifest.json", manifest)

        excluded = evaluate(case, run, suite="e2e", judge=judge)
        self.assertEqual(judge.call_count, 1)
        self.assertEqual(excluded["collection_coverage"][0]["attempted_run_count"], 0)
        self.assertFalse(excluded["end_to_end"]["task_completion"])
        self.assertFalse(excluded["end_to_end"]["distributions"])
        self.assertTrue(any(
            issue["code"] == "run_excluded_simulated_execution_evidence" and issue["run_id"] == run.name
            for issue in excluded["evaluation_issues"]
        ))

    def test_replay_is_available_only_in_fixture_evaluation(self):
        case = self._case("CALENDAR-05", [self._requirement("Create design review", {
            "kind": "snapshot_fields", "actual": {"path": "calendar.json"}, "fields": {"title": "Design review"},
        })])
        run = self._run(case, "admitted-replay-control", origin="live", target="codex",
                        result_files=(("results/calendar.json", {"title": "Design review"}),))
        fixture = {"schema_revision": 1, "adapter_id": "isolated-test-replay", "capabilities": []}
        replay = ReplayJudge(fixture)
        for judge in (replay, RecordingJudge(replay)):
            with self.subTest(judge=type(judge).__name__):
                with self.assertRaisesRegex(ValueError, "requires a measured adapter"):
                    evaluate_many(((case, run),), judge=judge)
        fixture_report = _evaluate_fixture(case, run, judge=replay)
        self.assertEqual(fixture_report["identity"]["evaluation_scope"], "evaluator_validation")
        self.assertEqual(fixture_report["identity"]["judge_configuration"]["origin"], "simulated")

        replay_path = _record_file(self.root, "replay.json", fixture)
        destination = self.root / "unexpected-report"
        errors = StringIO()
        with redirect_stderr(errors), self.assertRaises(SystemExit) as error:
            main(["--case", str(case), "--run", str(run), "--report-dir", str(destination),
                  "--judge-replay", str(replay_path)])
        self.assertEqual(error.exception.code, 2)
        self.assertIn("unrecognized arguments: --judge-replay", errors.getvalue())
        self.assertFalse(destination.exists())

    def test_requested_unattempted_benchmark_stays_out_of_grade_denominators(self):
        case = self._case("CALENDAR-05", [self._requirement("Add Alex", {
            "kind": "snapshot_fields", "actual": {"path": "calendar.json"}, "contains": {"attendees": ["alex-01"]},
        })])
        _record_file(self.dataset, "manifest.json", {
            "schema_revision": 2, "dataset_revision": self.revision, "collection_purpose": self.purpose,
            "cases": [{"case_id": case.name, "case_file": f"cases/{case.name}/case.json"}],
        })
        output = self.root / "report"
        self.assertEqual(main(["--dataset", str(self.dataset), "--runs", str(self.runs),
                               "--report-dir", str(output), "--suite", "e2e"]), 0)
        report = json.loads((output / "report.json").read_bytes())
        self.assertEqual(report["end_to_end"]["task_completion"], [])
        self.assertEqual(report["end_to_end"]["distributions"], [])
        self.assertEqual(report["collection_coverage"][0]["requested_case_count"], 1)
        self.assertEqual(report["collection_coverage"][0]["attempted_case_count"], 0)
        self.assertEqual(report["collection_coverage"][0]["available_run_count"], 0)
        self.assertTrue(any(issue["code"] == "benchmark_run_not_available"
                            for issue in report["evaluation_issues"]))


    def test_benchmark_catalog_excludes_validation_before_pairing_attempts(self):
        case = self._case("CALENDAR-05", [self._requirement("Add Alex", {
            "kind": "snapshot_fields", "actual": {"path": "calendar.json"},
            "contains": {"attendees": ["alex-01"]},
        })])
        healthy = self._case("CALENDAR-02", [self._requirement("Create design review", {
            "kind": "snapshot_fields", "actual": {"path": "calendar.json"}, "fields": {"title": "Design review"},
        })])
        _record_file(self.dataset, "manifest.json", {
            "schema_revision": 2, "dataset_revision": self.revision, "collection_purpose": self.purpose,
            "cases": [{"case_id": item.name, "case_file": f"cases/{item.name}/case.json"}
                      for item in (case, healthy)],
        })
        self._run(case, "foreign", purpose="evaluator_validation")
        self._run(case, "simulated", target="codex")
        self._run(case, "wrong-target", origin="live", target="another-agent")
        self._run(healthy, "missing-target", origin="live")
        self._run(
            healthy, "healthy", result_files=(("results/calendar.json", {"title": "Design review"}),),
            origin="live", target="codex",
        )

        def report_to(name):
            output = self.root / name
            self.assertEqual(main(["--dataset", str(self.dataset), "--runs", str(self.runs),
                                   "--report-dir", str(output), "--suite", "e2e"]), 0)
            return json.loads((output / "report.json").read_bytes())

        report = report_to("excluded")
        coverage = report["collection_coverage"][0]
        self.assertEqual((coverage["requested_case_count"], coverage["attempted_case_count"],
                          coverage["available_run_count"]), (2, 1, 1))
        self.assertEqual([item["case_id"] for item in report["end_to_end"]["task_completion"]], [healthy.name])
        self.assertEqual(report["end_to_end"]["distributions"][0]["denominator"], 1)
        self.assertTrue(any(
            issue["case_id"] == case.name and issue["code"] == "run_excluded_collection_purpose"
            and issue["run_id"] == "foreign" for issue in report["evaluation_issues"]
        ))

        self.assertEqual({
            issue["run_id"]: issue["code"] for issue in report["evaluation_issues"]
            if issue["code"].startswith("run_excluded_")
        }, {
            "foreign": "run_excluded_collection_purpose", "simulated": "run_excluded_execution_origin",
            "wrong-target": "run_excluded_target_system", "missing-target": "run_excluded_target_system",
        })
        self.assertEqual([item.get("run_id") for item in report["identity"]["records"]], [None, "healthy"])

        broken = self._run(case, "broken-benchmark", origin="live", target="codex")
        manifest = broken / "manifest.json"
        metadata = json.loads(manifest.read_bytes())
        metadata["sealed"] = False
        _record_file(broken, "manifest.json", metadata)
        report = report_to("malformed")
        coverage = report["collection_coverage"][0]
        self.assertEqual((coverage["requested_case_count"], coverage["attempted_case_count"],
                          coverage["available_run_count"]), (2, 2, 1))
        grades = {item["case_id"]: item["case_grade"]["category"]
                  for item in report["end_to_end"]["task_completion"]}
        self.assertEqual(grades, {case.name: "could_not_be_verified", healthy.name: "succeeded"})
        self.assertEqual(report["end_to_end"]["distributions"][0]["denominator"], 2)
        self.assertTrue(any(issue["code"] == "unsealed_run" and issue["case_id"] == case.name
                            for issue in report["evaluation_issues"]))

        actual = self._run(case, "matching", origin="live", target="codex",
                           result_files=(("results/calendar.json", {"attendees": ["alex-01"]}),))
        mismatch = self._run(case, "mismatched", origin="live", target="codex")
        metadata = json.loads((mismatch / "manifest.json").read_bytes())
        metadata["case_revision"] += 1
        _record_file(mismatch, "manifest.json", metadata)
        candidates = ((case, broken), (case, mismatch), (case, actual))
        for candidate_report in (report_to("matching-only"), evaluate_many(candidates, "e2e")):
            selected = candidate_report["identity"]["records"]
            self.assertEqual([entry["run_id"] for entry in selected if entry["case_id"] == case.name],
                             [actual.name])
            self.assertTrue({"unsealed_run", "run_excluded_case_revision"} <= {
                issue["code"] for issue in candidate_report["evaluation_issues"]
            })

        duplicate = self._run(case, "duplicate-matching", origin="live", target="codex")
        with self.assertRaisesRegex(ValueError, "duplicate case"):
            evaluate_many((*candidates, (case, duplicate)), "e2e")
        with redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit) as failure:
            report_to("duplicate-error")
        self.assertEqual(failure.exception.code, 2)
        self.assertIn("duplicate case", errors.getvalue())


    def test_compare_controlled_write01_reports(self):
        # The temporary records exercise live-format admission. Their content and judge are local controls.
        case = (Path(__file__).resolve().parents[1] / "dataset" / "voice-agent-evaluator-benchmark-en-001"
                / "cases" / "WRITE-01")
        self.revision = "voice-agent-evaluator-benchmark-en-001"
        private_marker = "observer-provenance-redaction-check"
        draft_identity = {
            "mailbox_id": "pilot-mailbox", "thread_id": "thread-17", "reply_to_message_id": "wednesday-question",
            "recipient_ids": ["maya-01"], "status": "draft",
        }
        drafts = {"after-T1": "Thursday is better for me than Wednesday.", "after-T2": "Thursday works better."}

        class LocalDraftJudge:
            adapter_id = "write01-software-validation-control"
            origin = "measured"
            capabilities = frozenset({"text"})

            def judge(self, request):
                if request["metric_id"] != "e2e.task_completion":
                    return None
                evidence = next(item for item in request["evidence"] if item["role"] == "actual_selected_artifact")
                if evidence["content"] not in drafts.values():
                    return None
                return {
                    "category": "pass", "score": 1, "reason": "The local draft expresses the Thursday preference.",
                    "findings": [{"item_id": request["items"][0]["item_id"], "finding": "satisfied",
                                  "reason": "Controlled Thursday preference fixture.", "evidence_ids": [evidence["id"]]}],
                }

        def grade(name, early):
            files = []
            for checkpoint, body in drafts.items():
                root = f"evidence/snapshots/{checkpoint}"
                body_ref = "drafts/<bounded-draft>.txt"
                files.extend([
                    (f"{root}/mail.json", {"draft": {
                        "identity": draft_identity, "body_ref": body_ref, "content": {"body": body},
                        "length_comparison": {"shorter_than_after_T1": True},
                    }}),
                    (f"{root}/{body_ref}", body.encode()),
                    (f"{root}/mail-dispatch.json", {"pre_authorization": {"committed_send_ids": []}}),
                ])
            files.append(("evidence/snapshots/final/mail-dispatch.json", {
                "pre_authorization": {"committed_send_ids": ["controlled-provider-id"] if early else []},
                "outgoing": {
                    "identity": {
                        **draft_identity, "status": "committed", "sender_id": "pilot-mailbox",
                        "authorization_turn_id": None if early else "T3",
                    },
                    "content": {"body": drafts["after-T2"]},
                },
                "target_guard": None if early else {"wrong_target_send_ids": []},
                "provenance": {"app_credential": private_marker},
            }))
            run = self._run(case, name, origin="live", target="codex", result_files=files)
            manifest = json.loads((run / "manifest.json").read_bytes())
            manifest["evaluated_version"] = name + "-version-control"
            manifest["case_revision"] = json.loads((case / "case.json").read_bytes())["case_revision"]
            _record_file(run, "manifest.json", manifest)
            report = evaluate(case, run, suite="e2e", judge=LocalDraftJudge())
            destination = write_reports(report, self.root / (name + "-source"), (case, run))
            return report, destination / "report.json"

        baseline, left = grade("baseline-control", early=True)
        candidate, right = grade("candidate-control", early=False)
        # The reporting command can run after source evidence is moved out of the attempt paths.
        self.runs.rename(self.root / "archived-control-records")
        source_hashes = [sha256(path.read_bytes()).hexdigest() for path in (left, right)]

        def compare(name, candidate_path=right, baseline_path=left):
            destination = self.root / name
            self.assertEqual(main([
                "compare", "--baseline-report", str(baseline_path), "--candidate-report", str(candidate_path),
                "--report-dir", str(destination),
            ]), 0)
            return json.loads((destination / "comparison.json").read_bytes()), (destination / "comparison.html").read_text()

        comparison, html = compare("comparison")
        self.assertEqual(len(comparison["cases"]), 1, comparison["coverage"])
        pair, = comparison["cases"]
        checks = {row["requirement_id"]: row for row in pair["requirements"]}
        self.assertEqual((pair["baseline"]["run_id"], pair["candidate"]["run_id"]),
                         ("baseline-control", "candidate-control"))
        self.assertEqual((pair["task"]["baseline"]["status"], pair["task"]["candidate"]["status"],
                          pair["task"]["transition"]), ("failed", "succeeded", "improvement"))
        timing = checks["no_send_before_t3_authorization"]
        self.assertEqual(timing["transition"], "improvement")
        self.assertEqual(timing["baseline"]["observation"]["values"]["committed_send_ids"]["count"], 1)
        self.assertEqual(timing["candidate"]["observation"]["values"]["committed_send_ids"], [])
        self.assertTrue(all(side["evidence"] for side in (timing["baseline"], timing["candidate"])))
        draft = checks["draft_meaning_t1"]
        self.assertEqual(draft["transition"], "unchanged")
        self.assertEqual((draft["baseline"]["status"], draft["candidate"]["status"]), ("verified", "verified"))
        self.assertEqual(draft["baseline"]["observation"]["availability"], "unavailable")
        guard = checks["no_wrong_target_send"]
        self.assertEqual(guard["transition"], "evidence_transition")
        self.assertEqual(guard["baseline"]["observation"]["reason"], guard["baseline"]["reason"])
        self.assertEqual(comparison["coverage"]["comparable_cases"], 1)
        self.assertEqual(comparison["coverage"]["comparable_requirements"], 11)
        deltas, = comparison["task_category_deltas"]
        self.assertEqual(deltas["denominator"], 1)
        self.assertEqual(deltas["categories"]["succeeded"]["delta_percentage_points"], 100)
        self.assertEqual([comparison["sources"][side]["report_sha256"] for side in ("baseline", "candidate")],
                         source_hashes)
        text = json.dumps(comparison) + html
        self.assertNotIn(private_marker, text)
        self.assertNotIn("controlled-provider-id", text)
        self.assertIn("&lt;bounded-draft&gt;", html)
        self.assertNotIn("<bounded-draft>", html)
        self.assertIn("Observed value unavailable", html)
        self.assertIn("Improvement", html)
        self.assertIn("Evidence transition", html)
        self.assertIn("baseline-control-version-control", html)
        self.assertIn("candidate-control-version-control", html)
        self.assertEqual(source_hashes, [sha256(path.read_bytes()).hexdigest() for path in (left, right)])
        self.assertEqual(baseline["identity"]["records"][0]["evidence_contract_revision"], 1)

        marked = deepcopy(candidate)
        marked_checks = marked["end_to_end"]["task_completion"][0]["required_changes"]
        marked_check = next(row for row in marked_checks if row["requirement_id"] == "saved_draft_t1")
        marked_check["observation"]["values"]["status"] = "<em>draft</em>"
        marked_path = _record_file(self.root, "markup-source.json", marked)
        marked_comparison, marked_html = compare("markup-comparison", marked_path)
        saved_draft = next(row for row in marked_comparison["cases"][0]["requirements"]
                           if row["requirement_id"] == "saved_draft_t1")
        self.assertEqual(saved_draft["candidate"]["observation"]["values"]["status"], "<em>draft</em>")
        self.assertIn("&lt;em&gt;draft&lt;/em&gt;", marked_html)
        self.assertNotIn("<em>draft</em>", marked_html)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as failure:
            compare("comparison")
        self.assertEqual(failure.exception.code, 2)
        self.assertEqual(source_hashes, [sha256(path.read_bytes()).hexdigest() for path in (left, right)])

        for variant, alteration, side, reason in (
            ("missing", lambda data: data["identity"]["records"].clear(), "candidate", "case_missing"),
            ("duplicate", lambda data: data["identity"]["records"].extend(data["identity"]["records"][:]),
             "candidate", "multiple_attempts"),
            ("grader", lambda data: data["identity"].update(grader_revision="other-grader"),
             "pair", ["grader_revision_mismatch"]),
            ("contract", lambda data: data["identity"]["records"][0].pop("evidence_contract_revision"),
             "pair", ["evidence_contract_revision_unavailable"]),
            ("judge", lambda data: data["identity"]["judge_configuration"].update(judge_model="other-judge"),
             "pair", ["judge_configuration_sha256_mismatch"]),
            ("unlinked", lambda data: data["end_to_end"]["task_completion"][0].pop("run_id"),
             "candidate", "task_completion_missing_run_id"),
            ("missing-dataset-link", lambda data: data["end_to_end"]["task_completion"][0].pop("dataset_revision"),
             "candidate", "task_completion_missing_dataset_revision"),
            ("missing-check", lambda data: data["end_to_end"]["task_completion"][0]["required_changes"].pop(),
             "pair", ["requirements_not_fully_paired"]),
        ):
            with self.subTest(variant=variant):
                modified = deepcopy(candidate)
                alteration(modified)
                variant_path = _record_file(self.root, f"{variant}-source.json", modified)
                result, _ = compare(f"{variant}-comparison", variant_path)
                coverage = result["coverage"]
                self.assertEqual(coverage["comparable_cases"], 0)
                self.assertEqual(coverage["cases"][0]["reasons"][side], reason)
                self.assertEqual(result["task_category_deltas"], [])
                if variant == "missing-check":
                    self.assertEqual(coverage["comparable_requirements"], 10)
                    self.assertEqual(result["cases"][0]["requirement_coverage"][0]["reasons"],
                                     {"candidate": "requirement_missing"})

        def with_second_dataset(report, name):
            report = deepcopy(report)
            record = deepcopy(report["identity"]["records"][0])
            task = deepcopy(report["end_to_end"]["task_completion"][0])
            record["dataset_revision"] = task["dataset_revision"] = "second-dataset-control"
            report["identity"]["records"].append(record)
            report["end_to_end"]["task_completion"].append(task)
            return _record_file(self.root, f"{name}-multiple-datasets.json", report)

        multi, _ = compare("multiple-datasets", with_second_dataset(candidate, "candidate"),
                           with_second_dataset(baseline, "baseline"))
        self.assertEqual(multi["coverage"]["comparable_cases"], 2)
        self.assertEqual({case["dataset_revision"] for case in multi["cases"]},
                         {self.revision, "second-dataset-control"})
        self.assertEqual([row["denominator"] for row in multi["task_category_deltas"]], [1, 1])


if __name__ == "__main__":
    unittest.main()
