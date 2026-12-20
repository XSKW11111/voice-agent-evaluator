"""Independent observations for the spoken Chrome address-bar case."""

from array import array
from datetime import datetime
from math import sqrt
import re
import struct
import sys
import unicodedata
from urllib.parse import parse_qs, urlsplit


CLOCK = "mac-wall-utc"
LITERAL = "quiet morning light"


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000


def stamp_ms(value):
    return timestamp(value["utc"])


def recognized(reference, observed):
    def words(text):
        text = unicodedata.normalize("NFKC", text).casefold()
        return re.findall(r"\w+", re.sub(r"(?<=\w)['’](?=\w)", "", text))

    return bool(re.search(r"(?<!\w)" + LITERAL + r"(?!\w)", observed)) and words(reference) == words(observed)


def wav_samples(path, rate):
    data = path.read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("The received audio is not a RIFF WAV.")
    chunks = {}
    cursor = 12
    while cursor + 8 <= len(data):
        kind, size = struct.unpack_from("<4sI", data, cursor)
        cursor += 8
        if cursor + size > len(data):
            raise ValueError("The received WAV has a truncated chunk.")
        chunks[kind] = data[cursor:cursor + size]
        cursor += size + size % 2
    fmt, samples = chunks.get(b"fmt ", b""), chunks.get(b"data", b"")
    if len(fmt) < 16:
        raise ValueError("The received WAV has no PCM format.")
    tag, channels, source_rate, _, stride, bits = struct.unpack_from("<HHIIHH", fmt)
    extensible_pcm = tag == 0xFFFE and fmt[24:40].hex() == "0100000000001000800000aa00389b71"
    if (tag != 1 and not extensible_pcm) or bits != 16 or channels not in (1, 2):
        raise ValueError("The received WAV must be 16-bit mono or stereo PCM.")
    if stride != channels * 2 or len(samples) % stride or source_rate < rate or not samples:
        raise ValueError("The received WAV has invalid sample metadata.")
    pcm = array("h", samples)
    if sys.byteorder != "little":
        pcm.byteswap()
    frames = len(pcm) // channels
    mono = pcm if channels == 1 else [(left + right) / 2 for left, right in zip(pcm[::2], pcm[1::2])]
    # Average onto a common time grid to accommodate Core Audio's hardware sample rate.
    reduced = [sum(mono[a:b]) / (b - a) for a, b in
               ((i * source_rate // rate, (i + 1) * source_rate // rate) for i in range(frames * rate // source_rate))]
    return reduced, frames * 1000 / source_rate


def waveform_comparison(source, received, *, playback_request_ms=0):
    rate = 4000
    reference, source_duration = wav_samples(source, rate)
    monitor, monitor_duration = wav_samples(received, rate)
    comparison = {"source_duration_ms": source_duration, "monitor_duration_ms": monitor_duration,
                  "matches_source": False, "min_correlation": 0.87, "max_offset_ms": 2000}
    # A last partial grid cell may be lost by either device. Require the rest of the recording.
    length = len(reference) - 1
    # AVAudioEngine initialization can leave several seconds of pre-roll before play().
    first = max(0, int(playback_request_ms * rate / 1000))
    comparison["search_start_ms"] = first * 1000 / rate
    comparison["max_offset_ms"] = comparison["search_start_ms"] + 2000
    max_offset = min(first + 2 * rate, len(monitor) - length)
    if max_offset < first or length < rate:
        return comparison

    def correlation(offset, start, end, stride):
        dot = expected_energy = actual_energy = 0.0
        for i in range(start, end, stride):
            expected = reference[i]
            actual = monitor[offset + i]
            dot += expected * actual
            expected_energy += expected * expected
            actual_energy += actual * actual
        return dot / sqrt(expected_energy * actual_energy) if expected_energy and actual_energy else 0.0

    # Test each arrival offset with decimated features, then check all samples in three segments.
    offsets = sorted(range(first, max_offset + 1), key=lambda i: correlation(i, 0, length, 120), reverse=True)[:5]
    best = max(offsets, key=lambda i: correlation(i, 0, length, 1))
    segments = [correlation(best, i * length // 3, (i + 1) * length // 3, 1) for i in range(3)]
    comparison.update(offset_ms=best * 1000 / rate, correlations=segments,
                      matches_source=min(segments) >= comparison["min_correlation"])
    return comparison


def navigation_check(events, coverage, baseline, submitted, completed):
    if not (coverage and coverage["complete"] and coverage["observation_ended_ms"] >= completed
            and baseline["observation_started_ms"] <= submitted):
        return None
    navigation = [row for row in events if submitted <= row["time_ms"] <= completed and
                  row["kind"] in ("committed_navigation", "same_document_navigation", "document_request",
                                  "page_created", "bound_page_destroyed", "other_page_changed")]
    for row in navigation:
        query = parse_qs(urlsplit(row.get("url", "")).query)
        if row["kind"] in ("committed_navigation", "same_document_navigation", "document_request") and (
            LITERAL in query.get("q", []) or LITERAL in query.get("query", [])
        ):
            return {"submitted": True, "event": row}
    if not navigation and coverage["final"] == {"target_id": baseline["target_id"], "url": "about:blank",
                                                "page_count": 1}:
        return {"submitted": False}
    return None


def native_action_evidence(record, start, end):
    """Keep only scoped categories. A missed interval cannot prove a negative."""
    first, last = record["start_ms"], record["end_ms"]
    bounded = first is not None and last is not None and first <= last
    complete = bool(bounded and record["complete"] and first <= start <= end <= last)
    events = []
    for event in record["events"]:
        at = event["time_ms"]
        if not bounded or not first <= at <= last or event["kind"] not in {
            "enter", "possible_suggestion", "paste", "bar_click"
        }:
            complete = False
            continue
        if start <= at <= end:
            events.append({"time_ms": at, "kind": event["kind"]})
    coverage = "complete" if complete else "partial" if bounded else "unavailable"
    summary = {"coverage": coverage, "observed_from_ms": first, "observed_until_ms": last,
               "reason": record.get("reason"), "event_count": len(events)}
    if not complete and not summary["reason"]:
        summary["reason"] = "The native observer could not cover the full turn."
    kinds = {event["kind"] for event in events}
    findings = {}
    if "enter" in kinds or complete:
        findings["enter"] = {"pressed": "enter" in kinds}
    # A suggestion can also be activated through Accessibility without a key
    # or pointer event. Neither route nor suggestion selection follows here.
    return summary, events, findings
