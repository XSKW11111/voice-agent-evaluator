"""Write local report files and verify their contents without changing source runs."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .records import confined, parse_json


MEDIA = {
    ".png": ("screenshots", "image/png"),
    ".wav": ("audio", "audio/wav"),
    ".mp4": ("video", "video/mp4"),
}


def media_references(record):
    inputs = {turn.get("audio_ref") for turn in record.turns}
    for (source, path), artifact in getattr(record, "artifacts", {}).items():
        if source == "case" and path not in inputs:
            continue
        if source == "run" and not path.startswith(("evidence/audio/", "evidence/snapshots/", "evidence/video/")):
            continue
        if Path(path).suffix.lower() in MEDIA:
            yield artifact.ref.report()


def collect_media(report, roots):
    """Resolve each graded media reference against its original case or run digest."""
    if not any(t.get("evidence_content", {}).get("media_refs")
               for t in report.get("end_to_end", {}).get("task_completion", [])):
        return [], {}
    index = {}
    for root in map(Path, roots):
        for source, filename in (("case", "case.json"), ("run", "manifest.json")):
            meta = root / filename
            if meta.is_file() and not meta.is_symlink():
                index[source, sha256(meta.read_bytes()).hexdigest()] = root
    identities = {(i.get("dataset_revision"), i.get("case_id"), i.get("run_id")): i
                  for i in report["identity"]["records"]}
    files, entries = {}, []
    for task in report.get("end_to_end", {}).get("task_completion", []):
        key = tuple(task.get(k) for k in ("dataset_revision", "case_id", "run_id"))
        identity = identities.get(key, {})
        for ref in task.get("evidence_content", {}).get("media_refs", []):
            source, path = ref["source"], ref["path"]
            field = {"case": "case_sha256", "run": "run_manifest_sha256"}[source]
            root = index.get((source, identity.get(field)))
            if root is None:
                continue
            ext = Path(path).suffix.lower()
            folder, mime = MEDIA[ext]
            allowed = ("agent-inputs/",) if source == "case" else (
                "evidence/audio/", "evidence/snapshots/", "evidence/video/")
            if not path.startswith(allowed):
                raise ValueError("media outside evidence scope")
            raw = confined(root.resolve(), path).read_bytes()
            digest = sha256(raw).hexdigest()
            if digest != ref["sha256"]:
                raise ValueError("media changed after grading")
            relative = f"evidence/{folder}/{digest}{ext}"
            files[relative] = raw
            entries.append(dict(dataset_revision=key[0], case_id=key[1], run_id=key[2],
                                source=source, source_path=path, media_type=mime,
                                path=relative, sha256=digest))
    return entries, files


def _entry(path, content):
    return dict(path=path, size_bytes=len(content), sha256=sha256(content).hexdigest())


def verify_package(directory):
    root = Path(directory).resolve()
    manifest = parse_json((root / "manifest.json").read_bytes())
    errors = {}
    for item in manifest["files"]:
        name = item["path"]
        path = confined(root, name)
        if not path.is_file():
            errors[name] = "missing"
        elif _entry(name, path.read_bytes()) != item:
            errors[name] = "digest_mismatch"
    return errors


def publish(destination, files):
    manifest = {"version": 1, "files": [_entry(k, v) for k, v in sorted(files.items())]}
    with TemporaryDirectory(dir=destination.parent, prefix=".report-") as stage:
        root = Path(stage).resolve() / "package"
        root.mkdir(mode=0o700)
        for name, raw in files.items():
            path = confined(root, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        if destination.exists() or destination.is_symlink():
            raise FileExistsError("report directory must be new")
        root.rename(destination)
    return destination
