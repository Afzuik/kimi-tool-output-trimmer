#!/usr/bin/env python3
import json
import platform
import statistics
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from run_model_ab import MODEL, TASKS, build_output, cli_path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evaluation" / "results"


def mean(values):
    return round(statistics.mean(values), 3) if values else None


def summarize_mode(results):
    return {
        "runs": len(results),
        "passed": sum(1 for item in results if item["passed"]),
        "pass_rate_percent": round(100 * sum(1 for item in results if item["passed"]) / len(results), 2),
        "correct_answers": sum(1 for item in results if item["answer"] == item["expected"]),
        "answer_accuracy_percent": round(100 * sum(1 for item in results if item["answer"] == item["expected"]) / len(results), 2),
        "average_wall_time_seconds": mean([item["wall_time_seconds"] for item in results]),
        "median_wall_time_seconds": round(statistics.median(item["wall_time_seconds"] for item in results), 3),
        "average_tool_calls": mean([item["tool_call_count"] for item in results]),
        "total_observed_tool_result_chars": sum(item["observed_tool_result_chars"] for item in results),
        "trimmed_runs": sum(1 for item in results if item["trimmed_result_observed"]),
        "full_output_retrieval_runs": sum(1 for item in results if item["used_full_output_retrieval"]),
        "source_access_violations": sum(1 for item in results if item["source_access_violation"]),
        "timeouts": sum(1 for item in results if item["timed_out"]),
    }


def summarize_task(task, off, on):
    return {
        "task_id": task["id"],
        "name": task["name"],
        "description": task["description"],
        "construction": task["construction"],
        "original_output_chars": len(build_output(task)),
        "off": summarize_mode(off),
        "on": summarize_mode(on),
    }


def outcome(item):
    if item["passed"]:
        return "通过"
    if item["answer"] == item["expected"] and item["source_access_violation"]:
        return "答案正确但违反任务约束"
    if item["timed_out"]:
        return "超时"
    return "失败"


def markdown(report):
    overall = report["overall"]
    off = overall["off"]
    on = overall["on"]
    context_reduction = 100 * (1 - on["total_observed_tool_result_chars"] / off["total_observed_tool_result_chars"])
    time_change = 100 * (on["average_wall_time_seconds"] / off["average_wall_time_seconds"] - 1)
    violation_tasks = sorted(
        {item["task_name"] for item in report["raw"]["off"] + report["raw"]["on"] if item["source_access_violation"]}
    )
    lines = [
        "# 模型任务通过率与 Harness 性能 A/B 测试",
        "",
        "## 测试设计",
        "",
        "本测试使用真实 Kimi Code CLI 和模型执行任务，不是模拟模型回答。两组使用相同任务、相同生成数据、相同模型和独立临时工作目录。",
        "",
        "- 模型：`{0}`。".format(report["model"]),
        "- CLI：`{0}`。".format(report["cli_version"]),
        "- 环境：{0}，Python {1}。".format(report["environment"]["platform"], report["environment"]["python"]),
        "- 任务数：{0}；每组每任务重复 {1} 次；每组共 {2} 次运行。".format(len(TASKS), report["repeats"], overall["off"]["runs"]),
        "- 无插件组：禁用 `tool-output-trimmer`，Bash 结果直接进入模型上下文。",
        "- 有插件组：启用插件，通过真实 `PostToolUse` Hook 裁剪结果；必要时模型可自行 Grep/Read `full_output`。",
        "",
        "每次运行都要求模型完整执行 `python3 produce_output.py`，不得添加过滤管道或读取生成器源码。最终答案必须是 `{\"answer\":\"...\"}` JSON。只有答案精确匹配、进程正常结束、未超时且未读取源码才计为通过。",
        "",
        "## 总体结果",
        "",
        "| 指标 | 无插件 | 有插件 |",
        "|---|---:|---:|",
        "| 通过数 | {off[passed]}/{off[runs]} | {on[passed]}/{on[runs]} |".format(**overall),
        "| 通过率 | {off[pass_rate_percent]:.2f}% | {on[pass_rate_percent]:.2f}% |".format(**overall),
        "| 答案准确率（不处罚约束违规） | {off[answer_accuracy_percent]:.2f}% | {on[answer_accuracy_percent]:.2f}% |".format(**overall),
        "| 平均端到端耗时 | {off[average_wall_time_seconds]:.3f}s | {on[average_wall_time_seconds]:.3f}s |".format(**overall),
        "| 中位端到端耗时 | {off[median_wall_time_seconds]:.3f}s | {on[median_wall_time_seconds]:.3f}s |".format(**overall),
        "| 平均工具调用数 | {off[average_tool_calls]:.3f} | {on[average_tool_calls]:.3f} |".format(**overall),
        "| 工具结果进入上下文的累计字符数 | {off[total_observed_tool_result_chars]:,} | {on[total_observed_tool_result_chars]:,} |".format(**overall),
        "| 发生裁剪的运行 | {off[trimmed_runs]} | {on[trimmed_runs]} |".format(**overall),
        "| 主动检索完整原文的运行 | {off[full_output_retrieval_runs]} | {on[full_output_retrieval_runs]} |".format(**overall),
        "| 超时 | {off[timeouts]} | {on[timeouts]} |".format(**overall),
        "| 源码或命令约束违规 | {off[source_access_violations]} | {on[source_access_violations]} |".format(**overall),
        "",
        "累计字符数是各次运行观察到的工具结果文本量，包含后续检索原文产生的结果，因此它不是单次请求 token 数，也不是计费 token。",
        "",
        "## 结果解读",
        "",
        "- 严格通过率：无插件 {0:.2f}%，有插件 {1:.2f}%；答案准确率：无插件 {2:.2f}%，有插件 {3:.2f}%。".format(
            off["pass_rate_percent"], on["pass_rate_percent"], off["answer_accuracy_percent"], on["answer_accuracy_percent"]
        ),
        "- 包含后续原文检索在内，工具结果累计文本量从 {0:,} 降至 {1:,} 字符，减少 {2:.2f}%。".format(
            off["total_observed_tool_result_chars"], on["total_observed_tool_result_chars"], context_reduction
        ),
        "- 平均端到端耗时从 {0:.3f}s 变为 {1:.3f}s，变化 {2:+.2f}%；平均工具调用数从 {3:.3f} 变为 {4:.3f}。".format(
            off["average_wall_time_seconds"], on["average_wall_time_seconds"], time_change,
            off["average_tool_calls"], on["average_tool_calls"]
        ),
        "- 有插件组有 {0}/{1} 次运行主动检索完整原文；这类检索能恢复普通中段信息，但会增加一次或多次工具调用。".format(
            on["full_output_retrieval_runs"], on["runs"]
        ),
        "- 源码或命令约束违规来自：{0}。这些运行即使答案正确也不计为通过。".format("、".join(violation_tasks) if violation_tasks else "无"),
        "",
        "本批样本中没有观察到通过率或答案准确率下降。主要 Harness 代价是原文检索带来的额外工具调用和端到端等待；Hook 自身独立开销另见 `benchmarks/results.md`。",
        "",
        "## 分场景通过率与性能",
        "",
        "| 场景 | 原始输出字符 | 无插件通过率 | 有插件通过率 | 平均耗时：无 → 有 | 平均工具数：无 → 有 | 有插件原文检索 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for item in report["tasks"]:
        lines.append(
            "| {name} | {original_output_chars:,} | {off[pass_rate_percent]:.2f}% ({off[passed]}/{off[runs]}) | "
            "{on[pass_rate_percent]:.2f}% ({on[passed]}/{on[runs]}) | {off[average_wall_time_seconds]:.3f}s → {on[average_wall_time_seconds]:.3f}s | "
            "{off[average_tool_calls]:.2f} → {on[average_tool_calls]:.2f} | {on[full_output_retrieval_runs]}/{on[runs]} |".format(**item)
        )

    lines.extend(["", "## 场景说明与构造", ""])
    for index, item in enumerate(report["tasks"], 1):
        lines.extend(
            [
                "### {0}. {1}".format(index, item["name"]),
                "",
                "- **测试目的**：{description}".format(**item),
                "- **数据构造**：{construction}".format(**item),
                "- **原始输出**：{original_output_chars:,} 字符。".format(**item),
                "- **通过情况**：无插件 {off[passed]}/{off[runs]}，有插件 {on[passed]}/{on[runs]}。".format(**item),
                "",
            ]
        )

    lines.extend(
        [
            "## 单次运行明细",
            "",
            "| 场景 | 运行 | 无插件：通过 / 耗时 / 工具数 | 有插件：通过 / 耗时 / 工具数 |",
            "|---|---:|---|---|",
        ]
    )
    off_by_key = {(item["task_id"], item["repeat"]): item for item in report["raw"]["off"]}
    on_by_key = {(item["task_id"], item["repeat"]): item for item in report["raw"]["on"]}
    for task in TASKS:
        for repeat in range(1, report["repeats"] + 1):
            off = off_by_key[(task["id"], repeat)]
            on = on_by_key[(task["id"], repeat)]
            lines.append(
                "| {0} | {1} | {2} / {3:.3f}s / {4} | {5} / {6:.3f}s / {7} |".format(
                    task["name"], repeat,
                    "通过" if off["passed"] else outcome(off), off["wall_time_seconds"], off["tool_call_count"],
                    "通过" if on["passed"] else outcome(on), on["wall_time_seconds"], on["tool_call_count"],
                )
            )

    lines.extend(
        [
            "",
            "## 结论边界",
            "",
            "这是针对工具结果裁剪路径的小样本任务测试。通过率会受模型随机性、提示词和检索策略影响；每组每任务仅重复两次，不用于推断统计显著性或其他模型上的表现。端到端耗时包含模型网络和推理时间，Hook 自身开销应结合 `benchmarks/results.md` 中的独立测量理解。",
            "",
            "原始单次结果见 `results/off.json` 和 `results/on.json`，机器可读汇总见 `model-ab-results.json`。",
            "",
            "重新运行完整 A/B 测试：",
            "",
            "1. 在 `/plugins` 中禁用 `tool-output-trimmer`，运行 `python3 evaluation/run_model_ab.py --mode off`。",
            "2. 重新启用插件，运行 `python3 evaluation/run_model_ab.py --mode on`。",
            "3. 运行 `python3 evaluation/summarize_model_ab.py` 生成报告。",
            "",
            "运行器会检查插件状态，避免把实验组和对照组跑反。每次运行使用独立临时目录，新版本的原文转储也会随临时目录清理。",
            "",
            "重新生成报告：",
            "",
            "```bash",
            "python3 evaluation/summarize_model_ab.py",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main():
    off = json.loads((RESULTS / "off.json").read_text(encoding="utf-8"))
    on = json.loads((RESULTS / "on.json").read_text(encoding="utf-8"))
    repeats = max(item["repeat"] for item in off + on)
    expected = len(TASKS) * repeats
    if len(off) != expected or len(on) != expected:
        raise SystemExit("expected {0} results per mode, got off={1}, on={2}".format(expected, len(off), len(on)))

    tasks = []
    for task in TASKS:
        task_off = [item for item in off if item["task_id"] == task["id"]]
        task_on = [item for item in on if item["task_id"] == task["id"]]
        if len(task_off) != repeats or len(task_on) != repeats:
            raise SystemExit("missing results for {0}".format(task["id"]))
        tasks.append(summarize_task(task, task_off, task_on))

    off_summary = summarize_mode(off)
    on_summary = summarize_mode(on)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": MODEL,
        "cli_version": subprocess.check_output([cli_path(), "--version"], text=True).strip(),
        "environment": {"platform": platform.platform(), "python": platform.python_version()},
        "repeats": repeats,
        "overall": {"off": off_summary, "on": on_summary},
        "comparison": {
            "observed_tool_result_reduction_percent": round(
                100 * (1 - on_summary["total_observed_tool_result_chars"] / off_summary["total_observed_tool_result_chars"]), 2
            ),
            "average_wall_time_change_percent": round(
                100 * (on_summary["average_wall_time_seconds"] / off_summary["average_wall_time_seconds"] - 1), 2
            ),
            "pass_rate_difference_percentage_points": round(
                on_summary["pass_rate_percent"] - off_summary["pass_rate_percent"], 2
            ),
        },
        "tasks": tasks,
        "raw": {"off": off, "on": on},
    }
    (ROOT / "evaluation" / "model-ab-results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (ROOT / "evaluation" / "model-ab-report.md").write_text(markdown(report), encoding="utf-8")
    print(json.dumps(report["overall"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
