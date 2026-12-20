import asyncio
from base64 import b64decode
from io import BytesIO
import sys
import unittest
import wave

from voice_evaluator.codex_realtime import (
    CodexRealtime, CodexRealtimeError, open_codex_realtime,
)

_THREAD = "test-thread"
_PREFIX = "thread/realtime/"


def _wav(data, rate=24_000):
    buffer = BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        target.writeframes(data)
    return buffer.getvalue()


class _LocalTransport:
    def __init__(self, responses):
        self._responses = responses
        self._incoming = asyncio.Queue()
        self.sent = []

    async def send(self, message):
        self.sent.append(message)
        method = message["method"]
        for response in self._responses.get(method, ({"result": {}},) if "id" in message else ()):
            envelope = {**response}
            if "method" not in envelope and "id" not in envelope:
                envelope["id"] = message["id"]
            self._incoming.put_nowait(envelope)

    async def receive(self):
        return await self._incoming.get()


def _notification(method, thread_id=_THREAD, **params):
    return {"method": method, "params": {"threadId": thread_id, **params}}


def _serve(**overrides):
    return _LocalTransport({
        "initialize": ({"result": {"userAgent": "codex-test/0.162.1"}},),
        _PREFIX + "start": (
            _notification(_PREFIX + "started", version="v3", realtimeSessionId="voice-1"),
            {"result": {}},
        ),
        _PREFIX + "stop": ({"result": {}}, _notification(_PREFIX + "closed", reason="requested")),
        **overrides,
    })


class CodexRealtimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_sends_exact_pcm_and_keeps_interleaved_scoped_events(self):
        audio = {"data": "AQI=", "sampleRate": 24_000, "numChannels": 1, "samplesPerChannel": 1}
        turn = {"id": "turn-1", "status": "completed"}
        transport = _serve(**{_PREFIX + "appendAudio": (
            _notification(_PREFIX + "transcript/done", "unrelated", role="user", text="ignore"),
            _notification(_PREFIX + "outputAudio/delta", audio=audio),
            _notification(_PREFIX + "transcript/done", role="assistant", text="observed"),
            _notification("turn/completed", turn=turn),
            {"result": {}},
        )})
        session = CodexRealtime(transport, _THREAD)
        started = await session.start()
        cursor = len(session.observations)
        pcm = bytes(range(250)) * 4
        await session.append_wav(_wav(pcm))
        checkpoint = await session.wait_for(
            lambda event: event.method == "turn/completed", after_index=cursor,
        )
        closed = await session.stop()

        self.assertEqual(transport.sent[0]["params"]["capabilities"], {"experimentalApi": True})
        self.assertEqual(transport.sent[1], {"method": "initialized"})
        self.assertEqual(transport.sent[2]["params"], {
            "threadId": _THREAD, "outputModality": "audio", "transport": {"type": "websocket"},
        })
        chunks = [request["params"]["audio"] for request in transport.sent[3:-1]]
        self.assertEqual([chunk["samplesPerChannel"] for chunk in chunks], [480, 20])
        self.assertTrue(all(chunk["sampleRate"] == 24_000 and chunk["numChannels"] == 1 for chunk in chunks))
        self.assertEqual(b"".join(b64decode(chunk["data"]) for chunk in chunks), pcm)
        self.assertEqual(checkpoint.params["turn"], turn)
        self.assertEqual(closed.params["reason"], "requested")
        self.assertEqual(session.observations[cursor].params["audio"], audio)
        self.assertNotIn("ignore", [event.params.get("text") for event in session.observations])
        self.assertTrue(all(event.thread_id == _THREAD for event in session.observations))
        self.assertTrue(all(event.realtime_session_id == "voice-1" for event in session.observations))
        self.assertEqual(started.server_user_agent, "codex-test/0.162.1")
        self.assertEqual(started.received_at.utcoffset().total_seconds(), 0)
        self.assertLess(started.received_monotonic_ns, closed.received_monotonic_ns)
        self.assertIs(await session.stop(), closed)

    async def test_start_ack_without_started_times_out_and_stops(self):
        transport = _serve(**{_PREFIX + "start": ({"result": {}},)})
        session = CodexRealtime(transport, _THREAD)
        with self.assertRaises(TimeoutError):
            await session.start(timeout=0.02)
        with self.assertRaises(CodexRealtimeError):
            await session.append_wav(_wav(b"\x01\x02"))
        self.assertEqual((await session.stop()).method, _PREFIX + "closed")
        self.assertEqual([request["method"] for request in transport.sent], [
            "initialize", "initialized", _PREFIX + "start", _PREFIX + "stop",
        ])

    async def test_rejected_start_does_not_issue_stop_or_resume(self):
        transport = _serve(**{_PREFIX + "start": ({"error": {"code": -32600}},)})
        session = CodexRealtime(transport, _THREAD)
        with self.assertRaisesRegex(CodexRealtimeError, "-32600"):
            await session.start()
        self.assertIsNone(await session.stop())
        self.assertEqual(len(transport.sent), 3)

    async def test_invalid_wav_does_not_send_audio(self):
        transport = _serve()
        session = CodexRealtime(transport, _THREAD)
        await session.start()
        for data in (_wav(b"\x01\x02", rate=16_000), _wav(b"\x01\x02")[:-1], b"invalid"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                await session.append_wav(data)
        self.assertEqual(len(transport.sent), 3)
        await session.stop()

    async def test_transcript_done_does_not_satisfy_missing_turn_checkpoint(self):
        transport = _serve(**{_PREFIX + "appendAudio": (
            _notification(_PREFIX + "transcript/done", role="assistant", text="observed"),
            {"result": {}},
        )})
        session = CodexRealtime(transport, _THREAD)
        await session.start()
        cursor = len(session.observations)
        await session.append_wav(_wav(b"\x01\x02"))
        with self.assertRaises(TimeoutError):
            await session.wait_for(
                lambda event: event.method == "turn/completed", after_index=cursor, timeout=0.02,
            )
        self.assertEqual(session.observations[cursor].method, _PREFIX + "transcript/done")
        with self.assertRaises(CodexRealtimeError):
            await session.append_wav(_wav(b"\x01\x02"))
        await session.stop()

    async def test_stop_requires_observed_close(self):
        transport = _serve(**{_PREFIX + "stop": ({"result": {}},)})
        session = CodexRealtime(transport, _THREAD)
        await session.start()
        with self.assertRaises(TimeoutError):
            await session.stop(timeout=0.02)
        with self.assertRaises(CodexRealtimeError):
            await session.append_wav(_wav(b"\x01\x02"))
        self.assertEqual([event.method for event in session.observations], [_PREFIX + "started"])

    async def test_server_request_never_triggers_approval_response(self):
        approval = _notification("item/commandExecution/requestApproval", turnId="turn-1")
        transport = _serve(**{_PREFIX + "appendAudio": ({"id": "approval-1", **approval},)})
        session = CodexRealtime(transport, _THREAD)
        await session.start()
        with self.assertRaisesRegex(CodexRealtimeError, "unsupported client action"):
            await session.append_wav(_wav(b"\x01\x02"))
        await session.stop()
        self.assertTrue(all(request.get("id") != "approval-1" for request in transport.sent))

    async def test_explicit_stdio_process_is_framed_and_closed(self):
        fake_server = """
import json
import sys

methods = []
for line in sys.stdin:
    assert line.endswith('\\n')
    message = json.loads(line)
    method = message['method']
    methods.append(method)
    if 'id' in message:
        result = {'userAgent': 'codex-local-test/0.162.1'} if method == 'initialize' else {}
        print(json.dumps({'id': message['id'], 'result': result}), flush=True)
    notification = {
        'thread/realtime/start': ('thread/realtime/started', {'version': 'v3'}),
        'thread/realtime/stop': ('thread/realtime/closed', {'reason': 'requested'}),
    }.get(method)
    if notification:
        name, params = notification
        print(json.dumps({'method': name, 'params': {'threadId': 'test-thread', **params}}), flush=True)
assert methods == ['initialize', 'initialized', 'thread/realtime/start', 'thread/realtime/stop']
"""
        async with open_codex_realtime((sys.executable, "-B", "-c", fake_server), _THREAD) as session:
            self.assertEqual(session.observations[0].server_user_agent, "codex-local-test/0.162.1")
            self.assertIsNone(session.observations[0].realtime_session_id)
        self.assertEqual(session.observations[-1].method, _PREFIX + "closed")
