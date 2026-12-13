# 豆包配音

用户指定豆包时，使用豆包声音复刻 2.0 的专属音色。资源 ID `seed-icl-2.0`，标准版模型 `seed-tts-2.0-standard`。开启新版控制台同一项目下的复刻服务，使用该项目的豆包语音 API Key 和 Speaker ID。默认配音仍为百炼；字幕时间和漏读核对沿用百炼语音识别。

## 本机配置与核验

- 密钥存到工作区外的 `~/.doubao-voice/api_key`，或读已有的 `DOUBAO_VOICE_API_KEY`。不要把密钥放进命令参数、项目文件或日志。首次写文件后运行 `python scripts/voice/check_key.py --provider doubao --lock` 限制读取权限，再不带 `--lock` 检查来源。
- Speaker ID 用 `--speaker-id <ID>` 指定，或放在 `~/.doubao-voice/speaker_id`（也支持 `DOUBAO_VOICE_SPEAKER_ID`）。已有可用音色时，先运行 `python scripts/voice/doubao_voice.py status --speaker-id <ID> --json`。看到 `ready: true` 表示查到了 2.0 复刻音色，尚未验证正式合成。
- 后付费自定义音色，查询和训练时加 `--postpaid`。首次正式合成会固定音色并收取槽位费，确认训练试听后再调用。`status --demo-out <试听.wav>` 可以保存训练回执里的 2.0 试听，不发起正式合成。
- **计费与槽位安全护栏**：深度长视频默认优先使用百炼声音复刻（按字符计费，无额外槽位费风险）。涉及豆包后付费自定义音色时，只读核验一律使用 `status` 命令；**未经用户明确确认，禁止发起正式合成调用**（首次或新增后付费槽位合成会触发固定槽位费如 ¥138，且平台费用减免通常仅限一次）。切换预付费/后付费方案或新增音色前，必须先与用户核对控制台当前生效槽位与计费方式。

如果还没有训练音色，优先复用用户已有的清晰原始人声，建议 10–25 秒。下面的训练命令默认只检查本地样本，确认后加 `--yes` 才上传；用 `--demo-text` 可以指定试听文案，试听字符可能计费。不要覆盖已可用的音色来验证 Key。

```text
python scripts/voice/doubao_voice.py train --speaker-id <ID> --sample <录音文件>
```

## 合成与核对

先在现有项目预览。比较两家声音时，加 `--variant doubao`，整套配音、逐词时间和核对结果写入 `out_doubao/`。加 `--yes` 才调用服务。确认选用豆包后，用相同参数省略 `--variant`，写入后续数字人所读的 `out/`。同样的豆包请求会复用缓存。

```text
python scripts/pipeline.py voice --workdir <项目目录> --provider doubao --speaker-id <ID> --variant doubao
```

只需试听音频时，也可对已经拆段的项目用 `voice/synth.py` 加同样的选项，只合成。完整 `pipeline.py voice` 需要两个 Key，并保留合成 → 逐词对齐 → 核对的顺序。

豆包标准复刻版读原文，沿用语义分组、组间停顿和每组的语速、音调、音量设定（按豆包的范围转换，实际效果需试听）。百炼的情绪标签、自然语言指令和种子不传给豆包。旧项目或已有配音换服务时仍可复用文案目录，但要重新跑所选服务的预览，不能仅凭项目已有 `out/` 判定已经配过豆包版。

接口参考：[新版控制台和 API Key](https://docs.volcengine.com/docs/doubao-voice/console-guidance?lang=zh)、[声音复刻注册](https://docs.volcengine.com/docs/doubao-voice/tone-training-http?lang=zh)、[音色状态](https://docs.volcengine.com/docs/doubao-voice/tone-query-http?lang=zh)、[HTTP 单向流式合成](https://docs.volcengine.com/docs/doubao-voice/http-chunked-sse-unidirectional-streaming-v3?lang=zh)。
