# 声场、混音与导演诊断

## 试听实际成片

对本地编码文件按动作时码取声，保留原速和相对音量。先听最密、最疏、揭示和收尾，再连续覆盖全片。需要辨别高频、相位或声像时用 `--stereo` 取较短的 48 kHz 双声道片段。下面的命令从技能目录运行。

```sh
python scripts/packaging/audio_preview.py film.mp4 --start 12 --duration 6 --base64
python scripts/packaging/audio_preview.py film.mp4 --start 12 --duration 3 --stereo --out listen.wav
```

支持音频块的执行器应直接把第一条命令的完整标准输出交给音频接口。例如支持下列接口的执行环境可在同一次调用内使用以下写法，其中 `cmd` 为上述第一条命令。建议从单声道每段 6 秒、双声道每段 3 秒开始，逐段递增起点，最后一段按余量取声。为每次调用预留足够的输出空间。

```js
const r = await tools.exec_command({cmd, max_output_tokens: 600000});
if (r.exit_code !== 0) throw Error(r.output.slice(-300));
audio({type: "audio", mimeType: "audio/wav", data: r.output.trim()});
```

若输出被省略，优先将同一时码截短到 2 秒单声道复测，单独发送一个音频块。小段可听时，将原区间拆短后依次回传，不能只增大文本预算。仍无声音时，检查执行器是否截断、WAV 长度字段和音频块类型。工具会将 PCM 封装成长度确定的 WAV。只有收到可听内容后才记录听感，按时码标出干扰主动作的声音、对应声部和修订后的听辨结果。分轨排查后回到实际编码复听。若通道仍不可用，分别说明已完成的技术检查与待听区间，保留视听签核。

## 定曲与声音主次

先用同一段画面试听候选曲，记录每首曲在哪个动作成立、在哪个揭示抢拍，写下选曲 verdict 与获准使用的曲目、版本和区间。音乐主导时按乐句编排爆发与留白；实录 Foley 主导时，从画面事件导出接触时点和声像，让音乐给主动作让位。

一分钟以内的宣传片默认取一条连续乐句贯穿全片：反推一个入点让原曲重拍落在主撞击或揭示帧上，让位控制在 2–3 处、各约 −3 到 −4.5 dB 并柔和淡入淡出。频繁跳段和十几处重手压音会让律动断气，听起来像卡顿。确实要硬停进静音时，只留一处，放在金句或品牌落版前，并说明理由。

宣传片与品牌预告在配好 RunningHub 消费级 `NORMAL` Key 时，**优先**按本片分镜情绪、BPM 与调性，用本技能自带的 [`scripts/packaging/rh_audio.py`](../../scripts/packaging/rh_audio.py) 定制 Suno V6 纯音乐 `bgm`（`2131693755437768706`，默认纯演奏）与同调同拍音效 `sfx`（`2131693155992039425`），按积分结算且无需安装其他技能。生成前须经用户确认计费，可先用 `--dry-run` 离线核对参数；生成后须实际解码、配合画面实听并用 `--window-stats` 复核混音后才能入片，获准复用的优质纯器乐归档至 `~/.onecut/music/launch-modern/` 并在 `CREDITS.md` 补记来源与许可。

未配置 Key、离线环境或长口播科普走本地分级曲库：宣传片优先检索 `launch-modern/`，科普／长口播的低密度铺底用 `minimal-pulse/`、`ambient-calm/`。宣传片不得从科普铺底池拿不合气质的曲目充数；本地无匹配且不走在线生成时，在选案阶段主动索取授权曲目并写明建议曲风与 BPM，或明确提议实录 Foley 主导（无 BGM），让拟音逐点对齐画面动作。

裸 `om music-id` 只给离线声学特征和曲库近似排名。需确认原曲时，取得切片上传许可，并用 `--online` 接可用的 AudD 或 shazamio 指纹服务，记录是否实际匹配。实录接触声注明录音者或授权来源；合成音可做抽象揭示，按合成来源登记。可用 `foley.requireRecorded` 限定实录计划，用 `--events` 与画面共用事件时钟。

## 让接触声处在同一个空间

用同一组实录开关、键盘、纸或玻璃拟音，优先项目实录、本地已获许可的库及 OneCut `om samples`。`~/.onecut/music` 和 `~/.onecut/sfx` 可管理本地授权素材。同一声场用约 **1.1 秒 T60** 的短房间混响和约 **12 ms** 预延迟，按前后景控制发送量。OneCut 通过 `OM.sfx(kind, at, {files, varispeed, hp, room, pan, panTo})` 设单事件，用 `om sound <镜头目录> --stems` 试听音乐、Foley 和特效。统一混音的 `audio_mix.py` 内有短反射（`roomDelayMs`、`roomGain`）；需要完整房间尾音时，用同一房间处理素材或分轨，再送入主混音。

UI Foley 从 `220Hz` 四阶高通起步，需要时用 `3kHz` 附近 `+3..+5 dB` 提升清晰度。低于 `300Hz` 主要留给音乐，主揭示至多一个低频重击。试听最疏与最密的 0.5 秒，核对频段拥挤情况。案例中主要起音在 `60 ms` 内的 `1–6 kHz` 能量相对音乐为 `-3..+11 dB`，可作为诊断起点，人声词头和数字始终清楚。用同一事件的屏幕 x 位置设声像，近处接触声靠前，远处由少量房间尾音承托。

密集等距接触（约 20 个以上／秒）会形成约 24 Hz 的周期性“青蛙叫”。保留能数清的前景撞击，间隔低于约 40 ms 时优先减掉弱事件。用约 4 ms 的无调短瞬态、多次实录变体、固定种子时间扰动与音高轮换。密集点进较暗的低音量颗粒层。OneCut 的 `periodicity()` 辅助诊断（`peak >= 0.45` 提示试听）。连续运动可用 `|d log(zoom)/dt|^1.3` 调气流，或以速度 × 压力调纸张摩擦。时间轴快速拖动可用原素材 40 ms 加 Hann 窗的短颗粒，约每 22 ms 取样。

## 音乐留白与旧工程接入

在同一关键画面区间对听获准候选曲，只有一首时用原声或纯 Foley 作对照。把画面起止、候选文件及源曲乐句入出点、选中乐句帮到哪个视觉动作、在哪个词头或接触帧让位，记入音乐计划，供下次按相同入点复听。课程和口播可直接保留清晰人声，按内容需要决定是否铺乐。

`--window-stats` 保留各复听区间的宽带 RMS，并在 `onsetBand.onsets` 列出每个实际入混事件后 60 ms 的立体声 Hann 窗 1–6 kHz 能量差（Foley 减音乐，dB）。两声道各自取频谱再合计能量，差值为正表示该频带内 Foley 较强。无可比能量时返回 null，片尾不足窗长时记录实际样本数并补零。

产品短片可用同一首音乐顺时推进，案例的 50–70% 覆盖率只作诊断起点，覆盖长度依揭示和实录声决定。分析参考音乐后，本地选曲走 `om music-pool --map` 和 `om music-map <曲目> --click <目录>`。低频与全频拍点偏差大于约 20 ms 时按听感定拍。先利用曲子自带的弱拍、空拍与尾音。需要时给人声适度下潜、快起约 350 ms 释放，从听感和分轨核对。关键揭示可比铺垫高约 3–4 LU，成片以 [项目混音和峰值规则](../packaging/production-and-qc.md#主混音和拟音)交付。

硬静音窗口留给独立全屏宣言或有明确因果的单独揭示。UI 画面定格读字时保留轻音乐律动、柔和降音量或原生声场，避免无声且不动产生卡住错觉。实机对话和操作原声按 1× 保留，音乐可退下。

```js
OM.music({file: 'assets/audio/track.mp3', dropouts: [{from: 10.95, to: 11.80, mute: true, fade: 0.08}]})
```

`audio-plan.json` 对应使用下列可选字段。示例把全屏宣言处的音乐压低 `14 dB`，在另一个独立宣言处切掉音乐。

```json
{
  "bgmMode": "custom",
  "file": "track.wav",
  "dropouts": [
    {"fromSec": 10.95, "toSec": 11.8, "gainDb": -14, "fadeSec": 0.08},
    {"fromSec": 17, "toSec": 17.4, "mute": true}
  ],
  "foley": {
    "presenceLiftDb": 3,
    "events": [{"timeSec": 2.6, "kind": "click", "pan": -0.45}],
    "mapping": {"click": {"sourceType": "recorded", "source": "本期按键实录", "license": "作者授权", "files": ["switch.wav"], "gain": 0.08}}
  }
}
```

时间为全片秒数，`0 <= fromSec < toSec`。`gainDb` 必须非正，默认 `-14`。`mute: true` 将窗口内音乐归零。`fadeSec` 默认 `0.085`，在窗口两侧作余弦过渡，设置 0 可硬切，重叠时取衰减更深的包络。衰减在纯音乐总线上处理，人声和 Foley 随后进入成片主混音并共用真峰值限制器。`presenceLiftDb` 默认 0，非零时给 Foley 附加 `treble=g=<dB>:f=3000`。字典事件的 `pan` 在 `[-1,1]`，左负右正，设 0 居中。旧数组事件或缺 `pan` 的字典继续轮询原声像，旧计划可以省略这三个字段。

## JN-01–JN-14 诊断表

OneCut `om qa` 对前十项提供查错线索，所有媒介按同一症状看导出。后四项以样帧、分轨、响度测量和 1× 审片人为判定。

| 编号 | 症状或报告 | 最小修复模式 |
| --- | --- | --- |
| JN-01 | `firstFrame.empty`。首帧前景像素不足约 3%、边缘不足约 1.2%，只剩空底或小点 | 在 `t = 0` 放进主角、启动控件或可见标题片段。导出 feed 尺寸首帧 |
| JN-02 | `opening.flat`。前 5 秒能量峰值低于约 1.5，或死静累计达 1.5 秒 | `zoomThrough(t,0.35,0.9,box,viewport)` 或用可见接触启动，1.5 秒前出现决定性动作，5 秒内交代首次结果 |
| JN-03 | `carryScore < 0.7` 或接点被标为 `bare/anchored`，像换页或幽灵叠化 | 让同一 `data-om-id`／`OM.region` 跨 `at ± 0.4s` 保持可见，以 `morphRect/hop/iris` 连起两边。低于 0.5 会触发连续性失败 |
| JN-04 | `readWindows.status === 'fail'`。超过约 12% 的合格区域持续变化逾 0.25 秒 | `{mode:'read',settle:0.25}`，固定背景与字缘。只有必要实机小窗才声明 `live: [[x,y,w,h]]` |
| JN-05 | `cadence.cv < 0.25`，四个以上镜头均匀换拍 | 用 0.45–0.75 秒爆发和 2.2–3.2 秒读窗，复核 `maxDur / minDur >= 4` |
| JN-06 | `curves.status === 'fail'`。归一化位移大于 80 px/帧且无快门多采样 | `op.bind(root)` 或 `OM.screenTravel.track(...)` 提供帧间位移，再以 `om render --blur` 输出 |
| JN-07 | `framingVariety.staticBoxTrap`。主体在同一框内超过约 65% | 用 `{mode:'impact',margin:0.06}` 抢进一个细节，之后 `{mode:'pullback',margin:0.18}` 交代关系 |
| JN-08 | `pops.length > 0`。关键边界一帧闪现 | 用 `om look --at <秒> <镜头目录>` 查边界，把显示状态统一由 `t >= start && t < end` 求值，GSAP `fromTo` 按需设 `immediateRender:false` |
| JN-09 | `continuity.inframe` 有出画或不可见的对象 | 给必入画对象加 `data-om-inframe`，把 `margin` 从 0.14 加到 0.18 以拉开，并逐帧看画面边界 |
| JN-10 | `flatFilm`。整体能量均值低于约 0.6 且每分钟不足 3 切 | 按 `op.view(t,depth)` 区分三个深度，交替微观与全貌，加入与叙事有关的词或部件动作 |
| JN-11 | 中文字重跳变、替换字形或单字悬在下一行 | 打包实际的 Noto Sans SC 500/700 或 LXGW WenKai 500，按语义换行，静帧核对每种语言 |
| JN-12 | 浅色卡片发白，投影光晕盖住白字 | `om theme check <Look>` 查墨色／底色 4.5:1 与弱字 3:1，光晕收敛到字背后，复核合成后像素 |
| JN-13 | 配乐盖住词头，或定格 UI 同时无声像卡死 | 保留 `read` 矩阵，使用 `dropouts: [{fromSec,toSec,gainDb:-8}]` 轻压或用曲子自带空拍，维持听得见的节奏 |
| JN-14 | 组合响峰超过约 −1 dBFS 或留白处有底噪 | 用主混音限制器、`-16 LUFS` 目标与分轨响度，查编码后峰值。通过 `om music-map`／`om ref` 或波形核验确需安静的窗口 |

用短 GOP H.264（如 `-c:v libx264 -crf 24 -tune fastdecode -g 12 -movflags +faststart`）准备需要频繁随机 seek 的视频中间件。单凭报告可能漏掉单页 Ken Burns、极细侧栏漂移、3D 遮蔽和亮点掩盖的停滞。最终用连续画面同听感复核，返修后重查接点和对应的母片时段。
