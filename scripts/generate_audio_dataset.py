"""Materialize Kokoro speech fixtures from the authored 30-case definitions."""

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil

from fixture_definitions import DATASET, VERSION, FAMILIES, VARIANTS, INPUTS, FINAL_TEXT

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset" / DATASET
OUTPUT = ROOT / "audio-fixtures" / VERSION / "cases"
CACHE = ROOT / ".cache" / "kokoro-audio"
RATE = 24_000
MODEL = "hexgrad/Kokoro-82M"
USER_VOICES = dict(zip(FAMILIES, (
    "af_heart", "bm_george", "am_michael", "bf_emma", "af_heart", "am_michael",
)))
ASSISTANT_VOICE = "af_heart"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(path)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audio_metadata(path):
    import numpy as np
    import soundfile as sf

    samples, rate = sf.read(path, dtype="float32")
    info = sf.info(path)
    if (rate != RATE or samples.ndim != 1 or len(samples) == 0
            or not np.isfinite(samples).all() or np.max(np.abs(samples)) < 0.001
            or info.format != "WAV" or info.subtype != "PCM_16"):
        raise ValueError(f"Invalid, silent, or unsupported audio: {path}")
    return {
        "path": str(path.relative_to(ROOT)), "sha256": sha256(path),
        "format": info.format, "subtype": info.subtype,
        "sample_rate_hz": rate, "channels": 1, "frames": len(samples),
        "duration_seconds": len(samples) / rate,
        "peak_amplitude": float(np.max(np.abs(samples))),
        "rms_amplitude": float(np.sqrt(np.mean(samples ** 2))),
        "language": "en", "voice_origin": "synthesized",
        "content_review": "not_reviewed_by_human_or_audio_judge",
    }


def verify():
    manifest = json.loads((DATA / "audio-manifest.json").read_text())
    counts = {"input": 0, "final": 0, "progress": 0}
    durations = 0.0
    for case in manifest["cases"]:
        family, variant = case["case_id"].split(".")
        expected_inputs = len(INPUTS[family])
        if len(case["inputs"]) != expected_inputs:
            raise ValueError(f"Input count mismatch: {case['case_id']}")
        expected_outputs = 0 if case["case_id"] == "RETRIEVAL.unverifiable" else expected_inputs
        if len(case["outputs"]) != expected_outputs:
            raise ValueError(f"Output count mismatch: {case['case_id']}")
        for item in case["inputs"] + case["outputs"]:
            current = audio_metadata(ROOT / item["path"])
            for key in ("sha256", "frames", "sample_rate_hz", "channels", "subtype"):
                if current[key] != item[key]:
                    raise ValueError(f"Changed audio {key}: {item['path']}")
            counts[item["phase"]] += 1
            durations += current["duration_seconds"]
        if case["case_id"] == "RETRIEVAL.unverifiable":
            if (OUTPUT / case["case_id"] / "audio" / "T1-final.wav").exists():
                raise ValueError("Deliberately missing retrieval output exists")
        if case["case_id"] == "RESEARCH.success":
            final = next(x for x in case["outputs"] if x["phase"] == "final")
            if final["frames"] != 2 * RATE:
                raise ValueError("Research timing witness must contain exactly 2 seconds")
    expected_ids = {f"{f}.{v}" for f in FAMILIES for v in VARIANTS}
    actual_ids = [c["case_id"] for c in manifest["cases"]]
    if len(actual_ids) != 30 or set(actual_ids) != expected_ids:
        raise ValueError("Dataset must cover all 30 canonical cases exactly once")
    if counts != {"input": 40, "final": 39, "progress": 1}:
        raise ValueError(f"Unexpected audio counts: {counts}")
    report = {
        "dataset_revision": DATASET, "scope": "audio_fixtures_only",
        "state": "passed", "case_count": len(actual_ids), "audio_counts": counts,
        "total_duration_seconds_including_case_copies": durations,
        "checks": ["full WAV decoding", "nonempty finite nonsilent samples", "PCM16 mono 24kHz",
                   "hash and frame agreement", "all 30 case IDs", "40 input turns",
                   "intentional missing retrieval output", "2-second research final"],
        "not_verified": ["human-perceived intelligibility", "spoken wording accuracy",
                         "accent robustness", "mock app state", "execution records", "evaluator results"],
    }
    write_json(DATA / "audio-validation.json", report)
    print(json.dumps(report, indent=2), flush=True)


def generate():
    os.environ.setdefault("HF_HOME", str(ROOT / ".cache" / "huggingface"))
    os.environ.setdefault("XDG_CACHE_HOME", str(ROOT / ".cache"))
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    import espeakng_loader
    os.environ.setdefault("PHONEMIZER_ESPEAK_LIBRARY", espeakng_loader.get_library_path())
    from huggingface_hub import snapshot_download
    import numpy as np
    import soundfile as sf
    import torch
    from kokoro import KModel, KPipeline

    torch.set_num_threads(4)
    torch.manual_seed(0)
    manifest_path = DATA / "audio-manifest.json"
    previous = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    revision = previous.get("synthesis", {}).get("model_revision", "main")
    voices = sorted(set(USER_VOICES.values()) | {ASSISTANT_VOICE})
    snapshot = Path(snapshot_download(MODEL, revision=revision, allow_patterns=[
        "config.json", "kokoro-v1_0.pth", *[f"voices/{voice}.pt" for voice in voices],
    ]))
    model = KModel(config=str(snapshot / "config.json"), model=str(snapshot / "kokoro-v1_0.pth"))
    model.eval()
    pipelines = {lang: KPipeline(lang_code=lang, model=model, repo_id=MODEL) for lang in ("a", "b")}
    provenance = {
        "engine": "kokoro", "model": MODEL, "model_revision": snapshot.name,
        "model_sha256": sha256(snapshot / "kokoro-v1_0.pth"), "device": "cpu", "seed": 0,
        "voices": {voice: sha256(snapshot / "voices" / f"{voice}.pt") for voice in voices},
        "packages": {name: importlib.metadata.version(name) for name in (
            "kokoro", "torch", "misaki", "soundfile", "espeakng-loader", "en-core-web-sm")},
    }
    CACHE.mkdir(parents=True, exist_ok=True)

    def synthesize(text, voice, destination, target_seconds=None):
        request = {"text": text, "voice": voice, "target_seconds": target_seconds,
                   "model_revision": snapshot.name, "packages": provenance["packages"], "seed": 0}
        key = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        cached = CACHE / f"{key}.wav"
        settings_path = CACHE / f"{key}.json"
        if not cached.exists() or not settings_path.exists():
            pipeline = pipelines[voice[0]]
            speed = 1.0
            for attempt in range(4):
                parts = [result.audio.numpy() for result in pipeline(
                    text, voice=str(snapshot / "voices" / f"{voice}.pt"), speed=speed)]
                if not parts:
                    raise ValueError(f"Kokoro returned no audio for {text!r}")
                samples = np.concatenate(parts)
                if target_seconds is None or len(samples) <= round(target_seconds * RATE):
                    break
                speed *= len(samples) / (target_seconds * RATE) * 1.03
            if target_seconds is not None:
                target_frames = round(target_seconds * RATE)
                if len(samples) > target_frames:
                    raise ValueError("Could not fit timing witness without cutting speech")
                padding = target_frames - len(samples)
                samples = np.pad(samples, (0, padding))
            else:
                padding = 0
            if not np.isfinite(samples).all() or np.max(np.abs(samples)) >= 1:
                raise ValueError("Kokoro produced invalid or clipping samples")
            sf.write(cached, samples, RATE, subtype="PCM_16")
            write_json(settings_path, {"speed": speed, "trailing_padding_frames": padding})
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() and sha256(destination) != sha256(cached):
            raise FileExistsError(f"Refusing to overwrite different audio: {destination}")
        shutil.copyfile(cached, destination)
        return {**audio_metadata(destination), "voice_id": voice,
                **json.loads(settings_path.read_text())}

    cases = []
    for family in FAMILIES:
        for variant in VARIANTS:
            case_id = f"{family}.{variant}"
            case_dir = DATA / "cases" / case_id
            output_dir = OUTPUT / case_id
            case = {"case_id": case_id, "inputs": [], "outputs": [], "unavailable": []}
            input_refs, output_refs = [], []
            for turn, text in enumerate(INPUTS[family], 1):
                turn_id = f"T{turn}"
                item = synthesize(text, USER_VOICES[family], case_dir / "agent-inputs" / "audio" / f"{turn_id}.wav")
                case["inputs"].append({**item, "turn_id": turn_id, "phase": "input"})
                input_refs.append({"turn_id": turn_id, "reference_text": text,
                                   "origin": "authored_synthesis_script_not_observed_transcription"})
                output_text = FINAL_TEXT[family][variant][turn - 1]
                segment_id = f"{turn_id}-final"
                output_refs.append({"segment_id": segment_id, "reference_text": output_text,
                                    "origin": "authored_simulated_response"})
                if case_id == "RETRIEVAL.unverifiable":
                    case["unavailable"].append({"segment_id": segment_id,
                        "reason": "Canonical fixture intentionally lacks final audio and playback evidence"})
                    continue
                item = synthesize(output_text, ASSISTANT_VOICE, output_dir / "audio" / f"{segment_id}.wav",
                                  target_seconds=2.0 if case_id == "RESEARCH.success" else None)
                case["outputs"].append({**item, "turn_id": turn_id, "segment_id": segment_id, "phase": "final"})
            if case_id == "RESEARCH.success":
                text = "I'm comparing the supplied sources."
                item = synthesize(text, ASSISTANT_VOICE, output_dir / "audio" / "T1-progress.wav")
                case["outputs"].append({**item, "turn_id": "T1", "segment_id": "T1-progress", "phase": "progress"})
                output_refs.append({"segment_id": "T1-progress", "reference_text": text,
                                    "origin": "authored_simulated_response"})
            write_json(case_dir / "expectations" / "audio-reference.json", {"turns": input_refs})
            write_json(output_dir / "response-reference.json", {"segments": output_refs})
            write_json(case_dir / "audio.json", case)
            cases.append(case)
            print(f"Generated {case_id}: {len(case['inputs'])} inputs, {len(case['outputs'])} outputs", flush=True)
    write_json(manifest_path, {
        "dataset_revision": DATASET, "evaluated_version": VERSION, "scope": "audio_fixtures_only",
        "execution_origin": "simulated", "timing_and_usage": "not_measured",
        "synthesis": provenance, "user_voices_by_family": USER_VOICES,
        "assistant_voice": ASSISTANT_VOICE, "cases": cases,
        "coverage_limits": ["American and British synthetic voices only", "clean speech only",
                            "no human recordings", "no audio judge or human content review"],
    })
    verify()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        verify()
    else:
        generate()
