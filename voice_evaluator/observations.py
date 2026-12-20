from dataclasses import dataclass
from typing import Optional, Tuple

from .model import Evidence, Event
from .records import is_text


@dataclass(frozen=True)
class Segment:
    segment_id: str
    phase: str
    audio: Evidence
    source: Event
    start: Optional[Event]
    end: Optional[Event]

    @property
    def timeline(self) -> Tuple[Event, ...]:
        return tuple(event for event in (self.start, self.end) if event is not None)


def segments(record, turn_id, owner, invocation=None, phase=None):
    result = []
    for event in record.select("response_audio", component="gpt_live", turn=turn_id, invocation=invocation):
        segment_id, audio_phase = event.payload.get("segment_id"), event.payload.get("phase")
        if not is_text(segment_id) or not is_text(audio_phase) or (phase and phase != audio_phase):
            continue
        declaration = record.audio.get(segment_id)
        audio = record.evidence_at(event)
        if (
            declaration is None or audio is None
            or declaration.get("artifact_ref") != event.payload.get("artifact_ref")
            or declaration.get("phase") != audio_phase
        ):
            continue
        if owner == "e2e":
            matched = {
                kind: tuple(
                    playback for playback in record.select(kind, component="playback", turn=turn_id)
                    if playback.payload.get("segment_id") == segment_id
                    and playback.payload.get("phase") == audio_phase
                )
                for kind in ("playback_start", "playback_end")
            }
            if any(len(events) != 1 for events in matched.values()):
                continue
            start, end = matched["playback_start"][0], matched["playback_end"][0]
            if start.invocation_id != end.invocation_id:
                continue
            start_ms, end_ms = record.time(start), record.time(end)
            if start_ms is None or end_ms is None:
                continue
            duration = declaration.get("duration_ms")
            if not isinstance(duration, (float, int)) or duration <= 0 or abs(end_ms - start_ms - duration) > 1:
                continue
        else:
            start, end = None, None
        result.append(Segment(segment_id, audio_phase, audio, event, start, end))
    return tuple(result)


def out_transcripts(record, grader, turn_id, owner, invocation=None, phase=None):
    return tuple(
        (segment, transcript)
        for segment in segments(record, turn_id, owner, invocation, phase)
        for transcript in (grader.transcribe(owner, segment.audio),)
    )


def event_evidence(events, role):
    return tuple((role, event.evidence) for event in events)


def evidence_pairs(role, *evidence):
    return tuple((role, item) for item in evidence if item is not None)
