"""Shared evidence contract for promo QA, project state and final assembly."""

import hashlib
import json
import os
import re
from pathlib import Path

SPECIAL = ("probe", "legible", "promo-qa")
GENERATED = {".om", ".git", "node_modules", "out", "review", "dist", "__pycache__", ".cache", ".remotion"}


def file_sha256(path):
    with Path(path).open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def source_files(root):
    """Hash source and local assets. Render and QA outputs belong outside these inputs."""
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in GENERATED)
        for name in sorted(names):
            yield Path(folder) / name


def composition_engine(root):
    if not root or not root.is_dir():
        return None
    html = root / "index.html"
    if html.is_file():
        try:
            body = html.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            body = ""
        if re.search(r'data-composition-id|window\.__seek|OM\.mount', body):
            return "onecut"
    package = root / "package.json"
    if package.is_file():
        try:
            config = json.loads(package.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if isinstance(config, dict) and any(isinstance(config.get(key), dict) and "remotion" in config[key]
                                            for key in ("dependencies", "devDependencies")):
            if any((root / "src").rglob("*.tsx")):
                return "remotion"
    return None


def project_digest(root):
    if not root.is_dir():
        return None
    digest = hashlib.sha256()
    for path in source_files(root):
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(bytes.fromhex(file_sha256(path)))
    return digest.hexdigest()


def failure_fields(value, prefix=""):
    """Read both FrameCraft verdicts and native OneCut nested findings."""
    issues = []
    if isinstance(value, list):
        for i, item in enumerate(value):
            issues.extend(failure_fields(item, f"{prefix}[{i}]"))
    elif isinstance(value, dict):
        for key, item in value.items():
            field = f"{prefix}.{key}" if prefix else key
            if ((key in ("ok", "passed", "overall_pass") and item is not True)
                    or (key in ("exit", "exitCode", "exit_code", "returncode", "returnCode", "return_code") and item != 0)
                    or (key in ("severity", "status", "level") and str(item).lower() in
                        ("fail", "failed", "error", "needs_fix"))
                    or (key in ("failures", "errors", "error") and item)):
                issues.append(field)
            else:
                issues.extend(failure_fields(item, field))
    return issues


def validate_report(kind, report, *, directory=None):
    if not isinstance(report, dict) or not report:
        raise ValueError("Expected a non-empty JSON report")
    if kind in ("promo-qa", "qc") and "promo_qa" in report:
        # Native QA and optional stillness findings are advisory, including nested failures.
        qa = report["promo_qa"]
        if (report.get("overall_pass") is not True or report.get("failures")
                or report.get("true_peak_pass") is False or not isinstance(qa, dict)
                or qa.get("ok") is not True or qa.get("failures")):
            raise ValueError("Failed promo technical checks")
        return
    if kind == "promo-qa":
        raise ValueError("Missing promo QA report")
    issues = failure_fields(report)
    if issues:
        raise ValueError("Failed evidence: " + ", ".join(issues))
    if kind == "probe":
        if not report.get("samples"):
            raise ValueError("Probe has no samples")
    elif kind == "legible":
        if (report.get("ok") is not True or not report.get("samples") or not report.get("words")
                or report.get("covers") != [] or report.get("failures") != []
                or any(not isinstance(word, dict) or not word.get("word") or word.get("px", 0) < 24
                       or word.get("squash", 0) < 0.6 or word.get("inFrame") is False for word in report["words"])):
            raise ValueError("Legible requires sampled projected text without occlusions or failures")
    elif kind == "av" and "audio" in report:
        if report["audio"].get("status") not in ("passed", "n/a", "skipped"):
            raise ValueError("Invalid AV result")
    elif not any(report.get(k) is True for k in ("passed", "overall_pass", "ok")):
        raise ValueError("Report has no positive verdict")


def validate_composition(engine, report, digest, text_free, *, directory=None):
    if not isinstance(report, dict):
        raise ValueError("Missing composition measurements")
    if engine == "onecut":
        check = report.get("check", {})
        if check.get("exitCode") != 0 or not isinstance(check.get("result"), list) or failure_fields(check):
            raise ValueError("OneCut layout or determinism check failed or missing")
    elif engine == "remotion":
        if (not all(report.get(key) is True for key in ("ok", "seek", "layout"))
                or report.get("compositionSha256") != digest
                or failure_fields({k: v for k, v in report.items() if k != "probe"})):
            raise ValueError("Remotion seek/layout measurements missing or for a different composition")
    else:
        raise ValueError("Missing OneCut or Remotion composition")
    if not text_free:
        validate_report("legible", report.get("legible"))


def storyboard_starts(path):
    # First column of the director's beat table, seconds or mm:ss with decimals.
    stamp = r"(?:\d+:)?\d+(?:\.\d+)?"
    spans = re.findall(rf"^\s*\|\s*({stamp})\s*[–—~-]\s*({stamp})\s*s?\s*\|",
                       path.read_text(encoding="utf-8-sig"), re.M)
    def seconds(stamp):
        result = 0.0
        for part in stamp.split(":"):
            result = result * 60 + float(part)
        return result
    beats = [(seconds(start), seconds(end)) for start, end in spans]
    last = 0.0
    for start, end in beats:
        if abs(start - last) > 0.001 or end <= start:
            raise ValueError("Storyboard beat times must be contiguous from zero")
        last = end
    if not beats:
        raise ValueError("Storyboard requires time ranges in the first table column")
    return beats
