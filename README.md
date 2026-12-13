# FrameCraft

An Agent Skill for turning product recordings, narration, and presenter footage into edited video with a stereo mix and technical QC.

[简体中文](README.zh-CN.md) · [MIT](LICENSE)

## Showcase

![Framecraft-Every-Frame](assets/exemplars/framecraft-every-frame/hero.gif)

[▶ Full film (1080p, 9.8 MB)](assets/exemplars/framecraft-every-frame/framecraft-every-frame.mp4) · [Shot-by-Shot Breakdown](assets/exemplars/framecraft-every-frame/README.md) · [Keyframe Sheet](assets/exemplars/framecraft-every-frame/contact-sheet.jpg)

We made this 31.6-second launch reel end to end with FrameCraft. A hand-drawn 2D editorial draft lands on a nonlinear editing (NLE) timeline. A razor cut opens space for a new shot of glass shattering and reforming, rendered in Blender with Cycles + AgX. The stereo mix keeps the music continuous across the cut.

## Production routes

| Start here | Workflow |
| --- | --- |
| [`promo` · Product films and UI reels](references/packaging/promo.md) | 1. Choose a direction and gather real assets. 2. Produce a continuous one-take UI demo or a 60 fps montage at the target specs. 3. Run technical QC, then watch and listen at 1×. |
| [`longform` · Explainers and tutorials](references/packaging/guide.md) | Lock the narration and word timings. Review a short sample with sound, then render in sections and assemble against the original voice track. |
| [`avatar` · Presenter videos](references/avatar/guide.md) | Generate a digital presenter from a portrait and approved voice, or start with live footage. Add screen recordings and captions, then check seams, lip sync, and the original audio. |
| [Single stage](SKILL.md) | Request just a voice track, presenter clip, edit, mix, assembly, or QC report. Supply the files from the preceding stage. |

## Installation and prerequisites

Copy or symlink the repository into your agent’s skills directory as `framecraft`. The entry file should be `framecraft/SKILL.md`. This layout works with Codex, Claude Code, Antigravity, and other agents that load Agent Skills.

Install Python 3.10+, Node.js 18+, and FFmpeg. Add Playwright/Chromium for browser capture and rendering, Blender for offline 3D, and provider credentials for cloud services as needed. Run this dependency check from the skill root. It leaves installed packages unchanged.

```sh
python scripts/setup_env.py --stage packaging --check
```

## Quick start

Give your agent the source files, the intended result, and where to stop.

- “Use FrameCraft to cut demo.mp4 and the approved music into a 12-second, 1080p60 promo. Hold on the export result for two seconds.”
- “Build a tutorial around merged.wav and words.json. Show me the first 20 seconds with sound before rendering the rest.”
- “Put the presenter in the lower right during the screen demo. Keep the original audio and move the inset when it covers a control.”
- “Check master.mp4 against 1920×1080 at 30 fps. Report freezes and audio peaks with timecodes.”

## What’s included

- **OneCut CLI** (`vendor/onecut/`, MIT) renders browser-based UI and kinetic typography at 60 fps. Browse 32 [motion reference sheets](references/craft/motion-primitives.md) and the [theme sheet](assets/craft-gallery/themes-sheet.png) in `assets/craft-gallery/`.
- **[Craft Kit](assets/craft-kit/README.md)** bundles 24 offline motion primitives, a shared 18-token contract for light, paper, and dark themes, and 10 UI and Foley sounds. It includes Apache 2.0 components and a separately licensed GSAP runtime.
- The **Remotion template** in `assets/remotion-template/` works with the [deterministic stereo mixer](scripts/packaging/audio_mix.py) and a [technical QC scanner](scripts/packaging/qc_scan.py). The [delivery checks](references/packaging/production-and-qc.md) cover decoding, frame rate, duration, freezes, sync, and peak levels.
- **Eight craft guides** in `references/craft/` cover [themes](references/craft/visual-craft-and-themes.md), [rhythm and continuity](references/craft/rhythm-and-carry.md), [UI reels](references/craft/ui-reel-and-demo.md), [motion primitives](references/craft/motion-primitives.md), [3D and PBR materials in Blender and Three.js](references/craft/3d-and-materials.md), [sound design](references/craft/sound-and-judgement.md), [camera staging](references/craft/camera-and-staging.md), and [our launch film](references/craft/exemplars-and-cinema.md).

### Optional cloud and AI media extensions

Use [rh_audio.py](scripts/packaging/rh_audio.py) for Suno V6 music, [rh_video.py](scripts/packaging/rh_video.py) for Seedance 2.5 or HappyWan video, or the [cloud TTS](references/voice/guide.md) and [avatar](references/avatar/guide.md) pipelines.

**Paid jobs require explicit consent and `--yes`.** Preview offline by default. Use `--dry-run` to review music or video requests. Before spending credits, check the balance with `python scripts/packaging/rh_video.py --check`. For each paid video shot, disclose the model, purpose, duration, and resolution. Get [approval for credit charges and uploads](SKILL.md#用户确认与授权) before submitting. General approval to finish a film does not authorize credit spending.

## Verification

Run the test suite from the skill root with the test dependencies installed.

```sh
pytest tests/packaging/ -v
```

## License and notices

FrameCraft is released under the [MIT License](LICENSE). Bundled components and adapted materials retain their own terms. See [Third-Party Notices](THIRD_PARTY_NOTICES.md).
