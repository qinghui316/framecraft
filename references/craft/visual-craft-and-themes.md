# 视觉工艺与工作室主题

产品已有官方视觉系统时，优先承接原生界面、配色与光影，必要时用 `om theme from-shot` 从实机提色。无既定品牌或需要独立视觉时，再把真实界面、品牌图、实拍或授权图像与[主题总览](../../assets/craft-gallery/themes-sheet.png)或 [Craft Kit 主题包](../../assets/craft-kit/README.md)（`cinema-porcelain` 暖瓷朱橙 / `editorial` 暖纸墨绿 / `neutral` 亮灰白瓷 / `dark` 深炭灰，按产品、课程或栏目气质选色，不默认落入暗黑网页或通用蓝）并排看，定一套 Look 和一族材质，从首帧沿用到落版。主题切换本身就是产品演示时，在分镜中写明切换的原因和接力物。单控件英雄镜头可试 60–75% 留白和单强调色。暗色 IDE、多变量图表与课程推导保留原生语义色和信息密度。跨题材检查主体是否可辨、证据是否读清，以及是否遮挡已启用的字幕或章节区。

只在产品或机制本身由粒子构成时表现其运动。删掉装饰性粒子、彩纸、占位齿轮、灯泡和火箭等传统 MG 图标。让真实选框承担选取、让本片纸页的折痕传递压力、让实物接口完成交接；检查去掉标签后是否仍看得出作用。

## 五种材质族

| 材质 | 光源和底色 | 投影、高光和边缘 |
| --- | --- | --- |
| `studio-light` | 顶部柔光箱，瓷白底中心或上部提亮约 3–5% | 多层冷色接触影和柔投影，1 px 细边与顶部 1 px 镜面高光，约 1.4% 静噪点 |
| `studio-dark` | 深色无缝棚，顶部微冷光或同色轮廓光 | 深接触影、弱发光 1 px 边、约 10% 白色顶反光。亮色光晕只给操作焦点，静噪点约 1.4% |
| `editorial-matte` | 暖顶光衰减，未涂布纸、石材或木桌面 | 轻暖软影、1 px 墨线，哑光表面无塑料高光，纸纹可到 2.2% |
| `graphic-flat` | 清晰纯色色块，以轮廓、明度和尺度区分图底 | 1–2 px 几何线，关闭模糊投影与镜面高光。矢量底可无噪点，有印刷质感时约 2.0% |
| `3d-pbr` | HDRI 或三点柔光，无缝棚渐变，主辅光照落实到真实几何 | 接触影落地，粗糙度约 0.12–0.85，用金属、玻璃和哑光的真实镜面差异，ACES Filmic 色调映射 |

Remotion 用 `MATERIAL_FAMILIES` 的光源、边线、阴影和噪点参数。OneCut 的对应变量是 `--stage-light`、`--surface-elevation`、`--surface-edge`、`--surface-sheen` 与 `--stage-grain`。Three.js／Blender 把它们落实为灯位、接触阴影和材质粗糙度。生图与图生视频先用静帧锁住色板、光源方向、反射和边缘，再用参考帧传给后续镜头。录屏保留产品原有界面，包装底、外框和标注沿用选定的材质。

## 11 套 Studio Looks

以下名称、材质、颜色与字体来自 OneCut 主题库。表内为底色／主墨色／主强调色与展示字体，完整八色与三类字样以 [`STUDIO_LOOKS`](../../assets/remotion-template/src/lib/craft.ts) 和 `om theme list` 为准。

| Look | 材质族 | 底色／主墨色／强调 | 展示字体 | 适用题材 |
| --- | --- | --- | --- | --- |
| `paper` | `editorial-matte` | `#f8f7f2 / #1b1a17 / #11764c` | Playfair Display 700 | 沉静的产品导语、纸页和对比 |
| `dusk` | `studio-dark` | `#171521 / #f1ebdf / #a491ff` | Poppins 700 | 暗场揭示、光成为叙事动作 |
| `tabletop` | `editorial-matte` | `#f0eae0 / #231d18 / #bc422b` | Inter 750 | 桌面实验、器材、暖色实拍 |
| `ultramarine` | `graphic-flat` | `#293cce / #ffffff / #ffdc57` | Archivo Black 400 | 高对比海报、尺度跳变 |
| `riso` | `graphic-flat` | `#f3ebd9 / #2c2530 / #bb2377` | Roboto Condensed 850 | 套色印刷、独立出版和插画 |
| `ember` | `editorial-matte` | `#fcf6ee / #312219 / #b84323` | Cormorant Garamond 700 | 暖纸叙事、缓慢的材质揭示 |
| `thermal` | `graphic-flat` | `#ebe9e6 / #221e24 / #ac303d` | Anton 400 | 机制、热图和参数比较 |
| `porcelain` | `studio-light` | `#f8f9fa / #111318 / #15803d` | Inter 700 | 干净的软件操作、浅色工作台 |
| `obsidian` | `studio-dark` | `#0b0c10 / #f3f4f6 / #34d399` | Inter 700 | 硬件轮廓、暗色控制台 |
| `studio-glass` | `studio-light` | `#fafafa / #14171f / #2563eb` | Poppins 700 | 磨砂浅色 UI、冷光科技产品 |
| `editorial-cn` | `editorial-matte` | `#faf8f5 / #1a1816 / #15803d` | Playfair Display 700 | 中文标题、专题导语与暖纸质感 |

- **Remotion** 从 `STUDIO_LOOKS['editorial-cn']` 取八个颜色与 `materialFamily`。三个字体角色的 `face`、`weight`、`tracking` 分别映射到本地字体族、字重、em 字距。预载所需字重并按下一节配置中文字体。
- **OneCut** 用 `om theme list` 选主题，`om theme check editorial-cn` 核对本地字体与 `ink/ground ≥ 4.5:1`、`mute/ground ≥ 3:1`，再用 `om theme apply editorial-cn <镜头目录> --cjk noto` 装入字体与 `vendor/theme.js`。画面绑定 `--ground`、`--deep`、`--card`、`--line`、`--mute`、`--ink`、`--accent`、`--accent2` 与 `--display`、`--text`、`--mono`，等 `OM_THEME.ready` 后测字。
- **自定义品牌色** 用 `om theme from-shot <截图> --mode clean --faces porcelain --out theme.json` 从实机提色，检验后再应用。需要保留原始色相时可用 `--mode raw`。样帧检验实际叠色后的前景和背景，包括浅层光晕、雾面和压缩后的弱字。

## 圆角、文字和编码

- 嵌套轮廓用 `R_outer = R_inner + padding`。内圆角 12 px、等距内边距 10 px，外圆角就是 22 px。Remotion 用 `concentricRadius(12, 10)`，同一个值交给 UI、矢量遮罩与立体倒角参考。
- 1080p 大标题通常 64–120 px，行距 `0.95–1.08`，拉丁展示字距 `-0.025em..-0.04em`，中文约 `-0.01em..0`。衬线标题配 Noto Sans SC 500 或 LXGW WenKai 500，粗无衬线配 Noto Sans SC 700。打包实际字重，检查缺字、回退、断句和孤字。用 `opticalTypography` 取基础参数，英雄字和辅助正文至少有 `2.2×` 字阶差，用 `checkScaleHierarchy` 核对。
- 滚动计数、表格和计时器使用 `tabular-nums`，仪表进度和数字用同一时钟。渐变在编码后出现色带时，可试约 1.4–2.2% 的静态抗色带噪点，固定种子生成一次。Remotion 可用 `antiBandingGrainSvg`，其他工具可铺固定 PNG。核对 H.264 编码后的静帧、1080p 原尺寸和约 480 px 信息流尺寸。
- 首帧、主要接点、最密的读字窗口和片尾都导出静帧。用局部对比和弱轮廓分离景深，光晕留在字后。高速失焦在落定时回到 0 px。操作词和数据使用真实来源，画面应让观众辨认同一个产品和操作结果。

## 棚拍空气感与落版选择

棚拍可用柔光或暗角分开主体与底色，纸面可保留纹理，`graphic-flat` 的纯色矢量通常保持无噪点。动颗粒原语 `grain-overlay` 的 0.15 透明度是风格效果；渐变抗色带用固定噪点，只在编码对照确实改善时保留。

品牌发布可用定稿标志或纯字标收束，机制科普与课程可停在可读的实测结果、推导或最后一步操作上。
