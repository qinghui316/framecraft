# FrameCraft Craft Kit

精选自开源项目 [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes)（Apache-2.0 许可）的高克制 HTML/GSAP 动效原语、18-Token 主题底盘与干净拟音包。原语、主题和运行时随包提供。另附一条有录音来源的响指，供实录混音使用。

---

## 快速接入 OneCut

1. **按片子气质选主题**（4 套 18-Token 主题均按 `themes/CONTRACT.md` 编写，按题材挑选，不绑死单一配色）：
   - `themes/cinema-porcelain.css`：暖瓷白 + 碳墨黑 + 电影朱橙（适合精密工具、硬件、极简发布片）
   - `themes/editorial.css`：暖白米纸 + 衬线字 + 复古墨绿（适合深度科普、课程讲解、长文叙事）
   - `themes/neutral.css`：亮灰白瓷 + 经典蓝（适合冷静软件工作台、SaaS 界面演示）
   - `themes/dark.css`：克制深炭灰 + 柔蓝（适合代码演示、暗场硬件与开发者工具）
   - 完整 18 变量契约见 [themes/CONTRACT.md](themes/CONTRACT.md)。
2. **复制镜头壳**。把 [starter/index.html](starter/index.html) 复制为镜头根目录的 `index.html`，把 `runtime/`、`themes/`、所用的 `primitives/` 一并复制到同级，确保输入指纹覆盖全部依赖。样例用两组不同的字与字号演示错时入场。改根元素的 `data-width`、`data-height` 可切到 1080×1920，并按画幅重排容器。用 OneCut CLI 预检与出帧；浏览器预览用本地 HTTP 服务。
   - `CraftKit.mount(container, htmlText, {variables, slots, startOffset, duration, themeCss})` 返回实例。容器给出明确尺寸，每个实例有独立文档、时间轴和样式。页面只挂载可信的本地 HTML。等待各实例的 `ready` 后再取帧；`duration` 供读取时长的原语使用。需要更换挂载时可调用 `dispose()`。
   - 父工程把自己的暂停时间轴注册到 `window.__timelines`，求值时调用 `CraftKit.seek(t)`，示例同时提供 `window.__seek` 和 `window.__legible`。后者汇总可见 DOM 文字的投影位置、字号和画内状态。这个适配面向平移、轴向缩放的 DOM 文本，复杂遮罩、3D 投影、Canvas 或视频文字需自行提供测量并看编码帧。父层媒体按 OneCut 时钟登记。
   - **搭配摄影机运镜**：`starter/index.html` 只提供最简时间轴壳；镜头需要追字、跟拍、尺度拉推或横摇时，优先以 `om new` 脚手架生成或随镜头一并引入 `om-motion.js`（`OM.camera`／`OM.operator`）包装舞台层，让摄影机真正做景别与跟拍变化，而非固定 1× 整屏横划轮播。
3. **可视化总览**：见 [craft-kit-sheet.png](craft-kit-sheet.png)。

---

## 24 个内置原语清单

| 类别 | 文件 | 用途 | 适用路线 |
| --- | --- | --- | --- |
| 画布与光影 | `primitives/grain-overlay.html` | 极轻电影颗粒叠层（纯 CSS） | `promo` / `longform` |
| 画布与光影 | `primitives/light-sweep-pass.html` | 单道斜向主光柔扫与高光联动（支持 `scene` 插槽） | `promo` / `longform` |
| 产品与 UI | `primitives/typed-prompt.html` | 确定性拟人打字提示词（支持误输入退格重打） | `promo` |
| 产品与 UI | `primitives/browser-device-stage.html` | 零红绿灯发丝边框浏览器/窗口/手机舞台（支持双屏插槽切换） | `promo` / `longform` |
| 产品与 UI | `primitives/streaming-text.html` | 大模型不均匀 Token 节奏流式吐字片段 | `promo` / `longform` |
| 产品与 UI | `primitives/state-chip-rail.html` | 阶段胶囊进度轨（Plan → Build → Verify） | `promo` / `longform` |
| 产品与 UI | `primitives/modal-morph.html` | 共享元素式卡片展开面板 | `promo` |
| 产品与 UI | `primitives/native-notification-pop.html` | 物理弹簧原生通知横幅落入 | `promo` |
| 光标与实操 | `primitives/agent-cursor.html` | Agent 姓名标签光标、步骤输入与点击打勾 | `promo` / `longform` |
| 光标与实操 | `primitives/magnetic-cursor.html` | 工具栏磁吸变形指针 | `promo` / `longform` |
| 光标与实操 | `primitives/cursor-zoom-follow.html` | Screen Studio 式点击自动推镜与弹簧跟随 | `promo` / `longform` |
| 镜头与景深 | `primitives/ui-focus-zoom.html` | 整屏稳定后推镜锚定 UI 局部特写 | `promo` / `longform` |
| 镜头与景深 | `primitives/focus-rack.html` | 前后景深卡片单次清晰跟焦切换 | `promo` / `longform` |
| 排版与品牌 | `primitives/titlecard-calm.html` | 等宽眉标 + 克制无衬线标题卡 | 全部 |
| 排版与品牌 | `primitives/logo-brand-close.html` | 词标逐字落位与尾版品牌收束 | 全部 |
| 排版与品牌 | `primitives/per-word-rise.html` | 词级从微虚到清晰逐词升起 | `promo` |
| 排版与品牌 | `primitives/kinetic-type-swap.html` | 固定句锚点内单一关键词平滑滚换 | `promo` |
| 科普与数据 | `primitives/vox-annotate.html` | Vox 风格手绘标记与细引线批注 | `longform` / `avatar` |
| 科普与数据 | `primitives/before-after-wipe.html` | 双插槽 Before / After 分割线对比擦除 | `promo` / `longform` |
| 科普与数据 | `primitives/chart-story.html` | NYT 风格柱状/折线数据依次生长 | `promo` / `longform` |
| 代码演示 | `primitives/code-morph.html` | 两段代码之间的 Token 变形过渡 | `promo` / `longform` |
| 代码演示 | `primitives/code-diff.html` | 删红增绿折叠 Diff 演示 | `promo` / `longform` |
| 人物口播 | `primitives/lt-clean-bar.html` | 极简亮色白卡人名条 | `longform` / `avatar` |
| 人物口播 | `primitives/lt-side-rule.html` | 无底竖线叠加人名条 | `longform` / `avatar` |

---

## 10 个音效与 1 条实录（`sfx/`）

详情与时长索引见 [sfx/manifest.json](sfx/manifest.json)：

- 交互点按：`click-soft.mp3`、`click.mp3`、`key-press.mp3`、`typing.mp3`
- 反馈提示：`chime.mp3`、`pop.mp3`、`ping.mp3`、`notification.mp3`
- 转场落地：`whoosh-short.mp3`、`impact-bass-1.mp3`

---

- 实录响指为 `finger-snap.wav`。从清单取 `mapping` 对象直接赋给音频计划的 `foley.mapping`，计划的 `sfxDir` 指向复制后的音效目录。事件用同名键，例如 `{"timeSec":1.2,"kind":"finger-snap"}`。`requireRecorded: true` 可用这条有录音来源的映射。原有十个音效按上游素材库登记为 `library`，上游清单未说明录制方式。

## 许可与署名

- 原语、主题契约与原有十个 MP3 来自 `heygen-com/hyperframes`，遵循 [LICENSE-APACHE-2.0.txt](LICENSE-APACHE-2.0.txt)。
- `finger-snap.wav` 来自 Karoryfer Samples 的 body percussion（CC0-1.0），清单保留固定版本的源文件地址。
- `runtime/gsap.min.js` 为 GSAP 3.14.2，遵循 Webflow Standard No-Charge GSAP License；对外归集署名见上层 [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)。
