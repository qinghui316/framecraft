# 动效原语与图鉴

[动效图鉴](../../assets/craft-gallery/)收录 OneCut 以 60 fps 渲染的 32 张参考图。每张有六帧和速度曲线，读 `px/frame @ 60 fps` 及 `t80`。许可见 [OneCut MIT 声明](../../assets/craft-gallery/LICENSE-MIT.txt)。把图鉴作为运动参考即可在不同工具间复现时间点、方向、形变与速度，AI 视频按关键姿态做首尾帧并从成片测量。

| 分类 | 参考图 | 用法 |
| --- | --- | --- |
| 入场与逐字 | [popIn](../../assets/craft-gallery/popIn.png)、[liftOut](../../assets/craft-gallery/liftOut.png)、[flyThrough](../../assets/craft-gallery/flyThrough.png)、[tick](../../assets/craft-gallery/tick.png)、[wordRise](../../assets/craft-gallery/wordRise.png)、[maskRise](../../assets/craft-gallery/maskRise.png)、[letterDrop](../../assets/craft-gallery/letterDrop.png)、[typeOn](../../assets/craft-gallery/typeOn.png)、[heatType](../../assets/craft-gallery/heatType.png) | 文字先出动作，接触后再落定。选逐词、逐字或整体位移，落定保清晰。 |
| 接力与转场 | [morphRect](../../assets/craft-gallery/morphRect.png)、[zoomThrough](../../assets/craft-gallery/zoomThrough.png)、[iris](../../assets/craft-gallery/iris.png)、[hop](../../assets/craft-gallery/hop.png)、[gather](../../assets/craft-gallery/gather.png)、[ribbon](../../assets/craft-gallery/ribbon.png)、[seal](../../assets/craft-gallery/seal.png)、[impactSplit](../../assets/craft-gallery/impactSplit.png) | 从同一个部件移交位置、轮廓或速度。收尾回到可读构图。 |
| 取景与相机 | [operator](../../assets/craft-gallery/operator.png)、[opCamera](../../assets/craft-gallery/opCamera.png)、[whip](../../assets/craft-gallery/whip.png)、[drift](../../assets/craft-gallery/drift.png)、[shake](../../assets/craft-gallery/shake.png)、[cornerChase](../../assets/craft-gallery/cornerChase.png) | 在焦点路径上量速度。读窗前停浮动和抖动。 |
| 触碰、文字变体与模拟 | [press](../../assets/craft-gallery/press.png)、[glowPress](../../assets/craft-gallery/glowPress.png)、[squash](../../assets/craft-gallery/squash.png)、[titleFlip](../../assets/craft-gallery/titleFlip.png)、[staccato](../../assets/craft-gallery/staccato.png)、[bracketSwap](../../assets/craft-gallery/bracketSwap.png)、[ripple](../../assets/craft-gallery/ripple.png)、[lightField](../../assets/craft-gallery/lightField.png)、[sims](../../assets/craft-gallery/sims.png) | 只给真实接触或状态变化。模拟基准图包含四类可按时求值的物理样例。 |

`t80` 是最长位移达到行程 80% 时占总动作时间的比例。`<= 0.30` 适合接触后的爆发和快速入场。精细操作或解释运动允许更平顺的曲线，重点是入点、接触、结果分明。 `expoOut` 适合先发力再落定，`expoInOut` 适合两端停稳的穿越，`circOut` 会迅速带出前段位移，`backOut` 适合可见小过冲的素材变换。对 30 fps 和 60 fps 分别检查高速单帧位移。需要刷图可用 `om gallery --only morphRect,operator --fps 60 --out <本期参考目录>`。

| 接点 | 动作与参考 `t80` |
| --- | --- |
| 胶囊或按钮打开成大窗口 | `morphRect`，约 0.25–0.35 |
| 标记跳到下一个控件 | `hop` 加 `impact`，约 0.35–0.45 |
| 从小窗贴近到全屏 | `zoomThrough` 或 `OM.operator`，约 0.28–0.40 |
| 点击扩开一整层 | `iris` 或 `ripple`，约 0.30–0.45 |
| 散落部件汇聚成落版 | `gather` 接 `seal`，可在 0.30 内建立主要位移 |

这些比例是选型起点。以图鉴的 1920×1080 参数为例，`whip`、`iris`、`morphRect`、`zoomThrough` 在 60 fps 的峰值约为 290、134、97、80 px/帧，30 fps 粗估分别为 580、268、194、160 px/帧。实际镜头按画幅归一并实测。超过 80 px/帧再查快门多采样，30 fps 的阅读文字避免开大快门叠加相机震动。

首版能从头播到尾就选一处关键动作跑最短闭环：选原语 → 用 `om probe` 查轨迹、t80 与峰值 → 用 `--blur` 核对实际快门子采样和跨切点编码帧。主体丢出画或接点裸露先修路径；所有动作套同一条手写 `smoothstep` 会抹平发力和收势的差异。

## Remotion 与 OneCut 签名对照

时间为绝对秒。坐标和位移为画面像素。Remotion 从 [motion-kit.ts](../../assets/remotion-template/src/lib/motion-kit.ts) 导入。OneCut 依次加载 `vendor/om.js`、`vendor/om-motion.js`，下表的 `M` 代表 `OM.motion`。同名动作在两边按各自签名调用。

| 动作 | Remotion | OneCut 与字段映射 |
| --- | --- | --- |
| 曲线 | `ease.expoOut/expoInOut/circOut/backOut(p)` | `M.ease` 同名。Remotion 几何原语将曲线进度限在 `[0,1]`，可在自行驱动的 transform 中选用过冲 |
| 变框 | `morphRect(t,t0,t1,from,to,easing?) → {x,y,w,h,r,cx,cy,k}` | `M.morphRect(t,t0,t1,from,to,{curve,spring}?)` 可选弹簧；Remotion 的宽高非负、圆角不超过半短边 |
| 光圈 | `iris(t,t0,t1,cx,cy,maxR,easing?) → {r,covered,k}` | `M.iris(t,t0,t1,cx,cy,{W,H,curve,r0}?)` 用视口算到最远角并额外加 2 px；Remotion 由调用方给最终半径 |
| 穿越 | `zoomThrough(t,t0,t1,box,{w,h},easing?) → {scale,tx,ty,matrix,k}` | `M.zoomThrough(t,t0,t1,box,{W,H,curve,fit}?)` 返回 `s` 对应 `scale`。Remotion 按 cover 计算最终倍率，退化盒返回恒等矩阵 |
| 跳跃 | `hop(t,t0,t1,from,to,height,easing?) → {k,x,y}` | `M.hop(t,t0,t1,from,to,{height,curve}?)` 默认走正弦拱线，落点就是 `to` |
| 词上浮 | `wordRise(t,t0,{zeta,omega,dist,s0,ds,fade,settle}?) → {op,y,scale}` | `M.wordRise(t,t0,{zeta,omega,dist,s0,ds,fade}?) → {k,y,op,s}`，其中 `s` 对应 `scale`。Remotion 在 `settle` 秒时锁定到终态 |
| 热字符 | `heatType(t,t0,text,{cps,cool}?) → {visibleCount,text,coolText,hotText,done}` | `M.heatType(t,t0,text,{cps,cool,floor,rise,zeta,omega}?) → {n,glyphs,done}`，可按字读取热度、墨色和位移。Remotion 按字素取已冷却前缀与高亮后缀 |
| 撞击分裂 | `impactSplit(t,tHit,x,cx,opts?) → {dx,dy,rot}` | `M.impactSplit` 同签名。配置 `width/spread/bounce/rot/falloff/open/close/decay/omega/curve`；角度用弧度 |
| 运镜 | `operatorCamera(t,beats,opts?) → {x,y,scale,matrix,isReading}` | `OM.operator(beats,opts).at(t)`（也可经 `M.operator`），`zoom` 对应 `scale`，`reading` 对应 `isReading`。另有 `op.view`、`op.readWindows`、`op.bind(root)` 供 OneCut 景深、读窗与快门 |

OneCut 的 `M.spring`、`M.ring` 和 `M.spline` 可组装弹簧与路径。用 `M.cursor(t,knots,clicks,opts)` 共享光标路径，`M.squash(vx,vy,opts)` 根据速度方向给形变。 `M.sim.magnet/follow/jelly/verlet` 用固定种子和固定步长预计算（OneCut 默认 240 Hz），靠 `.at(t)` 取样。用 `M.swiftSpring` 模拟原生控件的落定，`M.lightField`、`M.ripple`、`M.silk` 给光、液体或渐变转场，需要平滑减速的循环用 `M.carouselLoop`。Remotion 已有 `cameraTiming`、`dampedStep`、`press`、`shake`、`drop`、`actionEnvelope`、`respond` 和 `chain` 可用于镜头与从动部件。

### Remotion 运镜约定

每拍设置 `t` 和可选 `dur`，指定 `box: {x,y,w,h}`、纯函数 `box(t)` 或显式 `x/y/scale`。取景 `margin`、`viewport: {w,h}` 和 `zoomBounds: [min,max]` 控制包围盒尺寸。CSS 使用 `transform-origin: 0 0` 和 `matrix(a,b,c,d,tx,ty)`，同一数组可给 Canvas `setTransform`。`x/y` 是画面中央对应的世界坐标。缩放按对数插值。

- `chase` 沿目标推进，`read` 在相对起点的 `settle` 后固定同一目标时刻的姿态，`impact` 在 `hitAt` 后给短促回弹，`pullback` 沿轴从近处拉回。后三者的区别体现在落点与读窗，非读拍可用 `moveDur` 明确移动时长。
- 时码乱序会按起点排序，同起点按输入次序，后一拍取得控制。缺少 `dur` 用下一拍起点推断，末拍默认 1 秒。空时间轴回到视口中心、单位矩阵。零时长视作在拍点切到目标。时段用半开区间，读窗内任意两帧的矩阵必须完全相同。两拍之间冻结上一拍终态。
- 几何参数用有限像素和秒数。重合或颠倒的时间端点在 `t0` 切换。任意顺序 seek 比较同一时刻的输出，尤其检查慢推尾端、读窗和接棒两侧。用 `op.bind(root)` 或确定性投影位移为 OneCut 提供有限非负的 `__omMotion`，待字体和图像就绪再测。
