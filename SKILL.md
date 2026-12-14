---
name: framecraft
description: 视频制作总控。制作产品宣传片、UI 动效、品牌预告、深度科普和教程长片、数字人及真人口播包装。支持独立配音、数字人生成、分段制作、混音、总装与质检。
---

# FrameCraft 视频制作

| 路线 | 从这里开始 | 时间基准 |
| --- | --- | --- |
| `promo` 产品宣传、UI 短片、品牌动效 | [宣传片导演流程](references/packaging/promo.md) | 获准曲目、动作声音与片长。可选短口播。 |
| `longform` 原理科普、教程长片 | [配音与对齐](references/voice/guide.md) → [包装与分段总装](references/packaging/guide.md) | 锁定原声与逐词时间，较长作品按大段交接。 |
| `avatar` 数字人、真人口播 | [配音](references/voice/guide.md) → [人物生成](references/avatar/guide.md) → [包装](references/packaging/guide.md) | 已有人物视频时，从与它匹配的原声和逐词数据进入包装。 |

按用户要的交付阶段开工。纯写口播稿用 `workfisher-scriptwriter`，独立封面用 `baoyu-cover-image`。脚本路径相对本技能目录。已有状态的包装项目续做先读 `state_ctl.py status`。声音、人物的目录与续做见[项目交接](references/pipeline.md)，环境准备、命令和退出码见[工具表](references/tools.md)。

## 用户确认与授权

- 宣传片默认停两次：先确认逐拍表，再确认关键帧，之后直接做目标规格成片。用户说直接做时跳过；用户指定其他停点时照做。付费、外部上传和发布前确认授权范围。
- 长片与人物包装沿用[包装流程](references/packaging/guide.md)的选案与带声样片确认。用户明确授权直通时按授权范围执行。
- **高积分视频模型强授权红线**。Seedance 2.5 和 HappyWan 单次消耗积分高，默认不自动调用。拟生成前先用 [`scripts/packaging/rh_video.py`](scripts/packaging/rh_video.py) `--check` 报告当前积分余额，逐镜列明模型、镜头用途、时长与分辨率，取得用户对积分计费的明确同意。即使获准“直通”也必须单独确认付费，除非用户原话已明确授权具体镜头使用视频模型并同意积分计费。默认离线预览，仅在授权范围内加 `--yes` 上传并提交，`--dry-run` 始终只预览。
- 人物配音、超过一分钟的长片配音默认交试听。人物提交前报告段数、费用及所用实例，取得费用授权，按[人物生成](references/avatar/guide.md)将真实试听确认或免试听原话交给代码锁。配音改变后重新确认。豆包正式合成及变更槽位按[槽位计费](references/voice/doubao.md)单独确认。
- 密钥只通过当前阶段的设置工具检查或保存，禁止回显、翻查聊天或日志。付费、向外部服务上传及发布按获准范围执行。依赖按阶段安装。
- 保留定稿、原声、证据素材与付费片段。交付实际导出及已完成的测量和审片结论，标明仍待观看或听辨的项目。
