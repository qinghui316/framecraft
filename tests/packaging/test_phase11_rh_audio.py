"""Offline CLI and v2 protocol checks for the standalone audio client."""
import io
import json
from pathlib import Path
import runpy
import urllib.request

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/packaging/rh_audio.py"
main = runpy.run_path(str(SCRIPT))["main"]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: pytest.fail("Unexpected network access"))


def dry_run(capsys, mode, *args):
    assert main([mode, "--prompt", "pulse", "-o", "cue.mp3", "--dry-run", *args]) == 0
    return json.loads(capsys.readouterr().out)


def test_bgm_defaults(capsys):
    data = dry_run(capsys, "bgm", "--api-key", "private-token")
    assert data == {
        "webappId": "2131693755437768706", "instanceType": "default",
        "nodeInfoList": [
            {"nodeId": "14", "fieldName": "text", "fieldValue": "pulse"},
            {"nodeId": "62", "fieldName": "make_instrumental", "fieldValue": "true"},
            {"nodeId": "62", "fieldName": "variety", "fieldValue": "normal"},
            {"nodeId": "62", "fieldName": "styleWeight", "fieldValue": "0.65"},
            {"nodeId": "62", "fieldName": "audioFormat", "fieldValue": "mp3"},
        ],
    }


def test_sfx_nodes(capsys):
    data = dry_run(capsys, "sfx", "--bpm", "120", "--key", "G#m")
    assert data["webappId"] == "2131693155992039425"
    nodes = data["nodeInfoList"]
    assert nodes == [
        {"nodeId": "11", "fieldName": "value", "fieldValue": "pulse"},
        {"nodeId": "1", "fieldName": "soundType", "fieldValue": "one-shot"},
        {"nodeId": "1", "fieldName": "bpm", "fieldValue": "120"},
        {"nodeId": "1", "fieldName": "musicalKey", "fieldValue": "G#m"},
        {"nodeId": "1", "fieldName": "audioFormat", "fieldValue": "mp3"},
    ]
    assert dry_run(capsys, "sfx")["nodeInfoList"] == [nodes[0], nodes[1], nodes[-1]]


@pytest.mark.parametrize("mode,option,value", [
    ("sfx", "--bpm", "0"), ("sfx", "--bpm", "301"), ("sfx", "--bpm", "1.5"),
    ("sfx", "--key", "Db"), ("sfx", "--key", "Eb"), ("sfx", "--key", "B#"),
    ("sfx", "--sound-type", "shot"), ("bgm", "--style-weight", "-0.1"),
    ("bgm", "--style-weight", "1.01"), ("bgm", "--variety", "low"), ("bgm", "--format", "flac"),
])
def test_invalid_inputs(capsys, mode, option, value):
    with pytest.raises(SystemExit) as error:
        dry_run(capsys, mode, option, value)
    assert error.value.code == 2
    assert option in capsys.readouterr().err


def test_offline_v2_receipt(tmp_path, monkeypatch, capsys):
    before = {"remainPoint": 100, "remainMoney": "0"}
    after = {"remainPoint": 29.34, "remainMoney": "0"}
    usage = {"consumeMoney": 0, "consumeCoins": None}
    replies = iter([{"code": 0, "data": before}, {"code": 0, "data": before},
                    {"taskId": "42"}, {"status": "RUNNING"},
                    {"status": "SUCCESS", "usage": usage, "results": [
                        {"url": "https://example.invalid/a.mp3?signature=x"},
                        {"outputUrl": "https://example.invalid/b.mp3"}]},
                    {"code": 0, "data": after}])
    requests = []

    def respond(req, timeout):
        if isinstance(req, str):
            return io.BytesIO(b"fLaC" if req.endswith("b.mp3") else b"ID3")
        requests.append((req.selector, req.get_header("Authorization"), json.loads(req.data)))
        return io.BytesIO(json.dumps(next(replies)).encode())

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setenv("RUNNINGHUB_API_KEY", "fake-token")
    assert main(["--check"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ready"
    assert main(["bgm", "--prompt", "pulse", "--instance-type", "plus", "--webapp-id", "123",
                 "-o", str(tmp_path / "cue.mp3")]) == 0
    raw = (tmp_path / "cue.receipt.json").read_text(encoding="utf-8")
    assert "fake-token" not in raw and "signature" not in raw
    record = json.loads(raw)
    assert record == json.loads(capsys.readouterr().out)
    assert record["before"] == before and record["after"] == after and record["usage"] == usage
    assert record["taskId"] == "42" and record["inputs"]["instanceType"] == "plus"
    assert requests[2] == ("/openapi/v2/run/ai-app/123", "Bearer fake-token", record["inputs"])
    assert requests[3:5] == [("/openapi/v2/query", "Bearer fake-token", {"taskId": "42"})] * 2
    assert [Path(f).name for f in record["files"]] == ["cue-1.mp3", "cue-2.flac"]
    assert [Path(f).read_bytes() for f in record["files"]] == [b"ID3", b"fLaC"]
