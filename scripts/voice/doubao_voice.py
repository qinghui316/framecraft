"""查询豆包复刻音色、预览样本，或在 --yes 后提交音色训练。"""
import argparse
import base64
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import _cli
import common as C
import doubao as B

STATES = {0: "未找到", 1: "训练中", 2: "训练成功", 3: "训练失败", 4: "可用"}


def save_demo(url, dst):
    if dst.suffix.lower() != ".wav":
        _cli.fail(_cli.USAGE, "试听输出路径需使用 .wav 后缀")
    if not dst.parent.is_dir() or dst.exists():
        _cli.fail(_cli.USAGE, "试听输出的目录必须存在，且目标文件不能已存在")
    if urlsplit(url).scheme != "https":
        _cli.fail(_cli.REMOTE_FAILED, "豆包未返回可用的 HTTPS 试听地址")
    try:
        with tempfile.TemporaryDirectory(prefix="doubao_demo_", dir=dst.parent) as tmp:
            src, wav = str(Path(tmp) / "demo.audio"), str(Path(tmp) / "demo.wav")
            C.download(url, src)
            C.to_pcm_wav(src, wav)
            # Exclusive create preserves an existing file even if it appeared during the download.
            with open(dst, "xb") as f:
                f.write(Path(wav).read_bytes())
    except (OSError, RuntimeError, subprocess.SubprocessError):
        _cli.fail(_cli.ERROR, "试听音频下载或转码失败，请重新查询音色后再试")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="action", required=True)
    status = sub.add_parser("status", help="查询训练状态，不发起语音合成")
    status.add_argument("--demo-out", type=Path, help="可选：下载训练回执里的试听音频，输出 WAV")
    train = sub.add_parser("train", help="本地检查样本；加 --yes 才上传")
    train.add_argument("--sample", required=True, type=Path)
    train.add_argument("--demo-text", help="豆包生成训练试听时使用的中文文本（4–300 字，按字符计费）")
    train.add_argument("--yes", action="store_true")
    for cmd in (status, train):
        cmd.add_argument("--speaker-id", help="音色槽位 ID；使用自定义音色时填自定义代号")
        cmd.add_argument("--postpaid", action="store_true", help="用后付费自定义音色代号")
    a = ap.parse_args()
    speaker = B.speaker_id(a.speaker_id)
    body = B.voice_body(speaker, a.postpaid)
    if a.action == "train":
        fmt = a.sample.suffix.lower().lstrip(".")
        if fmt not in {"wav", "mp3", "ogg", "m4a", "aac"} or not a.sample.is_file():
            _cli.fail(_cli.USAGE, "需要现有的 WAV、MP3、OGG、M4A 或 AAC 样本")
        if not 0 < a.sample.stat().st_size <= 10_000_000:
            _cli.fail(_cli.USAGE, "音频样本需大于 0 且不超过 10 MB")
        seconds = C.media_seconds(str(a.sample))
        if not seconds or seconds < 5:
            _cli.fail(_cli.USAGE, "请用至少 5 秒、建议 10–25 秒的清晰口播样本")
        if a.demo_text is not None:
            a.demo_text = a.demo_text.strip()
            if not 4 <= len(a.demo_text) <= 300:
                _cli.fail(_cli.USAGE, "试听文案需要 4–300 字")
        if not a.yes:
            print("只检查本地样本，未上传。建议用 10–25 秒干净人声；训练试听字符可能计费。")
            _cli.report(preview=True, speaker_id=speaker, sample_seconds=round(seconds, 2), postpaid=a.postpaid,
                        next="确认上传该样本后，用同一条命令加 --yes。")
            return
    key = B.require_key()
    try:
        if a.action == "train":
            body.update(audio={"data": base64.b64encode(a.sample.read_bytes()).decode("ascii"), "format": fmt}, language=0)
            if a.demo_text:
                body["extra_params"] = {"demo_text": a.demo_text}
            result = B.train_voice(body, key)
        else:
            result = B.get_voice(body, key)
    except B.Error as e:
        _cli.fail(_cli.KEY_REJECTED if e.status in (401, 403) else _cli.REMOTE_FAILED, str(e))
    state = result["status"]
    voices = result.get("speaker_status")
    voice_2 = [v for v in voices if isinstance(v, dict) and v.get("model_type") in (4, 5)] if isinstance(voices, list) else []
    demo = next((v["demo_audio"] for v in voice_2 if isinstance(v.get("demo_audio"), str) and v["demo_audio"]), None)
    _cli.report(speaker_id=speaker, status=state, ready=state in (2, 4) and bool(voice_2),
                available_training_times=result.get("available_training_times"), has_demo=bool(demo))
    print("豆包声音复刻 2.0：" + STATES[state])
    if state == 3:
        _cli.fail(_cli.REMOTE_FAILED, "豆包音色训练失败")
    if a.action == "status" and a.demo_out:
        if not demo:
            _cli.fail(_cli.ERROR, "当前回执没有 2.0 试听音频；请核对音色训练状态")
        save_demo(demo, a.demo_out)
        _cli.report(demo=str(a.demo_out))
        print("试听音频已保存：", a.demo_out)


if __name__ == "__main__":
    _cli.run(main)
