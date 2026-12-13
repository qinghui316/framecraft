# 制作与质检

## 宣传片必守技术底线

交付前检查实际编码和使用的工程。以下问题须修复后复测。

- 文件完整、可解码，分辨率、帧率和时长符合目标。排除异常黑屏和冻结。短黑场按设计核对，已知定格可用 `--expected-still 8-9` 标明区间。
- 成片有可听音轨，音画同步、无削波，真峰值 ≤−1.5 dBTP。有混音计划时用 `--audio-plan` 和 `--build-meta` 核对主混音来源，按许可提供 `--credits`。
- 资源齐全，工程运行、寻帧、确定性和布局正常。关键读字在画内，投影字高 ≥24 px、压扁比 ≥0.6，实际字幕与章节不得遮挡。无叠层时用全画幅。

从技能目录运行，按实际目标替换参数。单工程直接传 `--dir`，已编码的独立视频可单查媒体。

```text
python scripts/packaging/qc_scan.py film.mp4 --promo-qa --dir graphics --expect-size 1920x1080 --expect-fps 60 --expect-duration 20
```

OneCut 工程自动跑 `om check` 和 `om legible`，用 `--zones` 传实际叠层区域。纯画面无关键文字时用 `--text-free`。Remotion 工程用 `--check-report` 传对应工程的 `compositionSha256`、`ok`、`seek`、`layout` 和适用的 `legible` 测量。
仅查视频时不会测量工程布局或文字，须另核实资源和读字。用 1× 实看听辨，尤其留意切点、读字和声音落点。

## 宣传片按需诊断工具

下列数据帮助定位问题，只供导演判断。风格诊断不影响 `overall_pass`。

- `om ref` 对照参考片的爆发与休止，`om probe` 看轨迹、`bare`、`carryScore`，回看接点前后帧。
- `--promo-qa` 同时调用 `om qa --no-strict`，原始结果见 `promo_qa.result` 和 `promo_qa.diagnostics`。按需加 `--route montage`、`--ref`、`--storyboard` 或 `--read-windows`。最长与最短拍的 4× 时长反差、CV、>80 px/帧时的模糊、读窗背景运动、参考爆发数和音乐留白占比都只作线索。
- 想定位近静止或构图停滞时用 `stillness_check.mjs` 或加 `--stillness`。读字区间用 `--reading-windows "1.5-3.2"`，已知切点用 `--cuts "6,8"`。

## 长片与人物

长片与人物沿用[片段状态和总装](guide.md#片段状态和总装)，分段与成片做静止检查，单段用段内时码，总装用全片时码。工程用 `probe` 查轨迹、接点和出画，`check` 查确定性与布局，`legible` 核对实际读字与字幕、章节区域。Remotion 做等效测量。

| 场景 | 必跑 | 条件适用 | 人工补证 |
| --- | --- | --- | --- |
| longform | 分段静止检测、总装与原声时间映射、成片媒体／静止终检 | 读字时检查投影字高与实际字幕，混音有署名要求时查 credits | 1× 复述原理变化，核对词点、长静音和章节交接 |
| avatar | 原声对齐、人物小窗运动与过渡、成片媒体／静止终检 | RunningHub 接缝和异常段查遮盖；有实机录屏查隐私 | 实际播放看口型和手势，试听是否有重复人声 |

```text
node scripts/packaging/stillness_check.mjs --video <片段.mp4> --reading "1.5-3.2" --cut "6.0" --out <新目录>
python scripts/packaging/qc_scan.py <成片.mp4> --expect-duration 20 --stillness --reading-windows "1.5-3.2" --expected-still "1.5-3.2" --cuts "6,8" --audio-plan <计划.json> --build-meta <构建.json>
```

读窗只豁免窗口内的近静止与构图统计，整幅定格另用 `--expected-still`。读窗外近静止占比 ≤50%、连续 ≤2 秒；32×18 构图保持超 2 秒的累计占比 ≤20%、单次 ≤4 秒。核对真实切点前后帧；只有画面原本留给字幕／章节的区域才测遮挡。技术扫描后回到[正式总装与状态登记](guide.md#片段状态和总装)。

## 主混音和拟音

口播锁定原声，音乐／Foley 主导片用片长。用 `audio_mix.py` 输出 48 kHz 双声道；人声默认 −16 LUFS，无人声的配乐默认 −16 LUFS。主混音默认上限 −2 dBTP，最终 AAC 编码复测 ≤−1.5 dBTP。核对唯一主混音来源、许可与署名。

长静音候选默认按 −50 dB 持续 2 秒标出。按[声音手册](../craft/sound-and-judgement.md)试听密集、稀疏和揭示段落。

需声音自审时，在计划的 `reviewWindows` 指定 `[{"name":"揭示","fromSec":8,"toSec":8.5}]` 等区间，以 `--window-stats` 输出每窗实际触发数及限幅前 music／Foley RMS dBFS。安静总线以 null 表示。重测实际编码，记录听辨结果与返修时码。
