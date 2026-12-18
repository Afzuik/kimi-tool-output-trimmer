#!/usr/bin/env python3
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "hooks" / "trim_tool_output.py"


def visible_text(response):
    if isinstance(response, str):
        return response
    if isinstance(response, dict):
        pieces = []
        content = response.get("content")
        if isinstance(content, str):
            pieces.append(content)
        elif isinstance(content, list):
            pieces.extend(text_blocks(content))
        if response.get("type") == "text" and isinstance(response.get("text"), str):
            pieces.append(response["text"])
        if "structuredContent" in response:
            pieces.append(json.dumps({"structuredContent": response["structuredContent"]}, ensure_ascii=False, indent=2))
        if pieces:
            return "\n".join(pieces)
    if isinstance(response, list):
        pieces = text_blocks(response)
        if pieces:
            return "\n".join(pieces)
    return json.dumps(response, ensure_ascii=False, indent=2)


def text_blocks(blocks):
    return [
        block["text"]
        for block in blocks
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    ]


def non_text_blocks(response):
    if isinstance(response, list):
        blocks = response
    elif isinstance(response, dict) and isinstance(response.get("content"), list):
        blocks = response["content"]
    else:
        return []
    return [
        block
        for block in blocks
        if not (isinstance(block, dict) and block.get("type") == "text")
    ]


def estimate_tokens(text):
    return int(round(sum(1 if ord(char) > 127 else 0.25 for char in text)))


def make_cases():
    git_status = "On branch main\n" + "".join(
        "\t?? data/brand-{0:04d}/products/item-{1:05d}.json\n".format(i % 40, i)
        for i in range(4000)
    )

    build_lines = ["[build] compiling module {0} with optimization flags".format(i) for i in range(6000)]
    build_lines.insert(2800, "ERROR: linker failed while resolving symbol benchmark_target")
    build_lines.insert(4200, "WARNING: deprecated compiler option")
    build_lines.extend(["ld: symbol(s) not found for architecture arm64", "Build failed"])

    pytest_lines = ["tests/test_suite.py::test_case_{0} PASSED".format(i) for i in range(4500)]
    pytest_lines[2200:2200] = [
        "FAILED tests/test_suite.py::test_payment_timeout - TimeoutError",
        "Traceback (most recent call last):",
        "  assert response.elapsed < 2.0",
    ]
    pytest_lines.append("1 failed, 4499 passed in 83.21s")

    read_source = "".join(
        "{0:6d}\tdef generated_function_{1}():\n{2:6d}\t    return compute_item({1})\n".format(
            i * 2 + 1, i, i * 2 + 2
        )
        for i in range(3000)
    )

    grep_results = "".join(
        "src/module_{0}/handler_{1}.py:{2}: result = process_request(request, timeout=30)".format(
            i % 80, i, i % 500 + 1
        )
        + "\n"
        for i in range(3500)
    )

    article = "<html><body>\n" + "\n".join(
        "<article><h2>Section {0}</h2><p>第 {0} 节讨论工具结果上下文管理，"
        "保留关键信息并提供完整原文检索路径。Tool output context management section {0}.</p></article>".format(i)
        for i in range(2500)
    ) + "\n</body></html>"

    mcp_records = {
        "content": [{"type": "text", "text": "Product query completed successfully."}],
        "structuredContent": {
            "records": [
                {
                    "id": "product-{0}".format(i),
                    "name": "商品 {0} Running Shoes".format(i),
                    "price": i % 1000 + 199,
                    "keywords": ["shoes", "running", "brand-{0}".format(i % 30)],
                }
                for i in range(3500)
            ]
        },
    }

    image = {"type": "image", "source": {"url": "kimi-file://benchmark-image"}}
    mcp_image = [
        {"type": "text", "text": "MCP query started\n" + "retrieved record payload\n" * 8000 + "MCP query completed"},
        image,
    ]

    unicode_log = "".join(
        "2026-12-18 12:00:{0:02d} 信息 品牌任务 {1} 正在处理商品配色、图片下载与断点恢复，当前状态正常。\n".format(
            i % 60, i
        )
        for i in range(8000)
    )

    single_line_json = json.dumps(
        {"status": "success", "payload": "x" * 300000, "message": "request completed"},
        ensure_ascii=False,
    )

    web_search = "".join(
        "Title: Tool result research item {0}\nURL: https://example.com/research/{0}\n"
        "Snippet: This result discusses context windows, output truncation and retrieval strategies.\n\n".format(i)
        for i in range(1400)
    )

    task_output = "Task started\n" + "".join(
        "worker={0} processed batch={1} status=completed duration={2}ms\n".format(i % 12, i, i % 90)
        for i in range(4000)
    ) + "Task completed successfully\n"

    return [
        {"name": "短命令输出", "tool": "Bash", "response": "ok\n", "signals": []},
        {"name": "大量 Git 未跟踪文件", "tool": "Bash", "response": git_status, "signals": []},
        {"name": "构建日志与中段链接错误", "tool": "Bash", "response": "\n".join(build_lines), "signals": ["ERROR: linker failed", "Build failed"]},
        {"name": "测试失败与末尾摘要", "tool": "Bash", "response": "\n".join(pytest_lines), "signals": ["FAILED tests/test_suite.py::test_payment_timeout", "1 failed, 4499 passed"]},
        {"name": "带行号的大型源码读取", "tool": "Read", "response": read_source, "signals": []},
        {"name": "大量 Grep 匹配", "tool": "Grep", "response": grep_results, "signals": []},
        {"name": "长篇网页正文", "tool": "FetchURL", "response": article, "signals": []},
        {"name": "MCP 结构化商品记录", "tool": "mcp__shop__query", "response": mcp_records, "signals": []},
        {"name": "MCP 长文本与图片附件", "tool": "mcp__shop__query_with_image", "response": mcp_image, "signals": ["MCP query completed"], "attachments": [image]},
        {"name": "中文运行日志", "tool": "Bash", "response": unicode_log, "signals": []},
        {"name": "单行超大 JSON", "tool": "Bash", "response": single_line_json, "signals": ["request completed"]},
        {"name": "网页搜索批量结果", "tool": "WebSearch", "response": web_search, "signals": []},
        {"name": "后台任务长日志", "tool": "TaskOutput", "response": task_output, "signals": ["Task completed successfully"]},
    ]


def run_with_plugin(response, tool, env):
    payload = {
        "hook_event_name": "PostToolUse",
        "session_id": "benchmark",
        "tool_name": tool,
        "tool_input": {},
        "tool_response": response,
    }
    started = time.monotonic()
    completed = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(payload, ensure_ascii=False),
        text=True,
        capture_output=True,
        env=env,
        timeout=10,
        check=True,
    )
    elapsed_ms = (time.monotonic() - started) * 1000
    result = json.loads(completed.stdout) if completed.stdout else None
    if result is None:
        return response, elapsed_ms, None
    return result["hookSpecificOutput"]["updatedToolOutput"], elapsed_ms, result


def full_output_path(updated):
    text = visible_text(updated)
    match = re.search(r"full_output=([^\n]+)", text)
    return Path(match.group(1)) if match else None


def verify_full_output(path, response):
    if path is None or not path.is_file():
        return False
    if isinstance(response, str):
        return path.read_text(encoding="utf-8") == response
    return json.loads(path.read_text(encoding="utf-8")) == response


def run():
    cases = make_cases()
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "kimi.plugin.json").read_text(encoding="utf-8"))
    results = []

    with tempfile.TemporaryDirectory() as temp_dir:
        temp = Path(temp_dir)
        env = os.environ.copy()
        env["KIMI_CODE_HOME"] = str(temp / "kimi-home")
        env["KIMI_TOOL_OUTPUT_TRIMMER_CONFIG"] = str(temp / "no-user-config.json")
        env["KIMI_PLUGIN_ROOT"] = str(ROOT)
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        for case in cases:
            response = case["response"]
            without_text = visible_text(response)
            updated, elapsed_ms, hook_result = run_with_plugin(response, case["tool"], env)
            with_text = visible_text(updated)
            trimmed = hook_result is not None
            original_chars = len(without_text)

            if original_chars <= config["threshold_chars"]:
                assert not trimmed, case["name"]
                assert updated == response, case["name"]
            else:
                assert trimmed, case["name"]
                assert len(with_text) < original_chars, case["name"]

            path = full_output_path(updated) if trimmed else None
            preserved = verify_full_output(path, response) if trimmed else None
            if trimmed:
                assert preserved, case["name"]

            signals = case["signals"]
            signals_preserved = all(signal in with_text for signal in signals) if signals else None
            assert signals_preserved is not False, case["name"]

            attachments = case.get("attachments")
            attachments_preserved = None
            if attachments:
                attachments_preserved = all(item in non_text_blocks(updated) for item in attachments)
                assert attachments_preserved, case["name"]

            results.append(
                {
                    "name": case["name"],
                    "tool": case["tool"],
                    "original_chars": original_chars,
                    "without_plugin_chars": len(without_text),
                    "with_plugin_chars": len(with_text),
                    "without_plugin_estimated_tokens": estimate_tokens(without_text),
                    "with_plugin_estimated_tokens": estimate_tokens(with_text),
                    "reduction_percent": round((1 - len(with_text) / original_chars) * 100, 2),
                    "hook_elapsed_ms": round(elapsed_ms, 2),
                    "trimmed": trimmed,
                    "full_output_preserved": preserved,
                    "critical_signals_preserved": signals_preserved,
                    "attachments_preserved": attachments_preserved,
                }
            )

    total_original = sum(item["original_chars"] for item in results)
    total_with = sum(item["with_plugin_chars"] for item in results)
    total_without_tokens = sum(item["without_plugin_estimated_tokens"] for item in results)
    total_with_tokens = sum(item["with_plugin_estimated_tokens"] for item in results)
    trimmed_cases = [item for item in results if item["trimmed"]]
    elapsed = [item["hook_elapsed_ms"] for item in results]
    summary = {
        "cases": len(results),
        "trimmed_cases": len(trimmed_cases),
        "unchanged_cases": len(results) - len(trimmed_cases),
        "total_original_chars": total_original,
        "total_without_plugin_chars": total_original,
        "total_with_plugin_chars": total_with,
        "total_reduction_percent": round((1 - total_with / total_original) * 100, 2),
        "total_without_plugin_estimated_tokens": total_without_tokens,
        "total_with_plugin_estimated_tokens": total_with_tokens,
        "estimated_token_reduction_percent": round((1 - total_with_tokens / total_without_tokens) * 100, 2),
        "average_hook_elapsed_ms": round(statistics.mean(elapsed), 2),
        "max_hook_elapsed_ms": round(max(elapsed), 2),
        "all_trimmed_outputs_recoverable": all(item["full_output_preserved"] for item in trimmed_cases),
        "all_critical_signals_preserved": all(
            item["critical_signals_preserved"] is not False for item in results
        ),
        "all_attachments_preserved": all(item["attachments_preserved"] is not False for item in results),
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "plugin_version": manifest["version"],
        "method": "Same tool_response passed through directly versus processed by the real PostToolUse hook subprocess.",
        "token_estimator": "Approximation only: one token per non-ASCII character and one token per four ASCII characters.",
        "config": config,
        "summary": summary,
        "results": results,
    }
    return report


def markdown(report):
    summary = report["summary"]
    lines = [
        "# 有无插件对比测试",
        "",
        "## 测试方法",
        "",
        "对同一批 `tool_response` 分别采用两种处理方式：",
        "",
        "- **无插件**：工具结果直接进入上下文。",
        "- **有插件**：实际启动本仓库的 `PostToolUse` Hook 子进程，使用默认配置处理结果。",
        "",
        "字符数统计模型可见的文本内容。估算 token 采用“非 ASCII 字符约 1 token、ASCII 字符约 4 字符 1 token”，仅用于相对比较，并非模型计费数据。",
        "",
        "## 汇总",
        "",
        "| 指标 | 结果 |",
        "|---|---:|",
        "| 测试场景 | {cases} |".format(**summary),
        "| 实际裁剪 / 原样放行 | {trimmed_cases} / {unchanged_cases} |".format(**summary),
        "| 无插件总字符数 | {total_without_plugin_chars:,} |".format(**summary),
        "| 有插件总字符数 | {total_with_plugin_chars:,} |".format(**summary),
        "| 总字符减少 | {total_reduction_percent:.2f}% |".format(**summary),
        "| 无插件估算 token | {total_without_plugin_estimated_tokens:,} |".format(**summary),
        "| 有插件估算 token | {total_with_plugin_estimated_tokens:,} |".format(**summary),
        "| 估算 token 减少 | {estimated_token_reduction_percent:.2f}% |".format(**summary),
        "| 平均 Hook 耗时 | {average_hook_elapsed_ms:.2f} ms |".format(**summary),
        "| 最大 Hook 耗时 | {max_hook_elapsed_ms:.2f} ms |".format(**summary),
        "| 裁剪结果原文可恢复 | {all_trimmed_outputs_recoverable} |".format(**summary),
        "| 关键错误与结束信号保留 | {all_critical_signals_preserved} |".format(**summary),
        "| 非文本附件保留 | {all_attachments_preserved} |".format(**summary),
        "",
        "## 分项结果",
        "",
        "| 场景 | 工具 | 原字符数 | 有插件字符数 | 减少 | 估算 token：无 → 有 | Hook 耗时 | 原文一致 |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for item in report["results"]:
        preserved = "—" if item["full_output_preserved"] is None else ("是" if item["full_output_preserved"] else "否")
        lines.append(
            "| {name} | `{tool}` | {original_chars:,} | {with_plugin_chars:,} | {reduction_percent:.2f}% | "
            "{without_plugin_estimated_tokens:,} → {with_plugin_estimated_tokens:,} | {hook_elapsed_ms:.2f} ms | {preserved} |".format(
                preserved=preserved, **item
            )
        )
    lines.extend(
        [
            "",
            "## 完整性断言",
            "",
            "- 超过阈值的每个场景都必须触发裁剪，且输出字符数下降。",
            "- 短结果必须原样返回，不生成原文转储文件。",
            "- 每个裁剪场景的完整原文都必须与输入一致；结构化数据按 JSON 值比较。",
            "- 指定的关键错误、失败及完成信号必须仍出现在裁剪结果中。",
            "- MCP 图片内容块必须保留。",
            "",
            "本测试衡量工具结果进入上下文前的体积和 Hook 处理开销，不涉及模型回答质量评分。",
            "",
            "重新运行：",
            "",
            "```bash",
            "python3 benchmarks/run_benchmarks.py",
            "```",
            "",
            "机器可读数据见 `results.json`。",
            "",
        ]
    )
    return "\n".join(lines)


def main():
    report = run()
    output_dir = Path(__file__).resolve().parent
    (output_dir / "results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "results.md").write_text(markdown(report), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
