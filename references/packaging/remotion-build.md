# 用 Remotion 导出：工程、工具和技术约束

按[导演手册](director-playbook.md)定好参考图与逐拍看点后，使用本页搭建 Remotion 镜头。与录屏、AI 或 3D 工具的交接按[工具路由](tool-routing.md)执行。命令从 Skill 目录运行，渲染命令从生成的 Remotion 工程运行。

## 目录

1. 起一个工程
2. 工程里有什么
3. 人物层
4. 确定性渲染与 UI 清晰度
5. 渲染
6. Node.js 装不上时的备用做法

## 1. 起一个工程

```bash
python scripts/packaging/timeline_edit.py --workdir <项目目录> --gap "after:下一个阶段:1.5" --gap "after:两段视频吧:20:hide" --tail 3   # 需要时
python scripts/packaging/remotion_new.py --workdir <项目目录> --mode avatar --size 1920x1080 --bgm 音乐.flac --bgm-offset 3.1
```

- `--size`：成片尺寸。竖屏人物做横屏片必须给；给过一次就记进 `film.json`（`lockSize`），以后重跑不会被改回人物视频的尺寸。
- `--fps`：成片帧率（例如 60）。给过一次就记进 `film.json`（`lockFps`）；不给时用人物视频的帧率（24）。以前手改 film.json 的帧率，重跑准备脚本就被打回 24。
- 背景音乐比成片短时自动按小节接长（开头原样、中段整小节循环、曲子原本的结尾对片尾），输出里 `bgm.looped` 说明怎么接的；节拍按接长后的音乐测。
- 手改过字幕又锁定（`captions.locked`）之后，如果逐词时间变了（timeline_edit.py 删插了空档），输出里 `captions_stale: true` 并在 stderr 提醒：字幕时间已经对不上。删掉锁、重跑生成，再把手改的地方重做一遍。
- `--bgm`、`--bgm-db`（默认 12：音乐比人声低 12 分贝；18 分贝实测偏小）、`--bgm-offset`（从音乐的第几秒开始，让音乐的高潮对上某句话）：写出 `public/bgm.wav`、`film.json` 的 `bgmGain` 和 `data/beats.json`。在 `Film.tsx` 里放 `<Html5Audio src={staticFile('bgm.wav')} volume={f => film.bgmGain * …}>`，插外部片段的段落再压低约 12 分贝、片尾淡出。
- `timeline_edit.py` 的产物在 `<项目目录>/package_src/`，`remotion_new.py --workdir` 会自动用它。
- 手改过 `captions.json` 后建一个空文件 `src/data/captions.locked`，以后重跑不会覆盖。

它做三件事：把模板（`assets/remotion-template`）复制到 `<项目目录>/package`；接上共用的依赖；调 `remotion_prepare.py` 放素材。已经存在的文件不会被覆盖，所以写好的画面是安全的；换了人物视频或配音后重跑它就能更新素材。

- **依赖只装一份**，在 `~/.digital-human/remotion-runtime`，每个工程用目录联接指过去（不然每条片子要再占约 900 MB）。没装时脚本会自动装上（连同 Node.js 和渲染用的浏览器），并在输出的 `installed` 里列出来；装不上以退出码 7 结束并说明原因。
- **不在一条龙流程里时**（用户自己拍的口播，只做包装）用 `--project <工程目录> --presenter 人物.mp4 --voice 原声.wav --words words.json`。
- **人物视频还没出来时**可以先用一张静态图配上原声做一段占位视频起工程，把画面先写出来；人物视频好了再重跑一次 `remotion_prepare.py` 换进去。
- `remotion_prepare.py` 放的东西：人物视频 → `public/presenter.mp4`；原声转成双声道 → `public/voice.wav`；逐词时间 → `src/data/words.json`；字幕 → `src/data/captions.json`（给了 `--copy 文案.txt` 就按原文做：一句一条、保留标点；没给才退回按识别结果分行）；尺寸、帧率、时长、音效音量 → `src/data/film.json`；字体 → `public/fonts/sub.ttf`（`--font` 指定用户给的字体）。人物或长片工程还会放几个合成的短音（`public/sfx/`），只是现成的原料，用不用、另做什么音色由设计决定。

模板的 `core/Demo.tsx` 导出 `<GlowHighlight>`，`<Window>` 在静止阅读期自动退出 3D 合成层。`data/beats.json` 提供节拍、低频相位提示和配乐留白。按第 4 节处理阅读态，按实际成片试听核对节拍。

字幕由 `captions_from_copy.py` 按原文案生成：一句一条，句中的标点、小数点、英文空格都保留，长句在逗号处分开，每条至少停留约 1 秒。一行放得下多少字用 `remotion_prepare.py --max-chars` 调（横屏默认 22，竖屏约 14；按实际启用的字幕和章节分别测量占区，无叠层的帧使用全画幅）。生成后把 `captions.json` 通读一遍，断得别扭的地方直接改这个文件。

真实素材（照片、截图、成片截帧）放到工程的 `public/assets/`。这条片子的设计说明写在工程根目录的 `STYLE.md`。

### 无数字人的工程

`--mode avatar` 是默认路线。`longform` 用配音时长和逐词时间，`--workdir` 优先读 `audio/`，再找 `out/`（若 Stage 1 在 `~/.digital-human/projects/<hash>/` 生成而包装在独立的 `<项目目录>`，先把 `out/merged.wav` 和 `out/words.json` 复制到 `<项目目录>/audio/`）。独立大段可用 `--project`，传入已对齐的本段原声和逐词时间。`promo` 可用 `--voice` 加 `--words`，也可用 `--duration` 做纯配乐或静音短片。两种路线默认 1920×1080、30 fps，显式设置的尺寸和帧率会锁定。给有口播的工程传 `--copy` 可按原文生成字幕。纯音乐 promo 的空字幕和空章节使用全画幅。仅启用其一时只留相应区域。纯配乐短片写出空字幕和逐词数据，提供 `--bgm` 时生成配乐与节拍数据。

```bash
python scripts/packaging/remotion_new.py --workdir <项目目录> --mode longform
python scripts/packaging/remotion_new.py --project <大段工程目录> --mode longform --voice <本段原声.wav> --words <本段逐词.json> --copy <本段文案.txt>
python scripts/packaging/remotion_new.py --project <宣传片工程目录> --mode promo --duration 20 --fps 30 --bgm <音乐文件>
python scripts/packaging/remotion_spec.py <工程目录>
```

宣传片样片过审后，从同一份源工程按终版帧率求值。例如 20 秒、60 fps 的无声画面执行 `npx remotion render src/index.ts Main out/picture.mp4 --fps=60 --duration=1200 --muted`。按目标秒数重新计算总帧数，用 `useVideoConfig().fps` 定时；输出到 `out/`。总装使用相同的已登记帧率。

- **长片（>3 分钟）大段音字切分与单归属**：当 Stage 1 产出一整条 `merged.wav` + `words.json` 而 Stage 3 按 `[t0, t1]` 独立大段制作时，用 `ffmpeg -ss <t0> -t <dur>` 切出该段参考音频，并将 `words.json` 内落在该区间的词时间戳减去 `t0`（裁至 `[0, dur]`）作为 `--voice` / `--words` 传给各段工程。走多段总装或混合工具的项目，各段仅导出纯画面（`--muted` / `--no-audio`）且不烧录片底字幕与 BGM，最终仍由未切分的原始 `merged.wav` 经 `audio_mix.py` 与 `assemble_segments.py` 统一挂载唯一主混音与字幕／章节；3 分钟内单工程 Remotion 人物包装才直接用 `--workdir --bgm` 由 Remotion 自身出音字。

### 主混音和交付巡检

```bash
python scripts/packaging/audio_mix.py --plan audio-plan.json --voice merged.wav --events foley-events.json --out master-mix.wav
python scripts/packaging/qc_scan.py <成片> --stillness --audio-plan audio-plan.json --build-meta master-build-meta.json
```

- `audio-plan.json` 的 `bgmMode` 取 `pool`、`custom`、`composed` 或 `none`。配乐可用顶层 `file` 覆盖全片，也可用 `segments` 安排多个包含 `file`、`startSec`、`endSec` 的片段。每段可设 `offsetSec`、`targetLufs` 和 `trimTailSec`。`crossfadeSec: 0` 可保留剪点与段间空档。配乐和 Foley 从 `poolDir`、`sfxDir` 查找，相对路径也可放在计划文件旁。两目录默认位于 `~/.onecut/music`、`~/.onecut/sfx`。
- 有配音时默认按全长归一到 −16 LUFS。纯配乐或静音工程用 `--duration` 指定时长。Foley 事件用 `[秒数, 类型]` 或 `{"timeSec": 秒数, "kind": "类型"}`，在 `foley.mapping` 里为每类配置本地 CC0 素材的 `files` 列表、`gain` 和 `maxSec`。输出为 48 kHz 双声道 WAV，默认真峰值上限 −2.0 dBTP。静音输出的 `truePeakDb` 为 `null`，表示负无穷。
- 导出成片时，构建记录用 `audioSource` 指向实际挂载的主混音文件，用 `bgmMode` 对应混音计划。仅用干声时，在计划里声明 `"bgmMode": "none"` 并填写 `reason`。`creditsRequired: true` 时加 `--credits <署名文件>`。按[制作与质检](production-and-qc.md)补传读字窗口和切点，以 `overall_pass`、`failures` 和 `stillness_pass` 判断门禁。

## 2. 工程里有什么

模板提供组件和确定性渲染工具，镜头按本期分镜与材质设计。

| 文件 | 作用 |
|---|---|
| `src/Film.tsx` | 这条片子的画面。模板里是一张白纸，每条片子从头写；组件拆成几个文件、怎么组织由你定 |
| `src/lib/words.ts` | `T("几个字", 第几次)`：口播里说到这几个字的时刻（秒）；`TT(…)` 每个字各自的时刻（逐字出现的大标题用）。原样找不到时依次试 `data/aliases.json` 里的别名、模糊匹配（错字不超过三分之一），都不行才报错，并给出最接近的识别文字 |
| `src/lib/beats.ts` | 背景音乐的节拍：`snap(t)` 吸到最近的半拍、`bar(t)` 找小节第一拍、`beatInfo(t)` 第几拍和离上一拍多久 |
| `src/lib/gsap.ts` | `useTimeline((tl, s) => …)`：用 GSAP 排时间线，每帧 seek 到当前秒数，读补间后的数值 |
| `src/lib/gl.tsx` | `<Stage3D>` 一块 3D 画布；`<ShaderPlane>` 铺满的片元着色器（默认当背景，`overlay` 当遮罩）；`<PostFX>` 后期特效容器；`GLSL_NOISE` 噪声函数 |
| `src/lib/motion.ts` | `useNow()` 成片时间、`useU()` 尺寸单位、`rng(种子)` 固定种子随机数、`clamp` 和两条基本缓动 |
| `src/lib/motion-kit.ts` | 运镜、受力、余振、错峰响应和接力空档检查 |
| `src/lib/craft.ts` | 五类材质、同心圆角、光学排版和固定种子防色带噪点 |
| `src/core/PresenterCard.tsx` | 人物卡：在命名站位之间移动、变形、滑出画面，竖屏人物进横屏、左右换位、角上小窗或圆头像都用它（见第 3 节） |
| `src/core/Presenter.tsx` | 简单版人物层：全屏，或缩小后放在右下角 |
| `tools/check-hooks.mjs` | 渲染前检查"先 return 再调 hook"（`render.cmd` 自动跑） |
| `src/core/Sfx.tsx` | 在某一秒响一声，整体响度已经压在人声下面 |
| `src/core/Subtitles.tsx` | 加载字体（`SubFont`），并带一个最朴素的一行白字字幕（底部居中、位置固定）。字幕长什么样是设计的一部分，可以自己写一个读 `data/captions.json`；不用它的字幕时也要 `import './core/Subtitles'` 来加载字体 |
| `src/core/ChapterBar.tsx` | 最朴素的底部分段时间轴：给它每段的名字和起始时间。样子同样由设计决定 |
| `src/core/gaps.ts` | 空档工具：`GAPS`（含片尾定格）、`guardGaps` 让讲者在空档里离场、`assertNoFrozen` 渲染时逐帧查（见第 3 节） |
| `src/core/Demo.tsx` | `<Demo>` 按锚点定位录屏、推近和表现点击，`<Window>` 放代码复刻的界面，`<Cursor>` 画光标，`<GlowHighlight>` 强调当前焦点 |
| `src/data/` | `words.json`、`captions.json`、`film.json`（含 `bgmGain`）、`beats.json`、`aliases.json` |
| `scripts/packaging/remotion_prepare.py`（Skill 内） | 准备工程素材和数据。`data/beats.json` 包含 `tempo`、`offset`、`beats`、`downbeats`、`lowBandPhaseOffsetMs`、`phaseWarning`、`breaks`、`dropouts` |
| `render.cmd`、`remotion.config.ts` | 验证过的渲染参数；渲染前先跑 hook 检查和类型检查 |

### 已经装好的库：技术栈不设限，目标是动画尽可能好

所有工程共用一份依赖（`~/.digital-human/remotion-runtime`），直接 `import`，不用再装、不用改 webpack：

| 要做什么 | 用什么 | 注意 |
|---|---|---|
| 3D 物件、场景、灯光、粒子机制 | `three`、`@react-three/fiber`、`@react-three/drei`（圆角盒、环境光、轮廓线、Float……）、`@remotion/three` | 放在 `<Stage3D>` 里；姿态、位置全部由 `useNow()` 算，不用 `useFrame` 累加，不用物理引擎逐帧积分 |
| 辉光、景深、色差、噪点、暗角 | `@react-three/postprocessing` + `postprocessing` | **一律包在 `<PostFX>` 里**；直接用 `<EffectComposer>` 时 3D 画布挂上后的第一帧是黑的（单帧静帧全黑、并行渲染每个页面的第一帧黑，实测） |
| 全屏着色器（极光、溶解、扫光、像素格、液体转场） | `<ShaderPlane>` + `GLSL_NOISE` | 当背景用默认值（不透明、最先画）；当盖在上面的遮罩用 `overlay`。透明材质会画在不透明物体之后，当背景用会把 3D 物件盖住 |
| 复杂的编排、缓动、stagger、路径动画 | `gsap`（`useTimeline`） | 时间线永远暂停、每帧 seek；不要 `tl.to(ref.current)` 直接改 DOM，不用 `gsap.ticker`、`delayedCall` |
| 形状变形 | `flubber`、`@remotion/paths`、`@remotion/shapes` | 路径插值的函数用 `useMemo` 建一次 |
| 噪声驱动的晃动、漂移 | `simplex-noise`、`@remotion/noise` | 种子固定 |
| 图表、比例尺、曲线 | `d3` | 只用它算数，DOM 由 React 画 |
| 现成的 Lottie 动画 | `@remotion/lottie` + `lottie-web` | 用 `<Lottie animationData>`，它自己按帧号定位 |
| 大量 2D 精灵、滤镜 | `pixi.js` | 每帧手动 `app.render()`，不用它的 ticker |
| 场景之间的转场 | `@remotion/transitions` | 注意 `<TransitionSeries>` 里帧号会重新数，用到 `useNow()` 的组件不要放进去 |
| 运动模糊 | `@remotion/motion-blur` | 很费渲染时间，只给快速移动的大元素用 |

需要上面没有的能力就现装（`npm i` 装进 `~/.digital-human/remotion-runtime`，并把版本写进技能模板的 `package.json`，不然下次重装会丢），只要满足第 4 节。

## 3. 人物层

### 人物卡（`core/PresenterCard`）：站位由设计定

```tsx
const POSES = {
  R:    {x: 1187, y: 104, w: 583, h: 778, r: 0},    // 右侧大卡（竖屏人物裁成 3:4）
  C:    {x: 668,  y: 104, w: 583, h: 778, r: 0},    // 居中打照面
  MINI: {x: 1666, y: 690, w: 190, h: 190, r: 22},   // 底边落在字幕和章节安全区上方
  OFF:  {x: 2040, y: 104, w: 583, h: 778, r: 0},    // 出画也是一个站位
};
const KEYS = [[0, 'R'], [T('所以我') - 0.25, 'MINI'], [T('牛吹完了') - 0.2, 'C'], …];
<PresenterCard poses={POSES} keys={KEYS} focus={[0.5, 0.25]} decorate={(box, t) => ({front: <角标和标签/>})} />
logCardSpec(POSES, KEYS, film.duration);   // Film.tsx 末尾
```

- 每个 key 从它的时刻开始，用 0.65 秒平滑地换到新站位（位置、大小、圆角一起变）。
- 换边（左 ⇄ 右）尽量放在满屏动画盖住画面的那一刻，观众看不到人物横穿画面。
- 站位是像素坐标，按 `--size` 定下的成片尺寸排；底边留给字幕和时间轴。
- 没有特别要求时，人物以右侧为主，缩小时在右下角。

### 简单版（`core/Presenter`）：全屏 ⇄ 右下角小窗

人物视频和成片同样画幅、只需要"全屏讲 / 缩到角上让内容"时用它：

```tsx
<Presenter runs={[[t1, t2], [t3, t4]]} hide={[[t5, t6]]} corner={{w: 0.3, h: 0.3, radius: 0.2}} decorate={(box) => ({back: …, front: …})} />
```

- `runs`：这些区间里人物缩到右下角，其余时间全屏。相邻的内容段之间只隔一两秒时把区间接起来，不要让人物来回缩放。
- `hide`：这些区间里隐藏人物。小窗可向右滑出再滑回。全屏切换时用前景遮挡或改用 `PresenterCard` 的出画站位，让进出过程在画面里成立。
- `corner`：缩小后的宽、高、边距（画面短边的比例）、圆角（0 直角到 1 最圆）、过渡时长、头肩中心 `focus`、小窗里再放大多少。先看一眼人物视频的抽帧，确认头肩在哪再填 `focus`。
- `decorate`：给小窗加边框、投影、装饰，拿到的是小窗这一刻的位置和大小。

简单版缩小后的位置固定在右下角；要放别处就用人物卡。大小、形状、边框、什么时候缩由设计决定。右下角的小窗、它扫过的路径，都要和主画面的内容、字幕一起排，不要互相盖住。画面底部留给字幕和时间轴（见 design.md）：把小窗的下边距 `marginY` 设到让它的底边落在这条带子上面（字幕加时间轴占底部 20% 时，`marginY` 约 0.2）。

**人物可以整场不出现，但消失和再出现要有来路。** 有的场面让动画占满整个画面更好，这时把人物隐藏掉是允许的。要注意的是进和出的方式——人物在右下角原地淡出、过一会儿又原地淡入，像被开关拨了一下，很突兀。三条规矩：

- **时机优先放在换场处。** 人物的消失和出现尽量落在两场之间，观众看到的是“这一场有人、下一场没人”，而不是一场中间多出或少掉一张卡片。
- **离开得短，滑出、滑入。** 像别的贴纸一样从画面外进来、往画面外出去（`hide` 已经是这样做的）。脸上不做回弹，只用平滑的缓入缓出。
- **离开得久，回来时先全屏打个照面，再缩到角上。** 挑一句对着观众说的话让人物全屏回来，停一两秒再缩小：让 `hide` 的区间结束在下一个 `runs` 区间开始之前一两秒。

必须在一场中间进出时（比如遮盖人物视频里出问题的几秒），用滑出、滑入，不要原地淡入淡出。

**插了空档就必须用 `core/gaps.ts`。** timeline_edit.py 插的空档里，人物视频补的是定格帧；讲者在空档里露面，观众看到的是"人卡了一下又动起来"（实测用户看 5 秒样段就指出来了）。

```tsx
import {assertNoFrozen, guardGaps} from './core/gaps';
const KEYS = guardGaps(myKeys, POSES, {off: 'OFF', dur: 0.75, lead: 0.3});   // 空档前离场、空档结束那一刻回到原站位
assertNoFrozen(POSES, KEYS, {dur: 0.75, covered: (t, g) => …});            // 满屏转场盖住画面的时刻返回 true
```

- 满屏转场要**比空档早约 0.3 秒**开始盖住画面（讲者还在动的时候就被盖住），揭开时**越过空档结束约 0.5 秒**，和讲者回场重叠，中间不留空场。
- 讲者离场时停在**刚好出画**的位置（例如 x = 画面宽 + 40），一动就进画；放得太远，回场时会空等半秒。
- 片尾定格（`--tail`）也算一个空档，片尾定版卡同样要提前盖住。
- 片头空档里也一样：开场动画结束时讲者再滑进来（例如演示窗让出屏幕右侧，讲者沿同一边线滑入）。

**推近、拉远这类运镜在这里做，不交给视频模型。** 人物视频是按“镜头固定、人物大小不变”生成的（提示词里写前倾、推近，模型会把背景一起弄坏）。想在强调处推近一点、在换段时缓缓拉开，就在成片里对人物层做缩放：把 `<Presenter>` 包在一个按时间算缩放的容器里，缩放中心放在脸上，幅度小（1.03–1.12），用平滑的缓入缓出，只在人物全屏时做。

这个组件替你保证了几件容易出错的事，自己另写人物层时也要保证：

- **同一段视频、同一个时钟。** 全屏和小窗是同一个人物视频的两种展示，不是重新播放、不是静态头像。成片第 n 帧永远取人物视频的第 n 帧，和缩放、遮罩、是否隐藏无关；隐藏后再出现，人物仍然对着当前的口播。
- **只有一条人声。** 人物视频静音，声音只来自 `voice.wav`，否则会叠音。
- **等比缩放。** 宽高用同一个缩放系数，改变的是取景，不挤压人脸；要正圆就让宽高相等。
- **人物的缩放用平滑的缓入缓出**，脸上不做回弹和拉伸。

## 4. 确定性渲染与 UI 清晰度

这些和审美无关，是渲染方式和素材决定的。

- **画面只由当前帧决定。** 每一帧是单独渲的，而且多个页面各渲各的帧。用 `useNow()` 或 `useCurrentFrame()` 算出这一帧的位置、透明度、形状、进度，写进样式；不用 CSS 的 transition、animation，不用定时器，不依赖上一帧留下的状态。随机的东西用 `rng(种子)`。物理模拟、粒子这类本来要逐帧累积的东西，写成“给定时间直接算出状态”的形式。这样只渲一段、只出一帧，结果都和全片一致。
- **时间从逐词时间取。** 画面上的事件什么时候发生，用 `T("口播里的几个字")` 取，不凭感觉估秒数。识别文字有同音错字（人名、英文、数字），`T()` 里要写识别出来的那几个字；写完跑一遍找不到的词会直接报错。
- **`useNow()` 是整条片子的时间。** 用到它的组件不要包进 `<Sequence from=…>`，那里面帧号从 0 重新数。
- **预览用一条锁定人声。** `<Html5Audio src={staticFile('voice.wav')} />` 可试听原声和画面落点。总装交纯画面或由总装去除片段声轨，最终挂载主混音。原声和音效存成双声道，避免单声道在 Remotion 中衰减 3 dB。
- **音效的响度不在各处单独调大。** 统一由 `film.json` 的 `sfxVolume` 控制（默认让音效峰值比人声低 15 分贝）。新做的音效峰值归一到 1。
- **图片用 Remotion 的 `<Img>`，视频用 `<OffthreadVideo>`**，它们会等素材加载好再出这一帧；字体用 `delayRender` 挡到加载完（`core/Subtitles.tsx` 已经这样加载了字幕字体）。用系统里没有的字体时放进 `public/fonts/` 自己加载，不要指望渲染的机器装了它。
- **大面积的元素不要套 SVG 滤镜，也少用大面积的模糊。** 整块跑滤镜会把每一帧拖慢好几倍；只有外形不规则的小元素才用滤镜描边。
- **尺寸乘 `useU()`**，位置用画面宽高的比例，横竖屏和不同分辨率才不会错位。
- **工程路径不要太长。** Windows 上路径超过 260 个字符时渲染用的浏览器会启动失败（报找不到 `chrome-headless-shell.exe`）。
- **`Film.tsx` 末尾的 `logSpec(RUNS, 小窗参数)`（或用人物卡时的 `logCardSpec(POSES, KEYS, 时长)`）不要删**，质检脚本靠它知道人物每段在哪。
- **hook 一律写在组件最前面。** `useNow()`、`useVideoConfig()`、`useMemo()` 这类调用放在任何 `if (…) return null` 之前。写反了平时看不出来，渲到组件从"不画"变成"要画"的那一帧会报 React #310，整条渲染失败（实测两次）。`render.cmd` 渲染前会用 `tools/check-hooks.mjs` 查一遍。
- **后期特效包在 `<PostFX>` 里，背景着色器用不透明的 `<ShaderPlane>`。** 见第 2 节的表。

### 复刻 UI 清晰度

- 可读平面从入场、慢推到退场全程禁用 `rotateX`、`rotateY` 和 `transform-style: preserve-3d`。窗口自身和外层取景都用平面姿态，避免 DOM 先按 `scale=1` 光栅化、再放大时文字发虚。
- 清晰 UI 文字下方不常驻 `<canvas>`。画布特效用于进出场时，进入阅读窗就撤掉，避免合成层缩放造成失真。
- 列表和代码滚动按整行或整设备像素步进，禁止每帧不足 1 px 的亚像素慢爬。

进入阅读窗时，把相机的最终位置量化到最近的 1/16 px。锁住此位置和缩放，去掉微漂移和弹簧尾段，让界面用打字、高亮或滚动推进。落定后的帧用目标分辨率导出检查。

## 5. 渲染

先出静帧看版式，再渲一小段看动效和速度，最后渲全片：

```bash
npx remotion still src/index.ts Main out/still.png --frame=480
npx remotion render src/index.ts Main out/sample.mp4 --frames=276-395 --concurrency=12
render.cmd
```

- 写完先跑一遍 `npx tsc --noEmit -p .`，类型错误比渲染报错好找。
- `render.cmd` 要在 Windows 的命令行里跑（PowerShell 里用 `cmd /c ".\render.cmd"`）。它用的是验证过的一组参数：浏览器用显卡渲染，多个页面同时渲（逻辑核心数的一半，最多 16），中间帧用 JPEG 95，有英伟达显卡时用显卡编码，失败自动退回处理器编码；渲完清掉成片文件里的元数据。参考速度：1376×768、24 帧、4 分半的片子，全片约 2 分钟。
- **慢在哪：** 每一帧是无头浏览器里一次排版加截图，再加上人物视频、录屏逐帧解码，主要吃 CPU；显卡只负责浏览器绘制（ANGLE）和最后的编码（NVENC），渲染时显卡占用 10% 左右是正常的，换更好的显卡不会明显变快。60 帧比 30 帧多一倍时间（实测 1080p60、5 分钟约 20 分钟）。改版阶段出样段用 30 帧，定稿再渲 60 帧。
- 一次要出几十张检查静帧时，写个脚本只打包一次、循环 `renderStill`（比每张跑一次 `npx remotion still` 快得多），再拼成联系表看。
- 改了一处不用重渲全片来确认，出那几帧的静帧看；一次要看很多个时间点时，写个小脚本循环出静帧，再拼成一张图看。
- 渲完用 `stillness_check.mjs` 查片段；宣传片按[专项质检](production-and-qc.md)运行 `qc_scan.py --promo-qa --stillness`，长片和人物成片运行 `qc_scan.py --stillness`。人物成片加跑 `av_check.py`，它的 spec 由 `remotion_spec.py <工程目录>` 写到 `<工程目录>/spec.json`。混音后原声比对需结合相关系数和偏移判断。

## 6. Node.js 装不上时的备用做法

仅人物口播基础包装可用 `pip_render.py` 合成人物和小窗，`overlay_kit.py` 叠文字卡、框选、图片，`subs_from_words.py` 出字幕。能做的只有这些基本件，做不了成套的图形动画。Node.js 缺了会自动安装，只有装不上（比如这台机器不允许安装软件）时才走这条路，并告诉用户效果会简单很多、原因是什么。
