# kimi-tool-output-trimmer

**中文名称：Kimi 工具结果裁剪工具**

一个用于 Kimi Code 的本地插件。它通过 `PostToolUse` Hook 裁剪超长工具结果，减少上下文占用，同时将完整原文保存到本地，便于后续检索和恢复。

## 功能

- 短结果原样放行，仅处理超过阈值的结果。
- 保留输出开头和结尾，提取中间的错误、异常及失败行。
- 完整原文落盘，裁剪结果提供 `full_output` 路径。
- 支持字符串、结构化数据及 MCP 内容块，保留非文本附件。
- 纯 Python 标准库实现，不调用模型，不产生额外模型请求。
- 配置或执行异常时保留原结果。
- 支持用户级配置覆盖，无需修改插件源码。

## 环境要求

- 支持 `PostToolUse` 和 `updatedToolOutput` 的 Kimi Code 版本。
- Python 3.9 或更高版本。

## 安装

直接从 GitHub 安装：

```text
/plugins install https://github.com/Afzuik/kimi-tool-output-trimmer
```

也可以安装本地目录：

```text
/plugins install /绝对路径/kimi-tool-output-trimmer
```

然后执行 `/reload`，或使用 `/new` 创建新会话。

## 默认配置

```json
{
  "enabled": true,
  "threshold_chars": 24000,
  "max_output_chars": 12000,
  "head_ratio": 0.3,
  "tail_ratio": 0.55,
  "preserve_signal_lines": true,
  "signal_max_lines": 20,
  "signal_line_chars": 300,
  "session_output_fallback": true
}
```

默认排除 `ReadMediaFile`、`Skill`、`AskUserQuestion` 和 `ExitPlanMode`。

Kimi Code 的 `PostToolUse` 输入可能只包含 `tool_output` 预览。启用 `session_output_fallback` 时，插件会在当前会话的任务输出日志中匹配该预览并读取完整结果；无法确认完整内容时保持原结果。也可通过 `tool_response` 直接接收其他 Harness 提供的完整结果。

## 自定义配置

创建 `~/.kimi-code/tool-output-trimmer.json`，只需填写需要覆盖的字段：

```json
{
  "threshold_chars": 20000,
  "max_output_chars": 8000,
  "signal_max_lines": 30
}
```

也可以通过 `KIMI_TOOL_OUTPUT_TRIMMER_CONFIG` 环境变量指定其他配置文件。

## 原文位置

默认保存到：

```text
~/.kimi-code/tool-output-trimmer/results/<session-id>/
```

原文文件权限为 `0600`。可以通过 `spill_directory` 修改保存目录。插件不会自动清理这些文件。

## 裁剪结果示例

```text
[tool-output-trimmer] tool=Bash original_chars=465024 original_lines=25002
PARTIAL result. full_output=/path/to/original.txt
Use Read or Grep on full_output to inspect omitted content.
--- HEAD ---
...
--- OMITTED 450000 CHARS FROM MIDDLE ---
--- SIGNAL LINES FROM OMITTED MIDDLE ---
line 12000: ERROR: example failure
--- TAIL ---
...
```

看到 `PARTIAL result` 时，可使用 `Read` 或 `Grep` 检查 `full_output` 指向的完整内容。

## 有无插件对比测试

仓库包含 13 个可重复运行的工具结果场景。使用默认配置时，总字符数从 3,687,008 降至 140,288，减少 96.20%；所有裁剪原文均可完整恢复，关键错误信号和 MCP 图片附件均保留。

详细数据、每个场景的目的和构造方法见 [对比测试报告](benchmarks/results.md)，原始指标及说明字段见 [机器可读结果](benchmarks/results.json)。

## 真实模型 A/B 测试

`evaluation/` 包含 8 个真实模型任务，分别覆盖开头、结尾、普通中段事实、中段错误、多事实、JSONL、中文及干扰答案。每组使用独立会话运行，并记录通过率、端到端耗时、工具调用数和完整原文检索行为。

- [测试报告](evaluation/model-ab-report.md)
- [机器可读汇总](evaluation/model-ab-results.json)
- [测试运行器](evaluation/run_model_ab.py)

本机使用 `kimi-code/k3` 完成 32 次真实运行后，两组严格通过率均为 87.50%，答案准确率均为 100%；有插件组包含原文检索在内的工具结果文本量减少 70.91%，平均端到端耗时增加 18.52%。详细场景、单次结果和样本限制见报告。

## 测试

```bash
python3 -m unittest discover -s tests -v
python3 benchmarks/run_benchmarks.py
```

测试覆盖短结果放行、头尾裁剪、错误行提取、原文完整性、MCP 内容块、结构化数据、工具排除、禁用配置及异常回退。

## 文件结构

```text
kimi-tool-output-trimmer/
├── kimi.plugin.json
├── config.json
├── SYSTEM.md
├── hooks/
│   └── trim_tool_output.py
├── benchmarks/
│   ├── run_benchmarks.py
│   ├── results.json
│   └── results.md
├── evaluation/
│   ├── run_model_ab.py
│   ├── summarize_model_ab.py
│   ├── model-ab-report.md
│   └── model-ab-results.json
└── tests/
    └── test_trim_tool_output.py
```
