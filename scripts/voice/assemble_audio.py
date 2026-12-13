"""Import a confirmed PCM assembly and derive its timeline from verified source projects."""
import argparse
import hashlib
import json
import shutil
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _cli
import _util
import common as C


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def pcm(path):
    with wave.open(str(path), "rb") as w:
        return (w.getnchannels(), w.getsampwidth(), w.getframerate()), w.readframes(w.getnframes())


def assemble(workdir, sources, expected, gap=.3):
    wd = Path(workdir)
    out = wd / "out"
    expected = Path(expected)
    fmt, approved = pcm(expected)
    if fmt != (1, 2, 48000):
        raise ValueError("Confirmed assembly must be 48 kHz mono 16-bit WAV")
    if not 0 <= gap <= 5:
        raise ValueError("Invalid gap")
    if not sources:
        raise ValueError("At least one source project is required")
    chunks, segments, words, infos, texts = [], [], [], [], []
    offset_frames = 0
    gap_frames = round(gap * fmt[2])
    voice_ids = set()
    copies = []
    for source in map(Path, sources):
        audio = source / "out/merged.wav"
        tl, word_data = read(source / "out/timeline.json"), read(source / "out/words.json")
        if not _util.check_audio(str(audio), tl.get("audio_sha"), tl["total_seconds"], "source synthesis", "Restore the source project"):
            raise ValueError("Source synthesis fingerprint is missing")
        if not _util.check_audio(str(audio), word_data.get("audio_sha"), word_data["total_seconds"], "source alignment", "Realign the source"):
            raise ValueError("Source alignment fingerprint is missing")
        source_fmt, data = pcm(audio)
        if source_fmt != fmt:
            raise ValueError("Source PCM format differs")
        if chunks:
            chunks.append(bytes(gap_frames * 2))
            offset_frames += gap_frames
        shift = offset_frames / fmt[2]
        ids = {}
        for s in tl["segments"]:
            old_i = s["i"]
            i = len(segments) + 1
            raw = source / ("out/seg_%02d.wav" % old_i)
            if not _util.check_audio(str(raw), s.get("audio_sha"), None, "source segment", "Restore the source project"):
                raise ValueError("Source segment fingerprint is missing")
            new = dict(s, i=i, start=round(shift+s["start"], 3), end=round(shift+s["end"], 3))
            new["source_project"] = str(source.resolve())
            segments.append(new)
            texts.append(s["text"])
            copies.append((raw, out / ("seg_%02d.wav" % i)))
            ids[old_i] = i
        for w in word_data["words"]:
            i = ids[w["seg"]]
            s = segments[i-1]
            start = min(s["end"], max(s["start"], shift+w["start"]))
            end = min(s["end"], max(start, shift+w["end"]))
            words.append(dict(w, seg=i, start=round(start, 3), end=round(end, 3)))
        for s in word_data["segments"]:
            infos.append(dict(s, i=ids[s["i"]], start=round(shift+s["start"], 3), end=round(shift+s["end"], 3)))
        if tl.get("voice_id"):
            voice_ids.add(tl["voice_id"])
        chunks.append(data)
        offset_frames += len(data) // 2
    if len(voice_ids) > 1:
        raise ValueError("Sources use different voices")
    if b"".join(chunks) != approved:
        raise ValueError("Source assembly does not exactly match the confirmed audio")
    import re
    squash = lambda s: re.sub(r"\s+", "", s)
    if squash("".join(texts)) != squash((wd / "copy.txt").read_text(encoding="utf-8")):
        raise ValueError("Source text does not cover the project copy")
    out.mkdir(exist_ok=True)
    if (out / "merged.wav").exists() and _util.file_sha(str(out / "merged.wav")) != _util.file_sha(str(expected)):
        raise ValueError("Existing project audio differs; choose a new project")
    shutil.copyfile(expected, out / "merged.wav")
    for source, target in copies:
        shutil.copyfile(source, target)
    seconds = len(approved) / (fmt[2]*2)
    sha = _util.file_sha(str(out / "merged.wav"))
    timeline = {"voice_id": next(iter(voice_ids), None), "model": "verified-assembly", "instruction": None,
                "fingerprint": "assembly|"+sha, "audio_sha": sha, "gap": gap,
                "total_seconds": round(seconds, 3), "segments": segments}
    pauses = _util.detect_pauses(str(out / "merged.wav"), .25)
    aligned = {"unit": "seconds", "model": "source-alignment", "audio_sha": sha, "total_seconds": round(seconds, 3),
               "segments": infos, "words": words, "pauses": pauses}
    for name, value in [("timeline.json", timeline), ("words.json", aligned)]:
        (out / name).write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    (wd / "source-assembly.json").write_text(json.dumps({"sources": list(map(str, sources)), "gap": gap,
        "confirmed_audio": str(expected), "confirmed_sha256": hashlib.sha256(expected.read_bytes()).hexdigest(),
        "pcm_match": True}, ensure_ascii=False, indent=2), encoding="utf-8")
    C.update_meta(str(wd), audio=str(out / "merged.wav"), words=str(out / "words.json"), total_seconds=seconds)
    return {"audio": str(out / "merged.wav"), "seconds": seconds, "segments": len(segments), "pcm_match": True}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workdir", required=True)
    p.add_argument("--manifest", required=True, help="JSON with sources, confirmed_audio and gap")
    a = p.parse_args()
    manifest = read(a.manifest)
    result = assemble(a.workdir, manifest["sources"], manifest["confirmed_audio"], manifest.get("gap", .3))
    print(json.dumps(result, ensure_ascii=False))
    _cli.report(**result)


if __name__ == "__main__":
    _cli.run(main)
