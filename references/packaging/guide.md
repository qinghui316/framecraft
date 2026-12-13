# 包装、状态与总装

`longform` 从锁定原声和逐词对齐进入包装。将配对的 `out/merged.wav`、`out/words.json` 放到本期 `audio/`，超过三分钟按独立大段制作。`avatar` 使用与人物视频匹配的 `avatar/voice_final.wav` 和 `avatar/words_final.json` 或真人实录原声。先按[导演手册](director-playbook.md)比较新方向与真实基准，再按[包装设计](design.md)排分镜，交带声的 15–30 秒 30 fps 因果样片确认，之后扩展全片。`promo` 从[宣传片导演流程](promo.md)进入。

人物默认在右侧，讲解与演示交接时可让位或离场。仅为实际字幕、章节留底边。插入定格空档时用 `guardGaps` 让讲者离场，用 `assertNoFrozen` 检查。录屏先用 `demo_prep.py` 烘焙隐私遮挡，在弹窗和切换时刻复查。按需查[人物异常遮盖](cover-anomalies.md)、[剪辑与长片](edits-and-long-form.md)、[Remotion 工程](remotion-build.md)与[镜头案例](motion-cases.md)。

## 共用工艺手册

按镜头遇到的问题查[视觉与主题](../craft/visual-craft-and-themes.md)、[镜头调度](../craft/camera-and-staging.md)、[标杆与画册](../craft/exemplars-and-cinema.md)、[节奏与接力](../craft/rhythm-and-carry.md)、[动作原语](../craft/motion-primitives.md)、[UI 与实机](../craft/ui-reel-and-demo.md)、[3D 与材质](../craft/3d-and-materials.md)及[声音](../craft/sound-and-judgement.md)。

## 片段状态和总装

以下命令从技能目录运行，占位路径替换为实际文件。长片和人物选案后建项，续做先查 `status` 与 `next`。片段从零无缝覆盖全片，按实际引擎和本段从零开始的导出登记。样片、审片证据和源工程分别保存在项目根、`review/` 和独立合成目录。

```text
python scripts/state_ctl.py init --project <项目> --mode promo --title <片名> --duration 20 --audio-plan <计划.json>
python scripts/state_ctl.py register-segment --project <项目> --id film --start 0 --end 20 --tool onecut --hook "<可见回报>" --composition-source <合成目录> --asset-source <背景素材> --video <本段.mp4>
python scripts/state_ctl.py status --project <项目>
python scripts/state_ctl.py next --project <项目>
```

宣传片单工程可直接导出。需要拼接时，按上例登记片段并用 `--state` 总装，或直接提供时间线清单。片段从零连续覆盖全片，清单中的文件路径和 SHA-256 须对应实际导出。外部素材用 `--asset-source`，图形工程用 `--composition-source`，无读字任务可用 `--text-free`。

### 混音与总装

```text
python scripts/packaging/audio_mix.py --plan <计划.json> --duration 20 --events <画面事件.json> --out <主混音.wav>
python scripts/packaging/assemble_segments.py --manifest <清单.json> --audio-plan <计划.json> --audio <主混音.wav> --size 1920x1080 --fps 60 --out <项目/master.mp4>
```

按[制作与质检](production-and-qc.md)检查最终编码与主混音。多段拼接后以 1× 复看每处接点并听辨声音。长片与人物按 `next` 登记检查与确认，`record-qa` 可记录分段与成片检查，`approve` 支持 reference、script、sample、片段 ID 与 master。

草片总装用 `--allow-draft`。长片／人物总装可从 `manifest --out <清单.json>` 导出时间线，交 `assemble_segments.py --manifest <清单.json>` 或直接用 `--state`。有口播时混音改传 `--voice <锁定原声.wav>`；字幕和章节按需用 `--captions`、`--chapters` 或 `--ass` 一次叠加。单工程人物短片也可由 Remotion 直接出音字。正式归档保留主混音、构建记录、署名、确认和可复现输入。
