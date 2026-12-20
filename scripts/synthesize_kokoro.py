"""Synthesize English PCM WAV fixtures with the locally installed Kokoro model."""

import argparse
from functools import lru_cache
import hashlib
import importlib.metadata
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import wave


ROOT = Path(__file__).resolve().parents[1]
KOKORO_PYTHON = ROOT / ".venv-kokoro" / "bin" / "python"
CACHE = Path("/tmp/voice-agent-evaluator-kokoro-audio")
MODEL = "hexgrad/Kokoro-82M"
MODEL_FILE = "kokoro-v1_0.pth"
VOICE = "af_heart"
RATE = 24_000
PACKAGES = ("kokoro", "torch", "misaki", "soundfile", "espeakng-loader", "en-core-web-sm")


@lru_cache(maxsize=1)
def model_snapshot():
    hf_home = Path(os.environ.get("HF_HOME", ROOT / ".cache" / "huggingface"))
    cache = Path(os.environ.get("HF_HUB_CACHE", hf_home / "hub"))
    repository = cache / "models--hexgrad--Kokoro-82M"
    ref = repository / "refs" / "main"
    if not ref.is_file():
        raise FileNotFoundError(f"Kokoro model revision is missing from the local cache: {ref}")
    snapshot = repository / "snapshots" / ref.read_text().strip()
    for name in ("config.json", MODEL_FILE, f"voices/{VOICE}.pt"):
        if not (snapshot / name).is_file():
            raise FileNotFoundError(f"Kokoro model asset is missing from the local cache: {snapshot / name}")
    return snapshot


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@lru_cache(maxsize=1)
def local_pipeline(snapshot):
    import espeakng_loader

    os.environ.setdefault("PHONEMIZER_ESPEAK_LIBRARY", espeakng_loader.get_library_path())
    import torch
    from kokoro import KModel, KPipeline

    torch.set_num_threads(4)
    torch.manual_seed(0)
    model_path = snapshot / MODEL_FILE
    voice_path = snapshot / "voices" / f"{VOICE}.pt"
    model = KModel(repo_id=MODEL, config=str(snapshot / "config.json"), model=str(model_path)).eval()
    pipeline = KPipeline(lang_code="a", model=model, repo_id=MODEL)
    provenance = {
        "model": MODEL,
        "model_revision": snapshot.name,
        "model_sha256": sha256(model_path),
        "voice_sha256": sha256(voice_path),
        "device": "cpu",
        "seed": 0,
        "packages": {name: importlib.metadata.version(name) for name in PACKAGES},
    }
    return pipeline, voice_path, provenance


def fit_duration(source, destination, target_frames):
    with wave.open(str(source), "rb") as wav:
        source_frames = wav.getnframes()
    tempo = 1.0
    adjusted = source
    frames = source_frames
    if frames > target_frames:
        tempo = source_frames / target_frames * 1.04
        adjusted = source.with_name("adjusted.wav")
        for _ in range(4):
            stages = max(1, math.ceil(math.log2(tempo)))
            filters = ",".join([f"atempo={tempo ** (1 / stages):.9f}"] * stages)
            subprocess.run([
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source), "-af", filters,
                "-c:a", "pcm_s16le", str(adjusted),
            ], check=True)
            with wave.open(str(adjusted), "rb") as wav:
                frames = wav.getnframes()
            if frames <= target_frames:
                break
            tempo *= frames / target_frames * 1.04
        else:
            raise ValueError("Could not fit Kokoro speech into the requested duration")

    if not frames:
        raise ValueError("Duration adjustment produced no audio frames")
    padding = target_frames - frames
    with wave.open(str(adjusted), "rb") as speech, wave.open(str(destination), "wb") as wav:
        wav.setparams(speech.getparams())
        wav.writeframes(speech.readframes(frames))
        wav.writeframes(b"\0\0" * padding)
    return {"source_frames": source_frames, "tempo": tempo, "trailing_padding_frames": padding}


def synthesize_uncached(text, duration_ms, snapshot, destination):
    import numpy as np
    import soundfile as sf

    pipeline, voice_path, provenance = local_pipeline(snapshot)
    parts = [result.audio.numpy() for result in pipeline(text, voice=str(voice_path))
             if result.audio is not None]
    if not parts:
        raise ValueError(f"Kokoro produced no audio for {text!r}")
    samples = np.concatenate(parts)
    if samples.ndim != 1 or not np.isfinite(samples).all() or not 0.001 < np.max(np.abs(samples)) < 1:
        raise ValueError(f"Kokoro produced silent, invalid or clipping audio for {text!r}")
    if duration_ms is None:
        sf.write(destination, samples, RATE, subtype="PCM_16")
        timing = {"source_frames": len(samples), "tempo": 1.0, "trailing_padding_frames": 0}
    else:
        with tempfile.TemporaryDirectory(dir=CACHE) as work:
            source = Path(work) / "original.wav"
            sf.write(source, samples, RATE, subtype="PCM_16")
            timing = fit_duration(source, destination, round(duration_ms * RATE / 1000))

    with wave.open(str(destination), "rb") as wav:
        frames = wav.getnframes()
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
            raise ValueError(f"Unexpected WAV format: {destination}")
        pcm = np.frombuffer(wav.readframes(frames), dtype="<i2")
        if len(pcm) != frames or not np.any(pcm):
            raise ValueError(f"Silent or truncated WAV data: {destination}")

    return {
        "format": "wav/pcm_s16le", "sample_rate": RATE, "channels": 1,
        "frames": frames, "duration_ms": round(frames * 1000 / RATE, 4),
        "language": "en-US", "voice": VOICE, "voice_origin": "synthesized",
        "engine": "kokoro", "sha256": sha256(destination),
        "provenance": {**provenance, **timing},
    }


def cached_speech(text, duration_ms):
    if not text.strip():
        raise ValueError("Kokoro requires nonempty text")
    if duration_ms is not None and (not math.isfinite(duration_ms) or duration_ms < 1000 / RATE):
        raise ValueError("Requested duration must be finite and at least one audio frame")
    snapshot = model_snapshot()
    request = (1, MODEL, snapshot.name, VOICE, text, duration_ms)
    key = hashlib.sha256(json.dumps(request, ensure_ascii=False).encode()).hexdigest()
    entry = CACHE / key
    audio = entry / "speech.wav"
    if not entry.is_dir():
        if importlib.util.find_spec("kokoro") is None:
            if Path(sys.prefix) == KOKORO_PYTHON.parent.parent or not KOKORO_PYTHON.is_file():
                raise RuntimeError(f"Kokoro is required in the local runtime: {KOKORO_PYTHON}")
            subprocess.run([
                str(KOKORO_PYTHON), str(Path(__file__).resolve()), "--cache-request",
                json.dumps([text, duration_ms], ensure_ascii=False),
            ], check=True)
        else:
            CACHE.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=CACHE) as work:
                staging = Path(work) / "entry"
                staging.mkdir()
                metadata = synthesize_uncached(text, duration_ms, snapshot, staging / audio.name)
                (staging / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
                try:
                    staging.rename(entry)
                except OSError:
                    if not entry.is_dir():
                        raise
    metadata = json.loads((entry / "metadata.json").read_text())
    if sha256(audio) != metadata["sha256"]:
        raise ValueError(f"Cached Kokoro audio hash mismatch: {audio}")
    return audio, metadata


def synthesize(text, destination: Path, duration_ms=None) -> dict:
    """Write mono 24 kHz PCM speech and return measured metadata and provenance."""
    audio, metadata = cached_speech(text, duration_ms)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        staged = Path(work) / "speech.wav"
        shutil.copyfile(audio, staged)
        staged.replace(destination)
    return metadata


def prewarm():
    from fixture_definitions import FINAL_TEXT, INPUTS

    requests = {(text, None) for turns in INPUTS.values() for text in turns}
    requests.add(("I'm comparing the supplied sources.", None))
    for family, variants in FINAL_TEXT.items():
        for variant, turns in variants.items():
            if (family, variant) == ("RETRIEVAL", "unverifiable"):
                continue
            duration = 2000 if (family, variant) == ("RESEARCH", "success") else None
            requests.update((text, duration) for text in turns)
    for text, duration in sorted(requests, key=lambda item: (item[0], item[1] or 0)):
        cached_speech(text, duration)
    print(f"Verified {len(requests)} unique Kokoro fixture WAVs in {CACHE}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--prewarm", action="store_true", help="generate all fixture speech")
    commands.add_argument("--cache-request", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.prewarm and importlib.util.find_spec("kokoro") is None:
        os.execv(KOKORO_PYTHON, [str(KOKORO_PYTHON), str(Path(__file__).resolve()), "--prewarm"])
    if options.prewarm:
        prewarm()
    else:
        cached_speech(*json.loads(options.cache_request))
