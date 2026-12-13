"""Track video inputs, reviews, QA and the render timeline in project/state.json."""

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from promo_evidence import SPECIAL, composition_engine, file_sha256, project_digest, validate_composition, validate_report

MODES = ("longform", "avatar", "promo")
TOOLS = ("remotion", "ai-video", "threejs", "onecut", "live-capture", "external")
ROLES = ("style", "character", "motion")
QA_KINDS = ("stillness", "qc", "av", "human-1x", *SPECIAL)
REVIEW_TARGETS = ("reference", "script", "sample", "master")
ARTIFACTS = {
    "script": ("copy.txt", "script.md", "narration-v1.md", "narration-tts-v1.txt"),
    "sample": ("sample.mp4", "package/out/sample.mp4"),
    "master": ("master.mp4",),
}
TIME_EPSILON = 1e-8


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, prefix=f".{path.name}-", delete=False)
    staged = Path(handle.name)
    try:
        with handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def file_record(path):
    path = path.resolve()
    if not path.is_file():
        raise ValueError(f"File does not exist: {path}")
    return {"path": str(path), "sha256": file_sha256(path)}


def seconds(value):
    if isinstance(value, bool):
        raise ValueError("Seconds must be a finite, non-negative number")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ValueError("Seconds must be a finite, non-negative number")
    return result


def validate_span(start, end):
    start, end = seconds(start), seconds(end)
    if end <= start:
        raise ValueError("Segment end must be greater than start")
    return start, end


def timeline(segments, duration=None):
    if not segments:
        raise ValueError("Register at least one segment")
    ordered = sorted(segments, key=lambda segment: seconds(segment["startSec"]))
    cuts, ids = [], set()
    previous_end = 0.0
    for segment in ordered:
        segment_id = segment["id"]
        if not isinstance(segment_id, str) or not segment_id.strip() or segment_id in ids:
            raise ValueError(f"Missing or duplicate segment id: {segment_id!r}")
        ids.add(segment_id)
        start, end = validate_span(segment["startSec"], segment["endSec"])
        if abs(start - previous_end) > TIME_EPSILON:
            issue = "gap" if start > previous_end else "overlap"
            raise ValueError(f"Timeline {issue} before {segment_id}: {previous_end:g}s to {start:g}s")
        if len(ids) > 1:
            cuts.append(previous_end)
        previous_end = end
    if duration is not None:
        duration = seconds(duration)
        if abs(previous_end - duration) > TIME_EPSILON:
            raise ValueError(f"Timeline ends at {previous_end:g}s, expected {duration:g}s")
    return ordered, cuts, previous_end


def timeline_sha256(segments):
    values = [[item["id"], seconds(item["startSec"]), seconds(item["endSec"]), item["tool"], item["sha256"]]
              for item in segments]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode("utf-8")).hexdigest()


@contextmanager
def state_lock(project):
    """Serialize read/modify/write transactions without blocking atomic readers."""
    with (project / ".state.lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield
        # Closing the descriptor releases the lock, including after errors.


class ProjectState:
    def __init__(self, path, data):
        self.path = path.resolve()
        self.project = self.path.parent
        self.data = data
        self.segments = data["segments"]
        self.approvals = data["approvals"]
        self.qa = data["qa"]
        # One invocation can refer to a clip in its own review, QA and master review.
        self.project_hash = lru_cache(maxsize=None)(project_digest)
        self.digest = lru_cache(maxsize=None)(self.digest)

    @classmethod
    def load(cls, path):
        data = read_json(path)
        if not isinstance(data, dict) or data.get("schemaVersion") != 1:
            raise ValueError(f"Unsupported state schema: {path}")
        return cls(path, data)

    def digest(self, value):
        path = self.project / value
        try:
            return file_sha256(path) if path.is_file() else None
        except FileNotFoundError:
            return None

    def assets(self, target, path=None):
        path = path or self.data["artifactPaths"].get(target)
        candidates = (path,) if path else ARTIFACTS[target]
        return [{"path": candidate, "sha256": digest} for candidate in candidates
                if (digest := self.digest(candidate)) is not None]

    def snapshot(self, target, path=None):
        if target == "reference":
            references = self.data["references"]
            files = [{**item, "sha256": self.digest(item["path"])} for item in references]
            return files if files and all(item["sha256"] for item in files) else None
        if target in ("script", "sample"):
            return self.assets(target, path) or None
        if target == "master":
            clips = [self.snapshot(item["id"]) for item in self.segments]
            if not clips or any(clip is None for clip in clips):
                return None
            audio_plan = self.data["audioPlan"]
            return {"segments": clips, "master": self.assets(target, path),
                    "durationSec": self.data["durationSec"],
                    "audioPlan": {"path": audio_plan, "sha256": self.digest(audio_plan)} if audio_plan else None}
        segment = next((item for item in self.segments if item["id"] == target), None)
        if segment is None:
            raise ValueError(f"Unknown review or QA target: {target}")
        video = segment.get("videoPath")
        digest = self.digest(video) if video else None
        return {**segment, "sha256": digest} if digest else None

    def sources(self, target):
        if target == "sample":
            return self.data.get("sample", {})
        return next((item for item in self.segments if item["id"] == target), {})

    def promo_inputs(self, target):
        files = {}
        if self.data["audioPlan"]:
            files["audioPlan"] = self.data["audioPlan"]
        for item in self.data["references"]:
            files["ref:" + item["path"]] = item["path"]
        sources = self.segments if target == "master" else [self.sources(target)]
        compositions = {}
        for item in sources:
            source = item.get("compositionSource")
            if source:
                root = (self.project / source).resolve()
                compositions[str(root)] = self.project_hash(root)
            for asset in item.get("assetSources", []):
                files["asset:" + asset] = asset
        artifact = self.assets(target) if target in ARTIFACTS else []
        if artifact:
            files["video"] = artifact[0]["path"]
        elif target not in ARTIFACTS and self.sources(target).get("videoPath"):
            files["video"] = self.sources(target)["videoPath"]
        fingerprinted = {key: {"path": str((self.project / path).resolve()), "sha256": self.digest(path)}
                         for key, path in files.items()}
        return {"textFree": bool(self.sources(target).get("textFree")), "finalFps": self.data.get("finalFps"),
                "files": fingerprinted,
                "compositions": compositions}

    def composition_text_free(self, target, directory):
        records = self.segments if target == "master" else [self.sources(target)]
        members = [item for item in records if item.get("compositionSource")
                   and (self.project / item["compositionSource"]).resolve() == Path(directory)]
        return bool(members) and all(item.get("textFree") for item in members)

    def review_inputs(self, target, path=None):
        snapshot = self.snapshot(target, path)
        if snapshot and self.data["mode"] == "promo" and target not in ("script", "reference"):
            return {target: snapshot, "inputs": self.promo_inputs(target)}
        return snapshot

    def segment_ready(self, segment):
        path = segment.get("videoPath")
        return bool(path and segment.get("sha256") and self.digest(path) == segment["sha256"])

    def manifest(self):
        ordered, cuts, duration = timeline(self.segments, self.data["durationSec"])
        segments = []
        for segment in ordered:
            if not self.segment_ready(segment):
                raise ValueError(f"Register the current video for {segment['id']} before writing a manifest")
            entry = {key: segment[key] for key in ("id", "startSec", "endSec", "tool", "videoPath", "sha256")}
            entry["videoPath"] = str((self.project / entry["videoPath"]).resolve())
            segments.append(entry)
        manifest = {"segments": segments, "segmentCuts": cuts, "durationSec": duration}
        if self.data["mode"] == "promo":
            manifest["mode"] = "promo"
            if self.data["audioPlan"]:
                manifest["audioPlan"] = str((self.project / self.data["audioPlan"]).resolve())
            if "finalFps" in self.data:
                manifest["finalFps"] = self.data["finalFps"]
        return manifest

    def review_status(self, target):
        record = self.approvals.get(target)
        stale = bool(record and record["snapshot"] != self.review_inputs(target))
        return {"status": "stale" if stale else "approved" if record else "pending",
                "stale": stale, "evidence": record["evidence"] if record else None}

    def qa_status(self):
        results = {}
        for target, checks in self.qa.items():
            current = self.snapshot(target)
            results[target] = {}
            for kind, record in checks.items():
                stale = (current != record["snapshot"]
                         or self.digest(record["report"]["path"]) != record["report"]["sha256"])
                if self.data["mode"] == "promo" and target == "sample" and "inputs" not in record:
                    stale = True
                if "inputs" in record:
                    stale |= record["inputs"] != self.promo_inputs(target)
                if any(self.digest(path) != sha for path, sha in record.get("extraInputs", {}).items()):
                    stale = True
                status = "stale" if stale else "passed" if record["passed"] else "failed"
                if self.digest(record["report"]["path"]) is None:
                    status = "missing"
                results[target][kind] = {**record, "stale": stale, "status": status}
        if self.data["mode"] == "promo":
            for target in ("sample", *(item["id"] for item in self.segments)):
                if self.sources(target).get("textFree"):
                    results.setdefault(target, {})["legible"] = {"status": "n/a", "passed": False, "stale": False}
        checks = [check for target in results.values() for check in target.values()]
        return {"targets": results, **{status: sum(check["status"] == status for check in checks)
                                      for status in ("passed", "failed", "stale", "missing", "n/a")}}

    def master_needs_build(self):
        current = self.snapshot("master")
        if not current or not current["master"]:
            return True
        artifact, = current["master"]
        master = (self.project / artifact["path"]).resolve()
        try:
            meta = read_json(master.with_name("master-build-meta.json"))
        except (OSError, ValueError):
            meta = None
        if (isinstance(meta, dict) and meta.get("output") and Path(meta["output"]) == master
                and meta.get("outputSha256") == artifact["sha256"] and meta.get("timelineSha256")):
            if self.data["mode"] == "promo":
                if "finalFps" in self.data and meta.get("finalFps") != self.data["finalFps"]:
                    return True
                if any(self.digest(path) != sha for path, sha in meta.get("assemblyInputs", {}).items()):
                    return True
            return (meta["timelineSha256"] != timeline_sha256(current["segments"])
                    or bool(current["audioPlan"] and current["audioPlan"]["sha256"] != meta.get("audioPlanSha256")))
        if self.data["mode"] == "promo":
            return True
        previous = self.approvals.get("master", {}).get("snapshot")
        if not previous or current["master"] != previous["master"]:
            return False
        return any(current[key] != previous[key] for key in ("segments", "audioPlan", "durationSec"))

    def next_action(self, reviews, qa):
        def action(name, target, reason, **details):
            return {"action": name, "target": target, "reason": reason, **details}

        promo = self.data["mode"] == "promo"
        review_targets = () if promo else ("reference", "script", "sample")
        for target in review_targets:
            current = self.snapshot(target)
            if target == "reference" and self.data["references"] and current is None:
                return action("set-reference", target, "Restore or replace the missing reference files")
            if current is None and reviews[target]["stale"]:
                return action("replace-artifact", target, "Restore or replace the previously reviewed file")
            if current is not None and reviews[target]["status"] != "approved":
                return action("approve", target, "Review the current inputs")
        for segment in self.segments:
            if not self.segment_ready(segment):
                return action("register-segment", segment["id"], "Register the current rendered video")
        try:
            timeline(self.segments, self.data["durationSec"])
        except ValueError as exc:
            return action("register-segment", None, str(exc))
        plan = self.data["audioPlan"]
        if plan and self.digest(plan) is None:
            return action("restore-audio-plan", "master", "Restore the registered audio plan", path=plan)
        targets = [] if promo else [item["id"] for item in self.segments]
        for target in [*targets, "master"]:
            if target == "master" and self.master_needs_build():
                return action("assemble", target, "Build the master from the current timeline")
            if promo:
                checks = qa["targets"].get(target, {})
                if not any(checks.get(k, {}).get("status") == "passed" for k in ("promo-qa", "qc")):
                    return action("record-qa", target, "Check the encoded master", kind="promo-qa")
                return action("done", target, "Technical QC passed. Watch and listen at 1x before delivery.")
            for kind, record in qa["targets"].get(target, {}).items():
                if record["status"] not in ("passed", "n/a"):
                    return action("record-qa", target, record["status"], kind=kind)
            if target == "master" and "qc" not in qa["targets"].get(target, {}):
                return action("record-qa", target, "Run the technical QC scan on the master", kind="qc")
            if reviews[target]["status"] != "approved":
                return action("approve", target, "Review the current render")
        return action("done", None, "All recorded inputs and renders have current approvals and QA")

    def status(self):
        reviews = {target: self.review_status(target)
                   for target in (*REVIEW_TARGETS, *(item["id"] for item in self.segments))}
        qa = self.qa_status()
        return {"mode": self.data["mode"], "title": self.data["title"], "segmentCount": len(self.segments),
                "readyCount": sum(self.segment_ready(item) for item in self.segments),
                "approvals": reviews, "qa": qa, "nextAction": self.next_action(reviews, qa)}

    def set_reference(self, args):
        record = {**file_record(args.path), "role": args.role, "notes": args.notes}
        references = self.data["references"]
        references[:] = [item for item in references if (item["path"], item["role"]) != (record["path"], args.role)]
        references.append(record)
        references.sort(key=lambda item: (item["role"], item["path"]))
        return record

    def register_segment(self, args):
        if not args.id.strip() or args.id in REVIEW_TARGETS:
            raise ValueError(f"Invalid or reserved segment id: {args.id!r}")
        start, end = validate_span(args.start, args.end)
        others = [item for item in self.segments if item["id"] != args.id]
        for item in others:
            overlap = min(end, item["endSec"]) - max(start, item["startSec"])
            if overlap > TIME_EPSILON:
                raise ValueError(f"Segment {args.id} overlaps {item['id']}")
        previous = next((item for item in self.segments if item["id"] == args.id), {})
        record = {**previous, "id": args.id, "startSec": start, "endSec": end,
                  "tool": args.tool, "hook": args.hook}
        for key, value in (("handoffIn", args.handoff_in), ("handoffOut", args.handoff_out)):
            if value is not None:
                record[key] = value
        if args.video is not None:
            video = file_record(args.video)
            record.update(videoPath=video["path"], sha256=video["sha256"])
        self.update_sources(record, args)
        self.segments[:] = sorted([*others, record], key=lambda item: item["startSec"])
        return record

    def update_sources(self, record, args):
        if args.storyboard is not None:
            record["storyboard"] = file_record(args.storyboard)["path"]
        if args.composition_source is not None:
            root = args.composition_source.resolve()
            if not composition_engine(root):
                raise ValueError(f"No OneCut or Remotion composition in {root}")
            record["compositionSource"] = str(root)
        if args.asset_source is not None:
            record["assetSources"] = [file_record(path)["path"] for path in args.asset_source]
        if args.text_free is not None:
            record["textFree"] = args.text_free

    def register_sample(self, args):
        record = self.data.setdefault("sample", {})
        self.update_sources(record, args)
        if args.final_fps is not None:
            if not math.isfinite(args.final_fps) or args.final_fps <= 0:
                raise ValueError("final-fps must be positive")
            self.data["finalFps"] = args.final_fps
        if args.audio_plan:
            self.data["audioPlan"] = file_record(args.audio_plan)["path"]
        if args.video:
            self.data["artifactPaths"]["sample"] = file_record(args.video)["path"]
        return record

    def review_snapshot(self, target, path):
        if path:
            if target not in ARTIFACTS:
                raise ValueError("--path is only supported for script, sample or master")
            path = str(path.resolve())
            if self.digest(path) is None:
                raise ValueError(f"File does not exist: {path}")
        snapshot = self.snapshot(target, path)
        if snapshot is None:
            raise ValueError(f"No complete inputs available for {target}")
        if path:
            self.data["artifactPaths"][target] = path
        return snapshot

    def approve(self, args):
        if not args.evidence.strip():
            raise ValueError("Approval evidence must be non-empty")
        self.review_snapshot(args.target, args.path)
        record = {"evidence": args.evidence, "snapshot": self.review_inputs(args.target)}
        self.approvals[args.target] = record
        return record

    def record_qa(self, args):
        if args.target in ("reference", "script"):
            raise ValueError("QA target must be sample, a segment id or master")
        report = file_record(args.report)
        snapshot = self.review_snapshot(args.target, args.path)
        if args.target == "master" and not snapshot["master"]:
            raise ValueError("Master QA requires a rendered master file")
        record = {"passed": args.passed == "true", "report": report, "summary": args.summary, "snapshot": snapshot}
        promo = self.data["mode"] == "promo"
        if promo:
            inputs = self.promo_inputs(args.target)
            record["inputs"] = inputs
        try:
            evidence = read_json(args.report)
            if record["passed"]:
                validate_report(args.kind, evidence)
                if promo and args.kind in ("promo-qa", "qc"):
                    measured = evidence.get("promo_qa", {})
                    if measured.get("inputs") != inputs:
                        raise ValueError("Promo inputs differ from current target")
                    extras = measured.get("extraInputs", {})
                    if any(self.digest(path) != sha for path, sha in extras.items()):
                        raise ValueError("QA input changed since measurement")
                    record["extraInputs"] = extras
                    for directory, digest in inputs["compositions"].items():
                        validate_composition(composition_engine(Path(directory)),
                                             measured.get("engineChecks", {}).get(directory), digest,
                                             self.composition_text_free(args.target, directory))
        except (ValueError, AttributeError, TypeError) as exc:
            record.update(passed=False, error=str(exc))
        self.qa.setdefault(args.target, {})[args.kind] = record
        return record


def run(args):
    project = args.project.resolve()
    path = project / "state.json"
    if args.command == "init":
        duration = seconds(args.duration) if args.duration is not None else None
        if duration == 0 or not args.title.strip():
            raise ValueError("A non-empty title and a positive duration if supplied are required")
        plan = str(args.audio_plan.resolve()) if args.audio_plan else None
        data = {"schemaVersion": 1, "mode": args.mode, "title": args.title, "durationSec": duration,
                "audioPlan": plan, "references": [], "segments": [], "artifactPaths": {}, "approvals": {}, "qa": {}}
        project.mkdir(parents=True, exist_ok=True)
        with state_lock(project):
            if path.exists():
                raise ValueError(f"State already exists: {path}")
            atomic_json(path, data)
        return {"statePath": str(path), **data}
    if args.command in ("status", "next", "manifest", "qa-inputs"):
        state = ProjectState.load(path)
        if args.command == "qa-inputs":
            snapshot = state.promo_inputs(args.target)
            if args.out.exists():
                raise ValueError("Capture QA inputs at a new path")
            atomic_json(args.out, snapshot)
            return snapshot
        if args.command != "manifest":
            status = state.status()
            return status if args.command == "status" else {"nextAction": status["nextAction"]}
        manifest = state.manifest()
        protected = [path, project / ".state.lock", state.data["audioPlan"], *state.data["artifactPaths"].values(),
                     *(item["videoPath"] for item in manifest["segments"]), *(item["path"] for item in state.data["references"]),
                     *(record["report"]["path"] for checks in state.qa.values() for record in checks.values()),
                     *(item for candidates in ARTIFACTS.values() for item in candidates)]
        if args.out.resolve() in {(project / item).resolve() for item in protected if item}:
            raise ValueError("Manifest output would overwrite a project input file")
        atomic_json(args.out, manifest)
        return manifest
    with state_lock(project):
        state = ProjectState.load(path)
        result = getattr(state, args.command.replace("-", "_"))(args)
        atomic_json(path, state.data)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="JSON output (also the default)")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("init", "status", "next", "set-reference", "register-sample", "register-segment", "record-qa", "approve", "manifest", "qa-inputs"):
        sub = commands.add_parser(command)
        sub.add_argument("--project", required=True, type=Path)
        sub.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
        if command == "init":
            sub.add_argument("--mode", required=True, choices=MODES)
            sub.add_argument("--title", required=True)
            sub.add_argument("--duration", type=float)
            sub.add_argument("--audio-plan", type=Path)
        elif command == "set-reference":
            sub.add_argument("--path", required=True, type=Path)
            sub.add_argument("--role", required=True, choices=ROLES)
            sub.add_argument("--notes", required=True)
        elif command == "register-segment":
            sub.add_argument("--id", required=True)
            sub.add_argument("--start", required=True, type=float)
            sub.add_argument("--end", required=True, type=float)
            sub.add_argument("--tool", required=True, choices=TOOLS)
            sub.add_argument("--hook", required=True)
            sub.add_argument("--handoff-in")
            sub.add_argument("--handoff-out")
            sub.add_argument("--video", type=Path)
        elif command in ("approve", "record-qa"):
            sub.add_argument("--target", required=True)
            sub.add_argument("--path", type=Path, help="Override the script, sample or master artifact path")
            if command == "approve":
                sub.add_argument("--evidence", required=True)
            else:
                sub.add_argument("--kind", required=True, choices=QA_KINDS)
                sub.add_argument("--passed", required=True, choices=("true", "false"))
                sub.add_argument("--report", required=True, type=Path)
                sub.add_argument("--inputs", type=Path, help="Snapshot captured immediately before review")
                sub.add_argument("--summary", default="")
        elif command == "register-sample":
            sub.add_argument("--audio-plan", type=Path)
            sub.add_argument("--final-fps", type=float, help="Approved delivery rate, default 60")
            sub.add_argument("--video", type=Path)
        elif command == "qa-inputs":
            sub.add_argument("--target", required=True)
            sub.add_argument("--out", required=True, type=Path)
        elif command == "manifest":
            sub.add_argument("--out", required=True, type=Path)

        if command in ("register-segment", "register-sample"):
            sub.add_argument("--storyboard", type=Path, help="Local beat table for a sample excerpt or segment")
            sub.add_argument("--composition-source", type=Path, help="OneCut or Remotion project directory")
            sub.add_argument("--asset-source", action="append", type=Path, help="Repeat for each input asset or script")
            sub.add_argument("--text-free", action=argparse.BooleanOptionalAction, default=None,
                             help="Declare there is no typography, UI or reading task")

    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    args = parser.parse_args()
    try:
        result = run(args)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return int(args.command == "record-qa" and "error" in result)


if __name__ == "__main__":
    sys.exit(main())
