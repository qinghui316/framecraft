# Third-Party Notices and Licenses

FrameCraft 使用了以下第三方组件、素材与工艺参考。分发时请保留本声明及对应许可文件。

1. **Table-VideoSOP（一只桌子，Copyright (c) 2026 一只桌子）**
   - 用途：`references/craft/camera-and-staging.md` 依据《Table-VideoSOP》（`镜头推进与转场.md`、`视觉叙事与连续MG.md`、`04_连续MG正反过程.md`）改编并重构了调度规则与病例说明。
   - 许可：正文与病例为 [CC BY 4.0](assets/exemplars/LICENSES/TABLE-VIDEOSOP-CC-BY-4.0.txt)，程序示例为 [MIT](assets/exemplars/LICENSES/TABLE-VIDEOSOP-MIT.txt)。

2. **OneCut（OneCut contributors）**
   - 内置 CLI 与运行时（`vendor/onecut/`）采用 [MIT 许可](vendor/onecut/LICENSE)。字体及子组件见 [OneCut 第三方声明](vendor/onecut/THIRD_PARTY.md)。
   - 60 fps 动效图鉴与主题参考（`assets/craft-gallery/`）采用 [MIT 许可](assets/craft-gallery/LICENSE-MIT.txt)。

3. **HyperFrames（`heygen-com/hyperframes`）**
   - 用途：`assets/craft-kit/` 收录了 24 个离线化动效原语（`primitives/`）、18-Token 亮色/暖纸/深色主题契约（`themes/`）与 10 个 UI/Foley 拟音文件（`sfx/`）。
   - 许可：遵循 [Apache License 2.0](assets/craft-kit/LICENSE-APACHE-2.0.txt)。

4. **GSAP 3.14.2（`assets/craft-kit/runtime/gsap.min.js`）**
   - 用途：为 `assets/craft-kit/` 提供确定性时间轴与 `window.__seek(t)` 离线驱动能力。
   - 许可：Webflow Standard No-Charge GSAP License（见文件头部版权与许可声明）。

5. **3D 工艺参考（`references/craft/3d-and-materials.md`）**
   - [EL4CTEO/blender-skills](https://github.com/EL4CTEO/blender-skills)（Copyright (c) 2026 EL4CTEO，[MIT](https://github.com/EL4CTEO/blender-skills/blob/main/LICENSE)）。参考 Blender 5.x 的布光、PBR 材质与资产质检做法。
   - [achimala/dream-loop](https://github.com/achimala/dream-loop)（Copyright (c) 2026 Anshu Chimala，[MIT](https://github.com/achimala/dream-loop/blob/main/LICENSE)）。参考以目标图对照测试渲染并迭代修正的流程。
