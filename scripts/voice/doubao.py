"""豆包语音新版控制台：声音复刻 2.0、合成流和独立的本机配置。"""
import base64
import binascii
import http.client
import json
import math
import os
import re
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import _cli
import common as C
import delivery_plan as D

PROVIDER = "doubao"
RESOURCE = "seed-icl-2.0"
MODEL = "seed-tts-2.0-standard"
BASE_URL = "https://openspeech.bytedance.com/api/v3/tts/"
TTS_URL = BASE_URL + "unidirectional"
KEY_PAGE = "https://console.volcengine.com/speech/new/setting/apikeys?projectName=default"
KEY_ENV = "DOUBAO_VOICE_API_KEY"
CONFIG = Path.home() / ".doubao-voice"
KEY_FILE = CONFIG / "api_key"
SPEAKER_FILE = CONFIG / "speaker_id"


def find_key():
    key = os.environ.get(KEY_ENV, "").strip()
    if key:
        return key, "环境变量 " + KEY_ENV
    if KEY_FILE.is_file():
        key = KEY_FILE.read_text(encoding="utf-8-sig").strip()
        if key:
            return key, str(KEY_FILE)
    return None, None


def require_key():
    key, _ = find_key()
    if not key:
        _cli.fail(_cli.NO_KEY, "缺豆包语音 API Key。获取地址：" + KEY_PAGE)
    if not re.fullmatch(r"[\x21-\x7e]+", key):
        _cli.fail(_cli.USAGE, "豆包语音 API Key 格式不正确；请检查私有配置")
    return key


def speaker_id(explicit=None):
    value = (explicit or os.environ.get("DOUBAO_VOICE_SPEAKER_ID", "")).strip()
    if not value and SPEAKER_FILE.is_file():
        value = SPEAKER_FILE.read_text(encoding="utf-8-sig").strip()
    if not value:
        _cli.fail(_cli.NEED_USER, "缺豆包复刻音色 ID：传 --speaker-id，或配置本机 " + str(SPEAKER_FILE))
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{1,255}", value) or value == "custom_speaker_id":
        _cli.fail(_cli.USAGE, "豆包音色 ID 格式不正确")
    return value


def voice_body(speaker, postpaid):
    if postpaid:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{6,254}[A-Za-z0-9]", speaker):
            _cli.fail(_cli.USAGE, "后付费自定义音色 ID 需要 8–256 个字符，首尾不能是连接符")
        return {"speaker_id": "custom_speaker_id", "custom_speaker_id": speaker}
    return {"speaker_id": speaker}


def request_body(text, speaker, params=None):
    params = params or D.DEFAULTS
    # 百炼的 50 是此技能的常用音量。豆包的中点为 0，音调按半音表达。
    volume = params["volume"] - 50
    return {"req_params": {"text": text, "speaker": speaker, "model": MODEL,
            "audio_params": {"format": "pcm", "sample_rate": C.SAMPLE_RATE,
                             "speech_rate": round(100 * (params["rate"] - 1)),
                             "loudness_rate": volume if volume <= 0 else 2 * volume},
            "additions": json.dumps({"post_process": {"pitch": round(12 * math.log2(params["pitch"]))}})}}


def cache_key(body):
    return D.digest({"url": TTS_URL, "resource": RESOURCE, "body": body})[:16]


class Error(RuntimeError):
    def __init__(self, reason, *, status=0, code=None, request_id=None, retry=False, too_long=False):
        self.status, self.code, self.request_id = status, code, request_id
        self.retry, self.too_long = retry, too_long
        details = [f"HTTP {status}"] if status else []
        if code is not None:
            details.append(f"code {code}")
        if request_id:
            details.append(f"request_id {request_id}")
        super().__init__(reason + ("（" + "，".join(details) + "）" if details else ""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(request):
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=180)


def _api_error(status, data, request_id):
    raw_code = data.get("code") if isinstance(data, dict) else None
    code = raw_code if type(raw_code) is int else None
    msg = str(data.get("message", "")).lower() if isinstance(data, dict) else ""
    retry = status == 429 or "quota exceeded for types: concurrency" in msg
    too_long = code == 40402003 or "single request size too large" in msg or status == 413
    if status in (401, 403):
        reason = "豆包拒绝请求：检查语音 API Key、所属项目及服务权限"
    elif retry:
        reason = "豆包请求限流"
    elif too_long:
        reason = "豆包请求文本过长"
    elif "resource id is mismatched" in msg or "speaker permission denied" in msg or code in (45001107, 45002000):
        reason = "豆包音色不可用：检查同项目下的声音复刻 2.0 和音色状态"
    else:
        reason = "豆包 API 请求失败"
    return Error(reason, status=status, code=code, request_id=request_id, retry=retry, too_long=too_long)


def _decode_stream(lines, request_id):
    pcm = bytearray()
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or type(row.get("code")) is not int:
            raise ValueError("invalid stream frame")
        code = row["code"]
        if code == 20000000:
            if not pcm or len(pcm) % 2:
                raise Error("豆包未返回有效 PCM 音频", status=200, request_id=request_id)
            usage = row.get("usage")
            count = usage.get("text_words") if isinstance(usage, dict) else None
            return bytes(pcm), count if type(count) is int else None
        if code != 0:
            error = _api_error(200, row, request_id)
            if pcm:  # 音频已开始返回，避免对可能已计费的请求自动重试或拆段。
                error.retry = error.too_long = False
            raise error
        if row.get("data"):
            pcm.extend(base64.b64decode(row["data"], validate=True))
    raise Error("豆包合成流提前结束，未收到完成帧", status=200, request_id=request_id)


def _call(url, body, key, stream=False):
    request_id = str(uuid.uuid4())
    headers = {"Content-Type": "application/json", "X-Api-Key": key, "X-Api-Request-Id": request_id}
    if stream:
        headers.update({"X-Api-Resource-Id": RESOURCE, "X-Control-Require-Usage-Tokens-Return": "*"})
    request = urllib.request.Request(url, json.dumps(body, ensure_ascii=False).encode("utf-8"), headers)
    try:
        with _open(request) as response:
            if stream:
                pcm, count = _decode_stream(response, request_id)
                return pcm, count, request_id
            data = json.load(response)
            if not isinstance(data, dict):
                raise ValueError("invalid response")
            if data.get("code") not in (None, 0, 20000000):
                raise _api_error(response.status, data, request_id)
            if type(data.get("status")) is not int or data["status"] not in range(5):
                raise ValueError("invalid voice status")
            return data
    except urllib.error.HTTPError as e:
        with e:
            try:
                data = json.loads(e.read(16384))
            except (ValueError, OSError, http.client.HTTPException):
                data = {}
        raise _api_error(e.code, data, request_id) from None
    except (ValueError, TypeError, binascii.Error, OSError, http.client.HTTPException):
        raise Error("豆包连接中断或响应无法解析", request_id=request_id) from None


def synthesize(body, key):
    return _call(TTS_URL, body, key, stream=True)


def get_voice(body, key):
    return _call(BASE_URL + "get_voice", body, key)


def train_voice(body, key):
    return _call(BASE_URL + "voice_clone", body, key)
