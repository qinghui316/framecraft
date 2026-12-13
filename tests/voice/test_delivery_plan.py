"""Offline contract tests for semantic delivery, caching and downstream timing."""
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
VOICE = ROOT / "scripts/voice"
sys.path.insert(0, str(VOICE))
import common as C
import delivery_plan as D
import synth as S
import align_words as A


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    plan = {"version": 1, "groups": [
        {"text": "介绍产品。", "instruction": "自然分享", "tags": [{"at": "介绍", "tag": "[excited]"}]},
        {"text": "你遇到过吗？", "instruction": "轻微疑问", "params": {"rate": 1.1}},
        {"text": "现在说明操作。", "instruction": "轻松讲解"},
    ]}
    (tmp_path / "copy.txt").write_text("".join(g["text"] for g in plan["groups"]), encoding="utf-8")
    write(tmp_path / "voice.json", {"voice_id": "test-voice", "model": C.MODEL})
    write(tmp_path / D.FILENAME, plan)
    return tmp_path, plan


def split(wd):
    p = subprocess.run([sys.executable, str(VOICE / "split_text.py"), "--workdir", str(wd), "--json"],
                       capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stdout + p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def main(monkeypatch, module, *args):
    monkeypatch.setattr(sys, "argv", [module.__file__, *map(str, args)])
    module._cli._state["report"] = {}
    module.main()
    print(json.dumps(module._cli._state["report"], ensure_ascii=False))


@pytest.fixture
def api(monkeypatch):
    calls, bodies = [], {}
    monkeypatch.setattr(C, "require_key", lambda: "test-key")
    monkeypatch.setattr(C, "update_meta", lambda *a, **kw: None)
    monkeypatch.setattr(S, "pace", lambda: None)
    def post(url, body, key, **kw):
        assert url == C.TTS_URL
        calls.append(copy.deepcopy(body))
        url = "mock://" + D.digest(body)
        bodies[url] = body
        return 200, {"request_id": "test-request", "usage": {"characters": len(body["input"]["text"])},
                     "output": {"audio": {"url": url}}}
    def download(url, path):
        # Make the PCM depend on the request, as an actual new synthesis would.
        freq = 200 + int(D.digest(bodies[url])[:4], 16) % 500
        x = np.concatenate([np.zeros(3840), np.sin(np.arange(28800) * freq / 48000) * 8000, np.zeros(9600)])
        S.write_wav(path, x, 48000)
    monkeypatch.setattr(C, "post_json", post)
    monkeypatch.setattr(C, "download", download)
    monkeypatch.setattr(C, "to_pcm_wav", lambda src, dst, **kw: shutil.copyfile(src, dst))
    return calls


@pytest.mark.parametrize("change", ["missing", "duplicate", "order", "mid_sentence", "too_long"])
def test_reject_bad_coverage_and_boundaries(project, change):
    wd, plan = project
    if change == "missing": plan["groups"][1]["text"] = "遇到过吗？"
    if change == "duplicate": plan["groups"].append(plan["groups"][0])
    if change == "order": plan["groups"].reverse()
    if change == "mid_sentence": plan["groups"][0]["text"] = "介绍产品"
    if change == "too_long": plan["groups"][0]["text"] = "字" * 1001 + "。"
    write(wd / D.FILENAME, plan)
    with pytest.raises(ValueError): D.load(wd)


@pytest.mark.parametrize("rule", [
    {"at": "产品", "tag": "[excited]"}, {"at": "不存在", "tag": "[excited]"},
    {"at": "介绍", "tag": "[invented]"}, {"at": "介绍", "tag": "[excited]", "n": 0},
])
def test_reject_misplaced_tags(project, rule):
    wd, plan = project
    plan["groups"][0]["tags"] = [rule]
    write(wd / D.FILENAME, plan)
    with pytest.raises(ValueError): D.load(wd)


def test_preview_and_plan_refresh(project, capsys, monkeypatch):
    wd, plan = project
    split(wd)
    monkeypatch.setattr(C, "post_json", lambda *a, **kw: pytest.fail("preview called API"))
    monkeypatch.setattr(C, "require_key", lambda: pytest.fail("preview requested key"))
    main(monkeypatch, S, "--workdir", wd)
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["to_synthesize"] == [1, 2, 3]
    assert result["requests"][1]["input"]["rate"] == 1.1
    assert result["requests"][0]["input"]["text"] == "[excited]介绍产品。"
    assert not (wd / "out").exists()
    plan["groups"][1]["instruction"] = "更自然地提问"
    write(wd / D.FILENAME, plan)
    with pytest.raises(SystemExit): main(monkeypatch, S, "--workdir", wd)
    assert split(wd)["kept"] is False
    assert split(wd)["kept"] is True


def test_actual_requests_cache_and_timeline(project, api, capsys, monkeypatch):
    wd, plan = project
    split(wd)
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    assert len(api) == 3
    sent = {b["input"]["text"]: b["input"] for b in api}
    assert sent["[excited]介绍产品。"]["instruction"] == "自然分享"
    assert sent["你遇到过吗？"]["rate"] == 1.1
    assert sent["现在说明操作。"]["rate"] == 1.2
    for body in api:
        assert body["input"]["pitch"] == 1 and body["input"]["volume"] == 50 and body["input"]["seed"] == 0
    main(monkeypatch, S, "--workdir", wd)
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["cached"] == [1, 2, 3]
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    assert len(api) == 3
    tl = json.loads((wd / "out/timeline.json").read_text(encoding="utf-8"))
    import _util
    assert tl["audio_sha"] == _util.file_sha(wd / "out/merged.wav")
    assert abs(tl["total_seconds"] - _util.wav_seconds(wd / "out/merged.wav")) < .001
    for s in tl["segments"]:
        assert s["audio_sha"] == _util.file_sha(wd / f"out/seg_{s['i']:02d}.wav")
    plan["groups"][1]["params"]["rate"] = 1.15
    write(wd / D.FILENAME, plan)
    split(wd)
    main(monkeypatch, S, "--workdir", wd)
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["cached"] == [1, 3] and result["to_synthesize"] == [2]
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    assert len(api) == 4 and api[-1]["input"]["rate"] == 1.15
    assert list((wd / "out_prev").glob("*/delivery-plan.json"))
    usage = (wd / "usage-tts.jsonl").read_text(encoding="utf-8")
    assert "test-key" not in usage and len(usage.splitlines()) == 4


def test_resume_after_failure(project, api, monkeypatch):
    wd, _ = project
    split(wd)
    post = C.post_json
    def fail_one(url, body, key, **kw):
        if body["input"]["instruction"] == "轻微疑问": return 400, {"message": "test failure"}
        return post(url, body, key, **kw)
    monkeypatch.setattr(C, "post_json", fail_one)
    with pytest.raises(SystemExit): main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    assert not (wd / "out/merged.wav").exists()
    assert len(api) == 2
    monkeypatch.setattr(C, "post_json", post)
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    assert len(api) == 3


def test_identical_groups_different_delivery_do_not_collide(project, api, monkeypatch):
    wd, plan = project
    plan["groups"][1]["text"] = plan["groups"][0]["text"]
    (wd / "copy.txt").write_text("".join(g["text"] for g in plan["groups"]), encoding="utf-8")
    write(wd / D.FILENAME, plan)
    split(wd)
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    assert len(api) == 3
    assert len({S.request_cache_key(b) for b in api}) == 3


def test_alignment_uses_final_audio(project, api, monkeypatch):
    wd, _ = project
    split(wd)
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    plan = D.load(wd)
    def transcribe(path, key, cache_dir=None):
        i = int(Path(path).stem.split("_")[-1]) - 1
        text = plan["groups"][i]["text"]
        return {"text": text, "words": [{"text": text, "word": text, "begin": .08, "end": .65},
                                          {"text": "”", "word": "”", "begin": 10, "end": 10.02}]}
    monkeypatch.setattr(A.asr, "transcribe", transcribe)
    main(monkeypatch, A, "--workdir", wd, "--yes")
    words = json.loads((wd / "out/words.json").read_text(encoding="utf-8"))
    tl = json.loads((wd / "out/timeline.json").read_text(encoding="utf-8"))
    assert words["audio_sha"] == tl["audio_sha"]
    assert all(tl["segments"][w["seg"]-1]["start"] <= w["start"] <= w["end"] <= tl["segments"][w["seg"]-1]["end"] for w in words["words"])
    # Tampering after synthesis must be rejected before another ASR call.
    with open(wd / "out/merged.wav", "ab") as f: f.write(b"changed")
    with pytest.raises(SystemExit): main(monkeypatch, A, "--workdir", wd, "--yes")


def test_sayweave_example_matches_accepted_groups(tmp_path):
    example = json.loads((ROOT / "references/voice/delivery-plan.example.json").read_text(encoding="utf-8"))
    write(tmp_path / D.FILENAME, example)
    (tmp_path / "copy.txt").write_text("".join(g["text"] for g in example["groups"]), encoding="utf-8")
    plan = D.load(tmp_path)
    assert len(plan["groups"]) == 3
    assert [g["params"]["rate"] for g in plan["groups"]] == [1.2] * 3
    assert [len(g["tags"]) for g in plan["groups"]] == [1, 0, 0]


def test_pipeline_refreshes_a_stale_plan(project):
    wd, plan = project
    write(wd / "paragraphs.json", {"paragraphs": ["过期内容。"]})
    p = subprocess.run([sys.executable, str(ROOT / "scripts/pipeline.py"), "voice", "--workdir", str(wd), "--json"],
                       capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stdout + p.stderr
    result = json.loads(p.stdout.strip().splitlines()[-1])
    assert result["preview"] and result["steps"][0]["step"] == "拆段"
    assert json.loads((wd / "paragraphs.json").read_text(encoding="utf-8"))["paragraphs"] == [g["text"] for g in plan["groups"]]
    assert not (wd / "out").exists()


def test_gap_change_reuses_audio_and_invalidates_alignment(project, api, monkeypatch):
    wd, plan = project
    split(wd)
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    first = json.loads((wd / "out/timeline.json").read_text(encoding="utf-8"))
    write(wd / "out/words.json", {"audio_sha": first["audio_sha"]})
    plan["gap"] = .301
    write(wd / D.FILENAME, plan)
    split(wd)
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    second = json.loads((wd / "out/timeline.json").read_text(encoding="utf-8"))
    assert len(api) == 3
    assert second["fingerprint"] != first["fingerprint"] and second["audio_sha"] != first["audio_sha"]
    assert not (wd / "out/words.json").exists()
    assert list((wd / "out_prev").glob("*/words.json"))


@pytest.mark.parametrize("key,value", [("rate", 2.1), ("pitch", 0), ("volume", 50.5), ("seed", 65536), ("rate", True)])
def test_invalid_parameters_fail_before_calls(project, key, value):
    wd, plan = project
    plan["defaults"] = {key: value}
    write(wd / D.FILENAME, plan)
    with pytest.raises(ValueError): D.load(wd)


def test_same_request_is_synthesized_once(project, api, monkeypatch):
    wd, plan = project
    plan["groups"][1] = copy.deepcopy(plan["groups"][0])
    (wd / "copy.txt").write_text("".join(g["text"] for g in plan["groups"]), encoding="utf-8")
    write(wd / D.FILENAME, plan)
    split(wd)
    main(monkeypatch, S, "--workdir", wd, "--yes", "--keep-fillers")
    assert len(api) == 2


def test_length_fallback_preserves_parameters_and_emotion(tmp_path, api, monkeypatch):
    post = C.post_json
    rejected = []
    def length_limit(url, body, key, **kw):
        if len(body["input"]["text"]) > 100:
            rejected.append(copy.deepcopy(body))
            return 400, {"message": "text length exceeded"}
        return post(url, body, key, **kw)
    monkeypatch.setattr(C, "post_json", length_limit)
    text = "[excited]" + "讲清楚这个步骤。" * 18
    request = {"model": C.MODEL, "input": {"text": text, "voice": "test-voice", "format": "wav", "sample_rate": 48000,
               "instruction": "自然讲解", "rate": 1.15, "pitch": 1.0, "volume": 50, "seed": 0}}
    output, notes, hit = S.synth_text(text, "test-voice", "test-key", str(tmp_path), "test", request=request,
                                      receipt=str(tmp_path / "usage.jsonl"))
    assert rejected and notes and Path(output).is_file() and not hit
    assert len(api) == 2 and all(b["input"]["rate"] == 1.15 and b["input"]["instruction"] == "自然讲解" for b in api)
    assert all(b["input"]["text"].startswith("[excited]") for b in api)
