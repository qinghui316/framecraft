# FrameCraft 视频制作

FrameCraft 是一款视频制作 Agent Skill，可将产品录屏、配音或出镜素材剪成视频，并完成立体声混音和技术质检。

[English](README.md) · [MIT](LICENSE)

## 作品示例

![Framecraft-Every-Frame](assets/exemplars/framecraft-every-frame/hero.gif)

[▶ 观看完整成片（1080p，9.8 MB）](assets/exemplars/framecraft-every-frame/framecraft-every-frame.mp4) · [逐镜拆解](assets/exemplars/framecraft-every-frame/README.md) · [关键帧联系表](assets/exemplars/framecraft-every-frame/contact-sheet.jpg)

这支 31.6 秒的发布片全程使用 FrameCraft 制作。暖纸上的 2D 手绘草稿进入非线性剪辑（NLE）时间线，镜头从切点推入 Blender Cycles + AgX 渲染的玻璃碎裂场景。立体声混音把落片声和碎裂声接在同一段配乐上。

## 制作路线

| 入口 | 制作流程 |
| --- | --- |
| [`promo` 产品宣传片与 UI 短片](references/packaging/promo.md) | ① 确定方向，备齐真实素材。② 按目标规格制作一镜到底的 UI 演示或 60 fps 快切蒙太奇。③ 完成技术质检，以 1× 原速看完并听辨。 |
| [`longform` 科普与教程长片](references/packaging/guide.md) | 锁定原声与逐词时间，先审带声样片，再分段渲染，按原声时间线总装。 |
| [`avatar` 数字人与真人口播](references/avatar/guide.md) | 用照片和已确认的配音生成数字人，或直接使用真人实录。加入录屏和字幕，复核接缝、口型与原声。 |
| [单阶段入口](SKILL.md) | 提供上一步的产物，单独完成配音、人物生成、包装、混音、总装或质检。 |

## 安装与环境

将仓库复制或以符号链接放入智能体的技能目录，命名为 `framecraft`，确保入口为 `framecraft/SKILL.md`。适用于 Codex、Claude Code、Antigravity 等支持 Agent Skills 的工具。

基础环境需要 Python 3.10+、Node.js 18+ 和 FFmpeg。浏览器录制与渲染按需安装 Playwright/Chromium，离线 3D 渲染可选 Blender，使用云服务时再配置对应凭据。在技能根目录运行以下命令，只检查包装依赖，不安装软件。

```sh
python scripts/setup_env.py --stage packaging --check
```

## 快速开始

告诉智能体手头有哪些文件、想做成什么样，以及做到哪一步。

- “用 FrameCraft 把 demo.mp4 和已授权的配乐剪成 12 秒的 1080p60 宣传片。最后留两秒展示导出结果。”
- “根据 merged.wav 和 words.json 做教程。先给我看带声的前 20 秒，确认后再渲染全片。”
- “演示录屏时把讲者缩到右下角，保留原声。如果小窗挡住控件，就移开。”
- “只检查 master.mp4 是否符合 1920×1080、30 fps 的要求，标出冻结画面和音频峰值的时码。”

## 内置工具与资料

- **OneCut CLI**（`vendor/onecut/`，MIT）在浏览器中以 60 fps 渲染 UI 和动态排字。`assets/craft-gallery/` 收录了 32 张[动效参考图](references/craft/motion-primitives.md)和一张[主题总览](assets/craft-gallery/themes-sheet.png)。
- **[Craft Kit](assets/craft-kit/README.md)** 包含 24 个离线动效原语、亮色／暖纸／深色主题共用的 18 个设计变量，以及 10 个 UI 音效与拟音文件。套件包含 Apache 2.0 组件和单独授权的 GSAP 运行时。
- **Remotion 模板**（`assets/remotion-template/`）可配合[确定性立体声混音器](scripts/packaging/audio_mix.py)和[技术质检脚本](scripts/packaging/qc_scan.py)使用。[交付检查](references/packaging/production-and-qc.md)涵盖解码、帧率、时长、冻结、音画同步与峰值。
- **八份工艺手册**位于 `references/craft/`，涵盖[视觉与主题](references/craft/visual-craft-and-themes.md)、[节奏与接力](references/craft/rhythm-and-carry.md)、[UI 演示](references/craft/ui-reel-and-demo.md)、[动效原语](references/craft/motion-primitives.md)、[Blender 与 Three.js 的 3D 和 PBR 材质](references/craft/3d-and-materials.md)、[声音设计](references/craft/sound-and-judgement.md)、[镜头调度](references/craft/camera-and-staging.md)和[原创发布片拆解](references/craft/exemplars-and-cinema.md)。

### 可选云服务与 AI 媒体扩展

用 [rh_audio.py](scripts/packaging/rh_audio.py) 生成 Suno V6 音乐，用 [rh_video.py](scripts/packaging/rh_video.py) 调用 Seedance 2.5 或 HappyWan 生成视频。另有[云端语音合成（TTS）](references/voice/guide.md)和[数字人生成](references/avatar/guide.md)流程。

**付费任务须经用户明确同意，才可加 `--yes` 提交。** 默认离线预览，可用 `--dry-run` 核对音乐或视频请求。消耗积分前先运行 `python scripts/packaging/rh_video.py --check` 查询余额。生成视频时，逐镜列明模型、用途、时长和分辨率，取得[积分计费和素材上传授权](SKILL.md#用户确认与授权)。同意制作全片不代表同意消耗积分。

## 验证

安装测试依赖后，在技能根目录运行测试。

```sh
pytest tests/packaging/ -v
```

## 许可与声明

FrameCraft 采用 [MIT 许可](LICENSE)。随附组件和改编资料各自的许可与署名见[第三方声明](THIRD_PARTY_NOTICES.md)。
