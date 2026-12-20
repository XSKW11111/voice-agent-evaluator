"""Observe an actual Codex app-server realtime session on a dedicated loaded thread."""

from __future__ import annotations

import asyncio
from base64 import b64encode
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
import json
import math
import time
from typing import Protocol
import wave

_PREFIX = "thread/realtime/"
_STARTED = _PREFIX + "started"
_CLOSED = _PREFIX + "closed"
_SAMPLE_RATE = 24_000
_SAMPLE_BYTES = 2
_FRAME_BYTES = 480 * _SAMPLE_BYTES
_CLEANUP_TIMEOUT = 5


class CodexRealtimeError(RuntimeError):
    """The configured app-server could not provide the requested observation."""


class _RequestRejected(CodexRealtimeError):
    pass


@dataclass(frozen=True)
class RealtimeObservation:
    method: str
    params: dict
    server_user_agent: str
    thread_id: str
    realtime_session_id: str | None
    received_at: datetime
    received_monotonic_ns: int


class _Transport(Protocol):
    async def send(self, message: dict) -> None: ...
    async def receive(self) -> dict: ...


class _JsonLines:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer

    async def send(self, message: dict) -> None:
        self.writer.write(json.dumps(message, allow_nan=False).encode() + b"\n")
        await self.writer.drain()

    async def receive(self) -> dict:
        try:
            line = await self.reader.readline()
            if not line.endswith(b"\n"):
                raise CodexRealtimeError("Codex app-server stream closed or truncated a message")
            return json.loads(line)
        except ValueError as exc:
            raise CodexRealtimeError("Invalid JSON line from Codex app-server") from exc


def _deadline(timeout: float) -> float:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be positive and finite")
    return time.monotonic() + timeout


async def _before(deadline, operation, *args):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Codex app-server operation timed out")
    try:
        return await asyncio.wait_for(operation(*args), remaining)
    except asyncio.TimeoutError:
        raise TimeoutError("Codex app-server operation timed out") from None


def _pcm(wav: bytes) -> bytes:
    try:
        with wave.open(BytesIO(wav), "rb") as source:
            if (source.getnchannels(), source.getframerate(), source.getsampwidth()) != (
                1, _SAMPLE_RATE, _SAMPLE_BYTES
            ):
                raise ValueError("Input WAV must be mono 24 kHz 16-bit PCM")
            frames = source.getnframes()
            data = source.readframes(frames + 1)
            if not data or len(data) != frames * _SAMPLE_BYTES:
                raise ValueError("Input WAV is empty or truncated")
            return data
    except (EOFError, wave.Error) as exc:
        raise ValueError("Invalid PCM WAV") from exc


def _validate_thread_id(thread_id: str) -> None:
    if not isinstance(thread_id, str) or not thread_id or thread_id.strip() != thread_id:
        raise ValueError("Supply the dedicated test thread ID")


class CodexRealtime:
    """Drive one connection sequentially and retain scoped server notifications."""

    def __init__(self, transport: _Transport, thread_id: str):
        _validate_thread_id(thread_id)
        self._transport = transport
        self._thread_id = thread_id
        self._lock = asyncio.Lock()
        self._request_id = 0
        self._server_user_agent = ""
        self._observations: list[RealtimeObservation] = []
        self._started: RealtimeObservation | None = None
        self._closed: RealtimeObservation | None = None
        self._failed = False
        self._stop_needed = False

    @property
    def observations(self) -> tuple[RealtimeObservation, ...]:
        return tuple(self._observations)

    async def start(self, *, timeout: float = 30) -> RealtimeObservation:
        """Wait for Codex to report startup before sending any audio."""
        async with self._lock:
            if self._request_id:
                raise CodexRealtimeError("A Codex realtime client can start only once")
            deadline = _deadline(timeout)
            result = await self._request("initialize", {
                "clientInfo": {"name": "voice-agent-evaluator", "version": "0.1.0"},
                "capabilities": {"experimentalApi": True},
            }, deadline)
            user_agent = result.get("userAgent")
            if not isinstance(user_agent, str) or not user_agent.strip():
                raise CodexRealtimeError("Codex app-server did not identify itself")
            self._server_user_agent = user_agent
            await _before(deadline, self._transport.send, {"method": "initialized"})

            self._stop_needed = True
            try:
                await self._request(_PREFIX + "start", {
                    "threadId": self._thread_id,
                    "outputModality": "audio",
                    "transport": {"type": "websocket"},
                }, deadline)
                while self._started is None:
                    await self._receive(deadline)
                return self._started
            except _RequestRejected:
                if self._started is None:
                    self._stop_needed = False
                self._failed = True
                raise
            except BaseException:
                self._failed = True
                raise

    async def append_wav(self, wav: bytes, *, timeout: float = 60) -> None:
        """Pace the supplied PCM samples in 20 ms chunks. Include any pause in the WAV."""
        data = _pcm(wav)
        async with self._lock:
            self._require_active()
            deadline = _deadline(timeout)
            started_at = time.monotonic()
            try:
                for offset in range(0, len(data), _FRAME_BYTES):
                    delay = started_at + offset / (_SAMPLE_RATE * _SAMPLE_BYTES) - time.monotonic()
                    if delay > 0:
                        await _before(deadline, asyncio.sleep, delay)
                    chunk = data[offset:offset + _FRAME_BYTES]
                    await self._request(_PREFIX + "appendAudio", {
                        "threadId": self._thread_id,
                        "audio": {
                            "data": b64encode(chunk).decode("ascii"),
                            "sampleRate": _SAMPLE_RATE,
                            "numChannels": 1,
                            "samplesPerChannel": len(chunk) // _SAMPLE_BYTES,
                        },
                    }, deadline)
            except BaseException:
                self._failed = True
                raise

    async def wait_for(
        self,
        predicate: Callable[[RealtimeObservation], bool],
        *,
        after_index: int,
        timeout: float = 60,
    ) -> RealtimeObservation:
        """Wait for a caller-selected event starting at the saved observation count."""
        async with self._lock:
            self._require_active()
            if not 0 <= after_index <= len(self._observations):
                raise ValueError("Observation index is outside this session")
            deadline = _deadline(timeout)
            try:
                index = after_index
                while True:
                    for observation in self._observations[index:]:
                        if predicate(observation):
                            return observation
                    index = len(self._observations)
                    await self._receive(deadline)
            except BaseException:
                self._failed = True
                raise

    async def stop(self, *, timeout: float = _CLEANUP_TIMEOUT) -> RealtimeObservation | None:
        """Send stop if needed and wait for the server's closure notification."""
        async with self._lock:
            if not self._stop_needed:
                return self._closed
            deadline = _deadline(timeout)
            self._failed = True
            await self._request(
                _PREFIX + "stop", {"threadId": self._thread_id}, deadline, stopping=True
            )
            while self._closed is None:
                await self._receive(deadline, stopping=True)
            return self._closed

    def _require_active(self) -> None:
        if self._started is None or self._closed is not None or self._failed:
            raise CodexRealtimeError("Codex realtime session is not active")

    async def _request(self, method, params, deadline, *, stopping=False) -> dict:
        self._request_id += 1
        request_id = self._request_id
        await _before(deadline, self._transport.send, {
            "method": method, "id": request_id, "params": params,
        })
        while True:
            response = await self._receive(deadline, stopping=stopping)
            if type(response.get("id")) is not int or response["id"] != request_id:
                continue
            error = response.get("error")
            if isinstance(error, dict) and type(error.get("code")) is int:
                raise _RequestRejected(f"Codex app-server rejected {method} (code {error['code']})")
            if "error" in response or not isinstance(response.get("result"), dict):
                raise CodexRealtimeError(f"Invalid app-server response to {method}")
            return response["result"]

    async def _receive(self, deadline, *, stopping=False) -> dict:
        message = await _before(deadline, self._transport.receive)
        monotonic_ns = time.monotonic_ns()
        received_at = datetime.now(timezone.utc)
        if not isinstance(message, dict):
            raise CodexRealtimeError("Invalid Codex app-server message")
        method = message.get("method")
        if "method" not in message:
            return message
        if not isinstance(method, str):
            raise CodexRealtimeError("Invalid Codex app-server notification method")
        if "id" in message:
            raise CodexRealtimeError(f"Codex app-server requires an unsupported client action ({method})")
        if not (method.startswith(_PREFIX) or method in {
            "turn/started", "turn/completed", "error", "thread/closed",
        }):
            return message
        params = message.get("params")
        if not isinstance(params, dict) or params.get("threadId") != self._thread_id:
            return message
        if not self._stop_needed:
            return message
        session_id = self._started.realtime_session_id if self._started else None
        if method == _STARTED:
            if self._started is not None:
                raise CodexRealtimeError("Codex emitted a second realtime start for the test thread")
            session_id = params.get("realtimeSessionId")
            if session_id is not None and not isinstance(session_id, str):
                raise CodexRealtimeError("Invalid Codex realtime session ID")
            if not isinstance(params.get("version"), str) or not params["version"]:
                raise CodexRealtimeError("Codex realtime session did not report a protocol version")
        observation = RealtimeObservation(
            method, params, self._server_user_agent, self._thread_id, session_id, received_at, monotonic_ns
        )
        self._observations.append(observation)
        if method == _STARTED:
            self._started = observation
        if method in {_CLOSED, "thread/closed"}:
            self._closed = observation
            self._stop_needed = False
            if not stopping:
                raise CodexRealtimeError("Codex closed the session unexpectedly")
        if not stopping and (method == _PREFIX + "error" or (
            method == "error" and params.get("willRetry") is not True
        )):
            raise CodexRealtimeError("Codex reported an error on the test thread")
        return message


@asynccontextmanager
async def open_codex_realtime(
    command: Sequence[str], thread_id: str, *, startup_timeout: float = 30
) -> AsyncIterator[CodexRealtime]:
    """Open the configured app-server with an idle, dedicated thread already loaded.

    For a running service, pass the command arguments for `codex app-server proxy`.
    The app-server owns authentication and tools. This client sends the given WAVs
    and records received notifications without assigning app or playback outcomes.
    """
    if isinstance(command, str) or not command or not all(isinstance(arg, str) for arg in command):
        raise ValueError("Supply the app-server or proxy as a sequence of command arguments")
    _validate_thread_id(thread_id)
    _deadline(startup_timeout)
    process = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=1024 * 1024
    )
    try:
        session = CodexRealtime(_JsonLines(process.stdout, process.stdin), thread_id)
        try:
            await session.start(timeout=startup_timeout)
            yield session
        except BaseException as exc:
            try:
                await session.stop()
            except (CodexRealtimeError, OSError, TimeoutError) as cleanup_error:
                raise exc from cleanup_error
            raise
        else:
            await session.stop()
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.communicate(), _CLEANUP_TIMEOUT)
        except asyncio.TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
