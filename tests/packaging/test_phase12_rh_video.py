"""Offline coverage of video selection, explicit authorization and paid-task receipts."""
from email import policy
from email.parser import BytesParser
import io
import json
from pathlib import Path
import runpy
import socket
import urllib.request

import pytest

from test_phase8_director_kb import SKILL, markdown_anchors, read_clean_utf8, relative_links

SCRIPT = SKILL / "scripts/packaging/rh_video.py"
main = runpy.run_path(str(SCRIPT))["main"]
APPS = {
    "seedance-ref": ("2085862840757481473", "4:image 2:file", "5:prompt", "5:ratio"),
    "seedance-i2v": ("2097521680343191554", "3:image 4:image", "7:prompt", "7:generateAudio"),
    "happywan-ref": ("2130464009592856578", "2:image 3:image 4:image 6:image 30:image 18:file 22:audio",
                     "29:text", "1:aspectRatio"),
    "happywan-i2v": ("2130540806846107649", "2:image 3:image", "1:prompt", "1:aspectRatio"),
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("Unexpected network access")
    monkeypatch.setattr(urllib.request, "urlopen", deny)
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    monkeypatch.delenv("RUNNINGHUB_API_KEY", raising=False)


def fields(data):
    nodes = data["nodeInfoList"]
    values = {n["nodeId"] + ":" + n["fieldName"]: n["fieldValue"] for n in nodes}
    assert len(values) == len(nodes)
    return values


@pytest.fixture
def frame(tmp_path):
    path = tmp_path / "画面.png"
    path.write_bytes(b"frame\x00\r\n")
    return str(path)


@pytest.mark.parametrize("mode", APPS)
@pytest.mark.parametrize("flags", [[], ["--dry-run"], ["--yes", "--dry-run"]])
def test_preview(mode, flags, frame, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: pytest.fail("Offline preview looked up a key"))
    output = Path(frame).parent / "unused" / "shot.mp4"
    args = [mode, "--prompt", "scene", "-o", str(output), *flags]
    if mode.endswith("i2v"):
        args += ["--first-frame", frame]
    assert main(args) == 0
    data = json.loads(capsys.readouterr().out)
    app, slots, prompt, extra = APPS[mode]
    assert data["preview"] is True and data["webappId"] == app and data["instanceType"] == "default"
    expected = dict.fromkeys(slots.split(), "None")
    expected[prompt] = "scene"
    expected[extra] = "false" if extra == "7:generateAudio" else "adaptive"
    node = extra[0]
    expected[node + ":duration"] = "5"
    expected[node + ":resolution"] = "720p"
    if mode.endswith("i2v"):
        expected[slots.split()[0]] = frame
    assert fields(data) == expected
    assert data["uploads"] == ([frame] if mode.endswith("i2v") else [])
    assert not output.parent.exists()


def test_media_order_and_overrides(tmp_path, capsys):
    paths = [tmp_path / f"{i}.png" for i in range(7)]
    for path in paths:
        path.touch()
    options = ["image"] * 5 + ["video", "audio"]
    args = [s for option, path in zip(options, paths) for s in ("--" + option, str(path))]
    assert main(["--dry-run", "happywan-ref", *args, "--yes", "--webapp-id", "123",
                 "--aspect-ratio", "21:9", "--duration", "45", "--resolution", "1080p"]) == 0
    data = json.loads(capsys.readouterr().out)
    values = fields(data)
    assert data["webappId"] == "123" and data["uploads"] == list(map(str, paths))
    assert [values[k] for k in APPS["happywan-ref"][1].split()] == data["uploads"]
    assert values["29:text"] == "" and values["1:aspectRatio"] == "21:9"
    assert values["1:duration"] == "45" and values["1:resolution"] == "1080p"


@pytest.mark.parametrize("case", [
    "seedance-ref", "happywan-ref", "seedance-i2v --prompt scene", "happywan-i2v --last-frame FILE",
    "seedance-i2v --first-frame MISSING", "happywan-i2v --first-frame MISSING",
    "seedance-i2v --first-frame FILE --last-frame MISSING", "seedance-ref --image MISSING",
    "happywan-ref --video MISSING", "happywan-ref --audio MISSING",
    "seedance-ref --image FILE --image FILE", "happywan-ref" + " --image FILE" * 6,
    "seedance-ref --video FILE --video FILE", "happywan-ref --audio FILE --audio FILE",
    "happywan-i2v --first-frame FILE --first-frame FILE", "seedance-ref --audio FILE",
    "seedance-ref --prompt scene --duration 3", "seedance-ref --prompt scene --duration 31",
    "seedance-i2v --first-frame FILE --generate-audio yes", "seedance-ref --prompt scene --ratio 2:1",
    "happywan-ref --prompt scene --aspect-ratio 2:1", "happywan-i2v --first-frame FILE --duration 1",
    "happywan-i2v --first-frame FILE --duration 46", "happywan-ref --prompt scene --resolution 1080P",
    "happywan-ref --prompt scene --resolution 8k", "seedance-ref --prompt scene --resolution 720P",
    "seedance-ref --prompt scene --webapp-id ../run", "--check seedance-ref --prompt scene",
    "seedance-ref --prompt scene --ye -o shot.mp4", "seedance-ref --prompt scene --yes",
    "seedance-ref --prompt scene --instance-type turbo", "--info seedance-ref --dry-run",
])
def test_invalid_arguments(case, frame):
    with pytest.raises(SystemExit) as error:
        main([frame if arg == "FILE" else arg for arg in case.split()])
    assert error.value.code == 2


def reply(data):
    return io.BytesIO(json.dumps(data).encode())


@pytest.mark.parametrize("mode", APPS)
def test_info(mode, monkeypatch, capsys):
    def respond(req, timeout):
        assert req.get_method() == "GET"
        assert req.selector == "/api/webapp/apiCallDemo?apiKey=a%2Bb&webappId=42"
        return reply({"code": 0, "data": {"nodeInfoList": [{"apiKey": "secret", "fieldName": "ratio",
                                                            "url": "https://example.invalid/x?sig=private"}]}})
    monkeypatch.setattr(urllib.request, "urlopen", respond)
    assert main(["--info", mode, "--webapp-id", "42", "--api-key", "a+b"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "webappId": "42", "nodeInfoList": [{"fieldName": "ratio", "url": "https://example.invalid/x"}]}


def test_paid_flow(frame, tmp_path, monkeypatch, capsys):
    before = {"remainPoint": 1000, "remainMoney": "0", "apiType": "NORMAL"}
    after = {**before, "remainPoint": 500}
    balances = iter([before, before, after])
    key = "fake+token"
    usage = {"consumeMoney": 0, "consumeCoins": None, "apiKey": "hidden",
             "link": "https://example.invalid/info?signature=private", "debug": "fake%2Btoken"}
    urls = [f"https://example.invalid/{ext}.{ext}?signature=private" for ext in ("mp4", "mov", "webm")]
    results = [{"url": "https://example.invalid/poster.png"},
               {"url": urls[0]}, {"outputUrl": urls[1]}, {"url": urls[2]}]
    polls = iter([{"status": "RUNNING"}, {"status": "SUCCESS", "usage": usage, "results": results}])
    requests, uploads, submissions, waits = [], [], [], []

    def respond(req, timeout):
        if isinstance(req, str):
            assert req in urls
            return io.BytesIO(b"video")
        assert req.host == "www.runninghub.cn" and req.get_method() == "POST"
        requests.append(req.selector)
        if req.selector == "/uc/openapi/accountStatus":
            assert json.loads(req.data) == {"apikey": key}
            return reply({"code": 0, "data": {**next(balances), "apiKey": key}})
        if req.selector == "/task/openapi/upload":
            header = f"Content-Type: {req.get_header('Content-type')}\r\n\r\n".encode()
            body = BytesParser(policy=policy.default).parsebytes(header + req.data)
            assert body.get_content_type() == "multipart/form-data"
            parts = {part.get_param("name", header="Content-Disposition"): part for part in body.iter_parts()}
            assert parts["apiKey"].get_payload(decode=True) == key.encode()
            assert parts["fileType"].get_payload(decode=True) == b"input"
            uploads.append((parts["file"].get_filename(), parts["file"].get_payload(decode=True)))
            return reply({"code": 0, "data": {"fileName": f"stored-{len(uploads)}.png"}})
        assert req.get_header("Authorization") == "Bearer " + key
        if req.selector == "/openapi/v2/run/ai-app/123":
            submissions.append(json.loads(req.data))
            return reply({"taskId": "42"})
        assert req.selector == "/openapi/v2/query" and json.loads(req.data) == {"taskId": "42"}
        return reply(next(polls))

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    monkeypatch.setattr("time.sleep", waits.append)
    monkeypatch.setenv("RUNNINGHUB_API_KEY", key)
    assert main(["--check"]) == 0
    assert json.loads(capsys.readouterr().out) == {**before, "status": "ready"}
    end = tmp_path / "end.png"
    end.write_bytes(b"end")
    assert main(["seedance-i2v", "--yes", "--webapp-id", "123", "--instance-type", "plus",
                 "--first-frame", frame, "--last-frame", str(end), "--generate-audio", "true",
                 "--prompt", "fake+token https://example.invalid/test?signature=private",
                 "-o", str(tmp_path / "shot.mp4")]) == 0
    raw = (tmp_path / "shot.receipt.json").read_text(encoding="utf-8")
    out = capsys.readouterr()
    for secret in (key, "fake%2Btoken", "signature", "private", "apiKey", "hidden"):
        assert secret not in raw + out.out + out.err
    record = json.loads(raw)
    assert record == json.loads(out.out)
    assert record["before"] == before and record["after"] == after and record["taskId"] == "42"
    assert record["usage"]["consumeMoney"] == 0 and record["usage"]["consumeCoins"] is None
    assert record["inputs"]["instanceType"] == "plus" and record["status"] == "SUCCESS"
    assert uploads == [(Path(frame).name, Path(frame).read_bytes()), (end.name, b"end")]
    assert len(submissions) == 1 and waits == [8, 8]
    assert fields(submissions[0]) == {"3:image": "stored-1.png", "4:image": "stored-2.png",
                                      "7:prompt": "fake+token https://example.invalid/test?signature=private",
                                      "7:generateAudio": "true", "7:duration": "5", "7:resolution": "720p"}
    assert requests == (["/uc/openapi/accountStatus"] * 2 + ["/task/openapi/upload"] * 2 +
                        ["/openapi/v2/run/ai-app/123"] + ["/openapi/v2/query"] * 2 + ["/uc/openapi/accountStatus"])
    assert [Path(p).name for p in record["files"]] == ["shot-1.mp4", "shot-2.mov", "shot-3.webm"]
    assert all(Path(p).read_bytes() == b"video" for p in record["files"])


def test_poll_timeout_retains_id_without_resubmission(tmp_path, monkeypatch):
    receipt = tmp_path / "shot.receipt.json"
    now = [0]
    submitted = []
    balance = {"remainPoint": 100, "remainMoney": "0"}

    def respond(req, timeout):
        if req.selector == "/uc/openapi/accountStatus":
            return reply({"data": balance})
        if req.selector == "/openapi/v2/query":
            assert json.loads(receipt.read_text(encoding="utf-8"))["taskId"] == "55"
            return reply({"status": "RUNNING"})
        assert req.selector == "/openapi/v2/run/ai-app/" + APPS["seedance-ref"][0]
        submitted.append(req)
        return reply({"taskId": "55"})

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    monkeypatch.setattr("time.sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    args = ["seedance-ref", "--prompt", "scene", "--yes", "--api-key", "fake-key",
            "-o", str(tmp_path / "shot.mp4")]
    assert main(args) == 1 and now[0] == 1800
    assert main(args) == 1 and len(submitted) == 1
    assert fields(json.loads(submitted[0].data))["2:file"] == "None"
    record = json.loads(receipt.read_text(encoding="utf-8"))
    assert record["after"] == balance and record["taskId"] == "55"


def test_paid_video_authorization_and_links():
    entry = SKILL / "SKILL.md"
    routing = SKILL / "references/packaging/tool-routing.md"
    promo = routing.with_name("promo.md")
    runninghub = SKILL.parent / "runninghub/SKILL.md"
    rule = read_clean_utf8(entry).split("## 用户确认与授权")[1].split("\n## ")[0]
    line = next(line for line in rule.splitlines() if "rh_video.py" in line)
    for term in ("高积分", "默认不自动调用", "--check", "积分余额", "模型", "镜头用途", "时长", "分辨率",
                 "明确同意", "直通", "单独确认付费", "具体镜头", "--yes", "--dry-run"):
        assert term in line
    row = next(line for line in read_clean_utf8(routing).splitlines() if "情绪开场" in line)
    for term in ("Seedance 2.5", "HappyWan", "参考生视频", "首尾帧图生视频", "ai-video", "--yes", "离线预览"):
        assert term in row
    section = read_clean_utf8(runninghub).split("## 视频生成（Seedance / HappyWan）")[1].split("\n## ")[0]
    for mode, (app, slots, prompt, extra) in APPS.items():
        row = next(line for line in section.splitlines() if mode in line)
        assert all(term in row for term in (app, *slots.split(), prompt, extra))
    for path in (entry, routing, promo, runninghub):
        assert "积分计费" in read_clean_utf8(path)
        links = list(relative_links(path))
        assert SCRIPT in {target for _, target, _ in links}
        if path != entry:
            assert (entry, "用户确认与授权") in {(target, anchor) for _, target, anchor in links}
        for raw, target, anchor in links:
            assert target.exists(), (path, raw)
            if anchor:
                assert anchor in markdown_anchors(target), (path, raw)
