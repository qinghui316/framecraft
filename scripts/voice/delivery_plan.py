"""Read and validate an Agent-authored semantic delivery plan; never call an API."""
import hashlib
import json
import math
import os
import re

import common as C

FILENAME = "delivery-plan.json"
DEFAULTS = {"rate": 1.2, "pitch": 1.0, "volume": 50, "seed": 0}
CONTROL_TAGS = {
    "sad", "amazed", "deep and loud shouting", "trembling", "angry", "excited",
    "sarcastic", "curious", "like dracula", "bored", "tired", "scornful",
    "shouting", "asmr", "panicked", "mischievously", "empathetic", "whispers",
    "reluctantly", "crying", "serious", "very slowly", "very fast",
}
SENTENCE_END = r"[。！？!?…][”」』）)\"']*\s*$"


def squash(text):
    return re.sub(r"\s+", "", text)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def params(value, where):
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError(where + " 只接受 rate、pitch、volume、seed")
    for key, val in value.items():
        lo, hi = {"rate": (.5, 2.0), "pitch": (.5, 2.0), "volume": (0, 100), "seed": (0, 65535)}[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or not lo <= val <= hi:
            raise ValueError(f"{where}.{key} 必须在 {lo}–{hi} 内")
        if key in ("volume", "seed") and not isinstance(val, int):
            raise ValueError(f"{where}.{key} 必须是整数")
    return dict(value)


def tag_text(text, rules):
    """Explicit sentence-start tags only; no implicit carry or question tags."""
    if not isinstance(rules, list):
        raise ValueError("tags 必须是规则数组")
    spots = {}
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) - {"at", "tag", "n"}:
            raise ValueError("标签规则只接受 at、tag、n")
        at, tag, occurrence = rule.get("at"), rule.get("tag"), rule.get("n", 1)
        if not isinstance(at, str) or not at or not isinstance(tag, str) or tag not in {f"[{t}]" for t in CONTROL_TAGS}:
            raise ValueError("标签必须提供原文锚点 at 和模型支持的控制标签 tag")
        if isinstance(occurrence, bool) or not isinstance(occurrence, int) or occurrence < 1:
            raise ValueError("标签 n 必须是正整数")
        pos, start = -1, 0
        for _ in range(occurrence):
            pos = text.find(at, start)
            if pos < 0:
                raise ValueError(f"标签锚点没有匹配：{at}（第 {occurrence} 次）")
            start = pos + len(at)
        before = text[:pos].rstrip()
        if before and not re.search(SENTENCE_END, before):
            raise ValueError(f"标签必须放在整句开头：{at}")
        if pos in spots:
            raise ValueError(f"同一句开头不能叠加控制标签：{at}")
        spots[pos] = tag
    for pos in sorted(spots, reverse=True):
        text = text[:pos] + spots[pos] + text[pos:]
    return text


def load(workdir):
    path = os.path.join(workdir, FILENAME)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig") as f:
        plan = json.load(f)
    if not isinstance(plan, dict) or type(plan.get("version")) is not int or plan["version"] != 1:
        raise ValueError("delivery-plan.json 需要 version: 1")
    if set(plan) - {"version", "defaults", "gap", "groups"}:
        raise ValueError("delivery-plan.json 含有未支持的字段")
    defaults = {**DEFAULTS, **params(plan.get("defaults", {}), "defaults")}
    gap = plan.get("gap", .3)
    if isinstance(gap, bool) or not isinstance(gap, (int, float)) or not math.isfinite(gap) or not 0 <= gap <= 5:
        raise ValueError("gap 必须是 0–5 秒的数值")
    groups = plan.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("delivery-plan.json 的 groups 不能为空")
    normalized = []
    for i, group in enumerate(groups, 1):
        if not isinstance(group, dict) or set(group) - {"text", "instruction", "tags", "params"}:
            raise ValueError(f"第 {i} 组只接受 text、instruction、tags、params")
        text, instruction = group.get("text"), group.get("instruction")
        if not isinstance(text, str) or not text.strip() or len(squash(text)) > C.MAX_CHARS:
            raise ValueError(f"第 {i} 组文字为空或超过 {C.MAX_CHARS} 字")
        if not isinstance(instruction, str) or not instruction.strip():
            raise ValueError(f"第 {i} 组需要具体的 instruction")
        if i < len(groups) and not re.search(SENTENCE_END, text):
            raise ValueError(f"第 {i} 组必须在句末断开")
        # Inline tags belong in the plan, not in the source copy.
        if re.search(r"\[[a-z][a-z _-]*\]", text):
            raise ValueError(f"第 {i} 组正文含配音标签，请移到 tags")
        tags = group.get("tags", [])
        rendered = tag_text(text, tags)
        normalized.append({"text": text, "instruction": instruction.strip(), "tags": tags,
                           "params": {**defaults, **params(group.get("params", {}), f"groups[{i}].params")},
                           "tagged_text": rendered})
    with open(os.path.join(workdir, "copy.txt"), encoding="utf-8-sig") as f:
        original = f.read()
    if squash("".join(g["text"] for g in normalized)) != squash(original):
        raise ValueError("分组文字必须完整覆盖 copy.txt，顺序一致，不得缺字、重复或改字")
    return {"groups": normalized, "gap": gap, "sha": digest(plan)}


def paragraphs(plan):
    return {"paragraphs": [g["text"] for g in plan["groups"]], "user_split": False,
            "delivery_plan_sha": plan["sha"]}


def check_paragraphs(plan, data):
    return data.get("delivery_plan_sha") == plan["sha"] and data.get("paragraphs") == paragraphs(plan)["paragraphs"]
