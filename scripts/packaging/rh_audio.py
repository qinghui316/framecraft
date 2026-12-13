#!/usr/bin/env python3
"""Suno V6 via RunningHub CN. Only bgm/sfx without --dry-run incur charges."""

import argparse
import json
import os
from pathlib import Path
import sys
import time
import urllib.request

HOST = "https://www.runninghub.cn"
APPS = {"bgm": "2131693755437768706", "sfx": "2131693155992039425"}
NOTES = "C C# D D# E F F# G G# A A# B".split()
FORMATS = ("mp3", "m4a", "wav")


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--info", choices=APPS)
    commands = parser.add_subparsers(dest="mode")
    bgm = commands.add_parser("bgm")
    sfx = commands.add_parser("sfx")
    for p in (parser, bgm, sfx):
        p.add_argument("--api-key", default=argparse.SUPPRESS)
        p.add_argument("--webapp-id", default=argparse.SUPPRESS)
    for p in (bgm, sfx):
        p.add_argument("--prompt", required=True, type=str.strip)
        p.add_argument("--format", choices=FORMATS, default="mp3")
        p.add_argument("--instance-type", choices=("default", "plus"), default="default")
        p.add_argument("-o", "--output", required=True, type=Path)
        p.add_argument("--dry-run", action="store_true", help="Print request offline")
    bgm.add_argument("--instrumental", choices=("true", "false"), default="true")
    bgm.add_argument("--variety", choices=("off", "normal", "high", "extra", "max"), default="normal")
    bgm.add_argument("--style-weight", type=float, default=0.65)
    sfx.add_argument("--sound-type", choices=("one-shot", "loop"), default="one-shot")
    sfx.add_argument("--bpm", type=int)
    sfx.add_argument("--key", choices=NOTES + [note + "m" for note in NOTES],
                     help="Musical key, use sharps (e.g. C#, D#m)")
    args = parser.parse_args(argv)
    if bool(args.mode) == bool(args.check or args.info):
        parser.error("choose one of --check, --info, bgm or sfx")
    if not args.check:
        args.webapp_id = getattr(args, "webapp_id", APPS[args.mode or args.info])
        if not args.webapp_id.isascii() or not args.webapp_id.isdigit():
            parser.error("--webapp-id must contain digits only")
    if args.mode and not args.prompt:
        parser.error("--prompt cannot be empty")
    if args.mode == "bgm" and not 0 <= args.style_weight <= 1:
        parser.error("--style-weight must be in 0..1")
    if args.mode == "sfx" and args.bpm is not None and not 1 <= args.bpm <= 300:
        parser.error("--bpm must be in 1..300")
    return args


def payload(args):
    if args.mode == "bgm":
        fields = [("14", "text", args.prompt), ("62", "make_instrumental", args.instrumental),
                  ("62", "variety", args.variety), ("62", "styleWeight", args.style_weight),
                  ("62", "audioFormat", args.format)]
    else:
        fields = [("11", "value", args.prompt), ("1", "soundType", args.sound_type),
                  ("1", "bpm", args.bpm), ("1", "musicalKey", args.key),
                  ("1", "audioFormat", args.format)]
    nodes = [{"nodeId": node, "fieldName": name, "fieldValue": str(value)}
             for node, name, value in fields if value is not None]
    return {"nodeInfoList": nodes, "instanceType": args.instance_type}


def api_key(args):
    key = getattr(args, "api_key", None) or os.getenv("RUNNINGHUB_API_KEY")
    path = Path.home() / ".config/runninghub/api-key.txt"
    if not key and path.is_file():
        key = path.read_text(encoding="utf-8-sig")
    if not key or not key.strip():
        raise RuntimeError("Set RUNNINGHUB_API_KEY or supply --api-key")
    return key.strip()


def request(path, body=None, key=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(HOST + path, data, headers)
    with urllib.request.urlopen(req, timeout=60) as response:
        result = json.load(response)
    if result.get("code") not in (None, 0, "0"):
        raise RuntimeError(f"RunningHub error {result['code']}")
    return result.get("data") or result


def account(key):
    data = request("/uc/openapi/accountStatus", {"apikey": key})
    if "remainMoney" not in data and "remainPoint" not in data:
        raise RuntimeError("Missing account balance")
    return data


def check(data):
    points = data.get("remainPoint", 0)
    balance = data.get("remainMoney", "0")
    ready = float(points or 0) > 0 or float(balance or 0) > 0
    return {"status": "ready" if ready else "no_balance", "api_type": data.get("apiType"),
            "points": points, "balance": balance, "currency": data.get("currency", "CNY"),
            "coins": data.get("remainCoins", "0"), "running_tasks": data.get("currentTaskCounts", "0")}


def snapshot(key):
    data = account(key)
    return {name: data.get(name) for name in ("remainPoint", "remainMoney")}


def poll(key, task_id):
    deadline = time.monotonic() + 1200
    while time.monotonic() < deadline:
        time.sleep(5)
        result = request("/openapi/v2/query", {"taskId": task_id}, key)
        if result.get("status") in ("SUCCESS", "FAILED", "CANCELED", "CANCELLED"):
            return result
    raise RuntimeError(f"Query timed out for task {task_id}")


def download(results, output, fmt, files):
    urls = [(item.get("url") or item.get("outputUrl"), item.get("outputType"))
            for item in results if item.get("url") or item.get("outputUrl")]
    if not urls:
        raise RuntimeError("No audio returned")
    for i, (url, kind) in enumerate(urls, 1):
        if not url.startswith(("https://", "http://")):
            raise RuntimeError("Invalid download URL")
        with urllib.request.urlopen(url, timeout=300) as response:
            audio = response.read()
        if not audio:
            raise RuntimeError("Empty audio download")
        ext = Path(url.split("?")[0]).suffix.lower().lstrip(".")
        if audio.startswith(b"fLaC"):
            ext = "flac"
        elif ext not in (*FORMATS, "flac"):
            ext = (kind or "").lower()
            if ext not in (*FORMATS, "flac"):
                ext = fmt
        number = f"-{i}" if len(urls) > 1 else ""
        path = output.with_name(f"{output.stem}{number}.{ext}")
        path.write_bytes(audio)
        files.append(str(path))


def encode(value, key):
    text = json.dumps(value, ensure_ascii=False, indent=2)
    return text.replace(key, "[redacted]") if key else text


def generate(args, key, body):
    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    receipt = output.with_suffix(".receipt.json")
    record = {"webappId": args.webapp_id, "inputs": body, "before": snapshot(key),
              "after": None, "usage": None, "files": []}
    # Submit once. Keep the ID even if polling or a later download fails.
    task = request(f"/openapi/v2/run/ai-app/{args.webapp_id}", body, key)
    if not task.get("taskId"):
        raise RuntimeError(f"No taskId returned (code {task.get('errorCode')}). Check task history before retrying.")
    record["taskId"] = str(task["taskId"])
    receipt.write_text(encode(record, key), encoding="utf-8")
    try:
        result = poll(key, record["taskId"])
        record.update(status=result["status"], usage=result.get("usage"))
        if result["status"] != "SUCCESS":
            raise RuntimeError(f"Task {record['taskId']} {result['status']} (code {result.get('errorCode')})")
        download(result.get("results") or [], output, args.format, record["files"])
    finally:
        try:
            record["after"] = snapshot(key)
        finally:
            receipt.write_text(encode(record, key), encoding="utf-8")
    return record


def main(argv=None):
    args = parse_args(argv)
    key = None
    try:
        if args.mode:
            body = payload(args)
            if args.dry_run:
                print(encode({"webappId": args.webapp_id, **body}, getattr(args, "api_key", None)))
                return 0
        key = api_key(args)
        if args.check:
            result = check(account(key))
        elif args.info:
            info = request(f"/api/webapp/apiCallDemo?apiKey={urllib.request.quote(key, safe='')}"
                           f"&webappId={args.webapp_id}")
            if not info.get("nodeInfoList"):
                raise RuntimeError("No editable nodes returned")
            result = {"webappId": args.webapp_id, "nodeInfoList": info["nodeInfoList"]}
        else:
            result = generate(args, key, body)
        print(encode(result, key))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        # Network errors may include the authenticated URL.
        message = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print(encode({"status": "error", "message": message}, key), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
