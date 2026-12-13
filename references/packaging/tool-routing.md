# 工具路由

## 画面素材与最终合成

商业 UI、排字和字标默认使用可寻帧的 OneCut 工程。用户指定或能提供逐帧求值、运动采样、投影字高与布局的等效验证时可用 Remotion。Blender／Three.js 渲染、实录、照片和 AI 视频可作为 `assetSources` 进入合成。`compositionSource` 指向实际图形工程目录，使用状态管理时，宣传片片段的 `--tool` 登记最终引擎。`pip_render.py` 仅用于人物口播的基础合成兜底。

字幕与章节分别占用实际启用的区域。1080p 横屏字幕为 y=896..1016，章节为 y=1032..1080。纯音乐且没有字幕、章节的宣传片使用全画幅。有人声时锁定干声与词点，纯音乐或动作声主导时按曲目与接触事件定时。主混音由 `audio_mix.py` 输出，技术指标见[制作与质检](production-and-qc.md)。

## 按镜头目的选媒介

| 镜头要让观众看到什么 | 实现方式 | 常用素材制作工具 |
| --- | --- | --- |
| 情绪开场、戏剧冲突、角色表演、讽刺吐槽 | 用当前环境的图像生成工具或 `baoyu-cover-image` 确定角色与关键画面，沿用主角设定和镜头接力点。可做分层手绘插画，或用本技能自带的 [`scripts/packaging/rh_video.py`](../../scripts/packaging/rh_video.py) 调用 Seedance 2.5 或 HappyWan 做参考生视频、首尾帧图生视频。默认离线预览，按[总控授权](../../SKILL.md#用户确认与授权)取得用户对积分计费的明确同意后才加 `--yes` 提交。 | `ai-video`、`remotion` 或 `external` |
| 原理机制、拟物流程、数据对比 | Remotion 用 [motion-kit.ts](../../assets/remotion-template/src/lib/motion-kit.ts) 和 [craft.ts](../../assets/remotion-template/src/lib/craft.ts) 实现有受力的对象与统一材质，按需用 SVG、GSAP、Flubber 或 PixiJS。真实数字保留口径。 | `remotion` |
| 空间尺度、立体光影、机制本身的粒子、黏土／风格化角色 | Three.js / R3F，后期包在 `PostFX`，着色器放进 `ShaderPlane`；环境接入 Blender MCP 时可直接驱动 Blender 建模、黏土／风格化造型与布光，再导出 GLB 进 Three.js 或离线渲染；也可用 OneCut 的 `step-record --gpu` 采样 Three.js。见 [3D 与材质](../craft/3d-and-materials.md)。 | `threejs`、`onecut` 或 `external` |
| 公式推导、几何定理、板书科普 | 用 Manim 制作公式变形与几何逐步推导镜头，按项目帧率与画幅导出片段，再与 Remotion 的实图、字幕和多场景按同一时间轴总装。 | `external` |
| 手绘草图、水墨水彩、版画与分层插画 | 手绘草图用 Rough.js，水墨与水彩质感用 p5.js + p5.brush，版画与分层插画用 Canvas 2D 逐帧渲染；清晰 UI 读字层不压在常驻 `<canvas>` 上，导出或步进采样后交统一总装。 | `remotion`、`onecut` 或 `external` |
| 真实软件、终端、Agent 实操 | 网页产品用 `om.js record`（Playwright 录制并标动作帧）；原生桌面软件优先请用户提供脱敏截图／系统录屏，并用 `demo_prep.py` 烘焙隐私模糊并抽帧复核。像素复刻用 [Demo.tsx](../../assets/remotion-template/src/core/Demo.tsx) 的 `Window` 按真实界面做。单段高克制 HTML UI、光标、代码 Diff、数据卡与亮色/暖纸主题优先复用 [Craft Kit](../../assets/craft-kit/README.md)。复制[镜头壳](../../assets/craft-kit/starter/index.html)及所用原语、主题与运行时到合成工程内。父时间轴驱动各实例，用 `om check` 与 `om legible` 核对布局和读字，按需用 `om probe` 和 `om still` 查运动和输出帧，再用 `om render` 导出。用真实反馈节点对齐点击和结果。 | `live-capture`、`remotion` 或 `onecut` |
| 参考节奏、音乐及拟音 | 用 `om.js ref` 查参考片的剪点和节奏，`music-pool --map` 探查本地曲库，`music-map` 核对具体曲目的节拍、弱拍和留白。宣传片在配置 RunningHub Key 且经用户确认积分计费后，优先用本技能自带的 [`scripts/packaging/rh_audio.py`](../../scripts/packaging/rh_audio.py) 按本片情绪与拍点[定制 Suno V6 纯音乐与同调音效](../craft/sound-and-judgement.md#定曲与声音主次)（内置公开应用 ID，无需其他技能）；离线或未配 Key 时在 `~/.onecut/music` 优先检索 `launch-modern/`，科普铺底用 `minimal-pulse/`、`ambient-calm/`。无匹配时向用户索取授权曲或提议纯实录 Foley（登记 `bgmMode: none`）。UI 点击拟音可查 [Craft Kit 拟音包](../../assets/craft-kit/sfx/manifest.json)、`~/.onecut/sfx` 或 `om samples`，核对录音来源与许可。 | 写入分镜及混音计划 |

当环境已接入 Blender MCP 但探活显示本地端口（默认 `localhost:9876`）未连通时，先由 Agent 主动查找本机 Blender 可执行文件并在后台拉起（需要时通过启动脚本调用 `bpy.ops.blendermcp.start_server()` 或等待插件监听就绪）并复检一次；仅在本机未装 Blender、未装插件或拉起后仍不通时，再告知用户手动开启或改走 Three.js 等其他媒介。一个大段可以采用多种媒介。按实际合成引擎登记该段的 `--tool`，将镜头来源、拟音事件和交接点保存在段目录。上传用户素材或付费生成前按 Skill 的授权规则执行。

商业 UI、排字、图表和常规 3D 优先用 OneCut、Remotion 或 Blender，保留可编辑工程，避免为这些镜头消耗视频模型积分。

## OneCut CLI

本 Skill 在 `vendor/onecut/cli/om.js` 内置 OneCut CLI，采用 MIT 许可，零 npm 依赖。下列命令中的 `om` 对应 `node <skill>/vendor/onecut/cli/om.js`，其中 `<skill>` 是 Skill 目录的路径。在 Skill 目录内可直接执行 `node vendor/onecut/cli/om.js`。用实际路径替换占位项。报告、字体、分轨与导出都写进本期镜头或项目目录。新建 OneCut 镜头目录请直接用 `om templates` 与 `om new <镜头目录> [--template <模板名>]` 脚手架生成（自动写入运行时与依赖），不要手工进 `vendor/onecut/templates/` 猜路径拷贝。

```text
om grab <网页URL或目录> <输出目录>
om templates
om new <镜头目录> [--template <模板名>]
om ref <参考视频> --out <节奏报告目录> --json
om theme list
om theme check <Look或主题.json>
om theme from-shot <截帧.png> --mode clean --faces porcelain --out <主题.json>
om theme apply <Look或主题.json> <镜头目录> --cjk noto
om theme sheet --out <主题总览.png>
om swatch <concepts.md> --out <三方案色板.png>
om look <id|--at 秒> <镜头目录>
om still <镜头目录> --at 0,1.5,3.2 --out <静帧目录>
om probe <镜头目录> --out <运动报告目录> --json
om check <镜头目录> --zones <zones.json>
om legible <镜头目录> --zones <zones.json> --px 24 --squash 0.6
om qa <导出片段或连续UI片.mp4> --no-strict --dir <镜头目录> --route continuous --json
om render <镜头目录> --fps 30 --blur --no-audio
om render <镜头目录> --blur --plate 2 --final --gpu --no-audio
om step-record <可步进的WebGL页面> --out <帧目录> --dur 4 --fps 60 --gpu
om samples [build]
om sound <镜头目录> --stems
om music-id <参考视频或音频> --json
om music-pool --map
om music-map <本地曲目> --click <听拍目录> --json
om record <录屏配置.json> --out <录屏目录> --json
```

`om probe` 查未标场景跳变、速度、出画，`om check` 查确定性、样式和布局，`om legible` 查文本投影与禁区。实测 WebGL 时给 `probe`、`legible` 和 `still` 加 `--gpu`。无文字的镜头记录适用性，可用 `legible --allow-empty`。导出后按需用 `om qa --no-strict` 按 `continuous|hybrid|montage` 选叙事路线，用 `--read-windows <文件>` 或根节点数据传读窗。

裸 `om music-id` 离线按声音特征为本地曲库排序。仅在可上传音频切片且配置 AudD 凭据或可用 shazamio 服务时加 `--online`，以服务返回的匹配确认原曲。装饰性粒子、彩纸按[视觉工艺](../craft/visual-craft-and-themes.md)处理。

渲染选项按镜头组合。`--blur` 用于高速动作，`--plate 2` 用于支持 plate 的慢推 UI，`--final` 设 60 fps 和 2× 输出缩放，`--gpu` 用于硬件 WebGL，`--no-audio` 交纯画面供统一挂载主混音。分段输出尺寸与安全区按总装要求复核。实录交接后按隐私流程检查。
