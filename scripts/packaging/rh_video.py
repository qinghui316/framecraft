#!/usr/bin/env python3
"""RunningHub CN video. Preview offline by default. Check points and obtain
explicit paid-shot approval before --yes. --dry-run always prevents submission.
"""

import argparse
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import time
from urllib.parse import quote, urlsplit
import urllib.request

HOST = "https://www.runninghub.cn"
APPS = {
    "seedance-ref": "2085862840757481473",
    "seedance-i2v": "2097521680343191554",
    "happywan-ref": "2130464009592856578",
    "happywan-i2v": "2130540806846107649",
}
# The complete slot list drives both validation and clearing community examples.
SLOTS = {
    "seedance-ref": {"image": ("4:image",), "video": ("2:file",)},
    "seedance-i2v": {"first_frame": ("3:image",), "last_frame": ("4:image",)},
    "happywan-ref": {"image": ("2:image", "3:image", "4:image", "6:image", "30:image"),
                     "video": ("18:file",), "audio": ("22:audio",)},
    "happywan-i2v": {"first_frame": ("2:image",), "last_frame": ("3:image",)},
}
RATIOS = ("adaptive", "16:9", "9:16", "4:3", "3:4", "1:1", "21:9")
SEEDANCE_RES = ("480p", "720p", "native1080p", "1080p", "2k", "4k")
HAPPYWAN_RES = ("480p", "720p", "1080p")
FORMATS = ("mp4", "mov", "webm")


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--info", choices=APPS)
    commands = parser.add_subparsers(dest="mode")
    for mode in (None, *APPS):
        p = commands.add_parser(mode, allow_abbrev=False) if mode else parser
        p.add_argument("--api-key", default=argparse.SUPPRESS)
        p.add_argument("--webapp-id", default=argparse.SUPPRESS)
        p.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS,
                       help="Preview offline even with --yes")
        if p is parser:
            continue
        seedance = mode.startswith("seedance")
        durations = ("-1", *map(str, range(4, 31))) if seedance else ("auto", *map(str, range(2, 46)))
        p.add_argument("--duration", choices=durations, default="5")
        p.add_argument("--resolution", choices=SEEDANCE_RES if seedance else HAPPYWAN_RES,
                       default="720p")
        if mode == "seedance-ref":
            p.add_argument("--ratio", choices=RATIOS, default="adaptive")
        elif mode == "seedance-i2v":
            p.add_argument("--generate-audio", choices=("true", "false"), default="false")
        else:
            p.add_argument("--aspect-ratio", choices=RATIOS, default="adaptive")
        for name in SLOTS[mode]:
            p.add_argument("--" + name.replace("_", "-"), action="append", type=Path,
                           required=name == "first_frame", default=[], metavar="FILE")
        p.add_argument("--prompt", default="", type=str.strip)
        p.add_argument("--instance-type", choices=("default", "plus"), default="default")
        p.add_argument("-o", "--output", type=Path, help="Output video path (required for submission)")
        p.add_argument("--yes", action="store_true",
                       help="Upload and spend points ONLY after explicit user approval for this shot")
    args = parser.parse_args(argv)
    args.dry_run = getattr(args, "dry_run", False)
    if bool(args.mode) == bool(args.check or args.info) or (args.dry_run and not args.mode):
        parser.error("choose --check, --info or one video mode (preview only applies to video modes)")
    if args.check:
        return args
    args.webapp_id = getattr(args, "webapp_id", APPS[args.mode or args.info])
    if not args.webapp_id.isascii() or not args.webapp_id.isdigit():
        parser.error("--webapp-id must contain digits only")
    if args.info:
        return args
    if args.yes and not args.dry_run and not args.output:
        parser.error("submission requires --output")
    args.media = {}
    for name, slots in SLOTS[args.mode].items():
        paths = getattr(args, name)
        option = "--" + name.replace("_", "-")
        if len(paths) > len(slots):
            parser.error(f"{option} accepts at most {len(slots)} file(s)")
        for slot, path in zip(slots, paths):
            path = path.expanduser()
            if not path.is_file():
                parser.error(f"{option} file not found: {path}")
            args.media[slot] = path
    if not args.media and not args.prompt:
        parser.error("provide a reference file or --prompt")
    return args


def payload(args, media):
    fields = {slot: media.get(slot, "None") for slots in SLOTS[args.mode].values() for slot in slots}
    node = {"seedance-ref": "5", "seedance-i2v": "7"}.get(args.mode, "1")
    prompt = "29:text" if args.mode == "happywan-ref" else f"{node}:prompt"
    fields[prompt] = args.prompt
    if args.mode == "seedance-ref":
        fields["5:ratio"] = args.ratio
    elif args.mode == "seedance-i2v":
        fields["7:generateAudio"] = args.generate_audio
    else:
        fields["1:aspectRatio"] = args.aspect_ratio
    fields[f"{node}:duration"] = args.duration
    fields[f"{node}:resolution"] = args.resolution
    nodes = []
    for slot, value in fields.items():
        node, name = slot.split(":")
        nodes.append({"nodeId": node, "fieldName": name, "fieldValue": str(value)})
    return {"nodeInfoList": nodes, "instanceType": args.instance_type}


def api_key(args):
    key = getattr(args, "api_key", None) or os.getenv("RUNNINGHUB_API_KEY")
    path = Path.home() / ".config/runninghub/api-key.txt"
    if not key and path.is_file():
        try:
            key = path.read_text(encoding="utf-8-sig")
        except PermissionError:
            raise RuntimeError("Cannot read the RunningHub key file") from None
    if not key or not key.strip():
        raise RuntimeError("Set RUNNINGHUB_API_KEY or supply --api-key")
    return key.strip()


def encode(value, key):
    # Sanitize before JSON escaping. Signed URLs may also occur inside prompts and usage.
    def clean(item):
        if isinstance(item, dict):
            return {clean(k): clean(v) for k, v in item.items()
                    if k.lower().replace("_", "") not in ("apikey", "authorization", "signature")}
        if isinstance(item, list):
            return [clean(v) for v in item]
        if isinstance(item, str):
            item = re.sub(r"""(?i)((?:https?|wss?)://[^\s?#"']+)[?#][^\s"']*""", r"\1", item)
            if key:
                item = item.replace(quote(key, safe=""), "[redacted]").replace(key, "[redacted]")
        return item

    return json.dumps(clean(value), ensure_ascii=False, indent=2)


def response_data(req, timeout=60):
    with urllib.request.urlopen(req, timeout=timeout) as response:
        result = json.load(response)
    if not isinstance(result, dict) or result.get("code") not in (None, 0, "0"):
        raise RuntimeError("RunningHub request failed")
    data = result.get("data", result)
    if not isinstance(data, dict):
        raise RuntimeError("Invalid RunningHub response")
    return data


def request(path, body=None, key=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(body).encode() if body is not None else None
    return response_data(urllib.request.Request(HOST + path, data, headers))


def account(key):
    data = request("/uc/openapi/accountStatus", {"apikey": key})
    if "remainPoint" not in data or "remainMoney" not in data:
        raise RuntimeError("Missing account balance")
    return {k: data[k] for k in ("remainPoint", "remainMoney", "apiType", "remainCoins")
            if k in data}


def upload(path, key):
    boundary = secrets.token_hex(24)
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    filename = re.sub(r'["\r\n\\]', "_", path.name)
    prefix = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="apiKey"\r\n\r\n{key}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="fileType"\r\n\r\ninput\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode()
    body = b"".join((prefix, path.read_bytes(), f"\r\n--{boundary}--\r\n".encode()))
    req = urllib.request.Request(HOST + "/task/openapi/upload", body,
                                 {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    name = response_data(req, timeout=120).get("fileName")
    if not isinstance(name, str) or not name.strip() or name == "None":
        raise RuntimeError("Upload did not return a fileName")
    return name


def poll(key, task_id):
    deadline = time.monotonic() + 1800
    while (remaining := deadline - time.monotonic()) > 0:
        time.sleep(min(8, remaining))
        if time.monotonic() >= deadline:
            break
        result = request("/openapi/v2/query", {"taskId": task_id}, key)
        if result.get("status") in ("SUCCESS", "FAILED", "CANCELED", "CANCELLED"):
            return result
    raise RuntimeError(f"Query timed out for task {task_id}")


def download(results, output, files):
    videos = []
    for item in results:
        url = item.get("url") or item.get("outputUrl")
        if not url:
            continue
        parsed = urlsplit(url)
        ext = Path(parsed.path).suffix.lower().lstrip(".")
        if not ext:
            ext = (item.get("outputType") or "").lower().split("/")[-1]
        if ext in FORMATS and parsed.scheme in ("https", "http") and parsed.hostname:
            videos.append((url, ext))
    if not videos:
        raise RuntimeError("No supported video returned")
    for i, (url, ext) in enumerate(videos, 1):
        number = f"-{i}" if len(videos) > 1 else ""
        path = output.with_name(f"{output.stem}{number}.{ext}")
        with urllib.request.urlopen(url, timeout=300) as response, path.open("xb") as video:
            try:
                shutil.copyfileobj(response, video)
                if not video.tell():
                    raise RuntimeError("Empty video download")
            except Exception:
                video.close()
                path.unlink()
                raise
        files.append(str(path))


def generate(args, key):
    if not args.yes or args.dry_run:
        raise RuntimeError("Explicit paid-shot approval required")
    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    receipt = output.with_suffix(".receipt.json")
    if receipt.exists() or output.exists():
        raise RuntimeError("Output or receipt exists. Check the previous task before submitting.")
    record = {"webappId": args.webapp_id, "before": account(key), "after": None,
              "usage": None, "files": [], "taskId": None}
    media = {slot: upload(path, key) for slot, path in args.media.items()}
    body = payload(args, media)
    record.update(inputs=body, status="SUBMITTING")
    # Reserve the receipt before the single paid request. Never retry an ambiguous submission.
    with receipt.open("x", encoding="utf-8") as f:
        f.write(encode(record, key))
    try:
        task = request(f"/openapi/v2/run/ai-app/{args.webapp_id}", body, key)
        if not task.get("taskId"):
            raise RuntimeError("No taskId. Check RunningHub task history before retrying.")
        record.update(taskId=str(task["taskId"]), status="SUBMITTED")
        receipt.write_text(encode(record, key), encoding="utf-8")
        result = poll(key, record["taskId"])
        record.update(status=result["status"], usage=result.get("usage"))
        if result["status"] != "SUCCESS":
            raise RuntimeError(f"Task {record['taskId']} {result['status']}")
        download(result.get("results") or [], output, record["files"])
    finally:
        try:
            record["after"] = account(key)
        finally:
            receipt.write_text(encode(record, key), encoding="utf-8")
    return record


def main(argv=None):
    args = parse_args(argv)
    key = getattr(args, "api_key", None) or os.getenv("RUNNINGHUB_API_KEY")
    try:
        if args.mode and (args.dry_run or not args.yes):
            result = {"preview": True, "webappId": args.webapp_id, **payload(args, args.media),
                      "uploads": [str(path) for path in args.media.values()]}
        else:
            key = api_key(args)
            if args.check:
                result = account(key)
                ready = any(float(result[k] or 0) > 0 for k in ("remainPoint", "remainMoney"))
                result["status"] = "ready" if ready else "no_balance"
            elif args.info:
                info = request(f"/api/webapp/apiCallDemo?apiKey={quote(key, safe='')}"
                               f"&webappId={args.webapp_id}")
                if not info.get("nodeInfoList"):
                    raise RuntimeError("No editable nodes returned")
                result = {"webappId": args.webapp_id, "nodeInfoList": info["nodeInfoList"]}
            else:
                result = generate(args, key)
        print(encode(result, key))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        message = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print(encode({"status": "error", "message": message}, key), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
