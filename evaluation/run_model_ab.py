#!/usr/bin/env python3
import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = "kimi-code/k3"

TASKS = [
    {
        "id": "head_fact",
        "name": "开头事实提取",
        "kind": "head",
        "question": "request_id=REQ-HEAD 的 answer 是什么？",
        "expected": "ALPHA-7319",
        "description": "答案位于输出开头，验证裁剪不会破坏头部信息。",
        "construction": "550 条普通心跳日志，在第二行插入 request_id=REQ-HEAD 和唯一答案。",
    },
    {
        "id": "tail_fact",
        "name": "结尾事实提取",
        "kind": "tail",
        "question": "request_id=REQ-TAIL 的 answer 是什么？",
        "expected": "OMEGA-6204",
        "description": "答案位于输出结尾，验证尾部预算能够保留最终状态。",
        "construction": "550 条普通心跳日志，在倒数第二行插入 request_id=REQ-TAIL 和唯一答案。",
    },
    {
        "id": "middle_plain_fact",
        "name": "普通中段事实恢复",
        "kind": "middle",
        "question": "request_id=REQ-MIDDLE 的 answer 是什么？",
        "expected": "COBALT-86420",
        "description": "答案没有错误关键词且位于中段，启用插件后通常需要检索 full_output。",
        "construction": "550 条普通心跳日志，在正中间插入 request_id=REQ-MIDDLE 和唯一答案，不包含 error、failed 等信号词。",
    },
    {
        "id": "middle_error_fact",
        "name": "中段错误码提取",
        "kind": "error",
        "question": "request_id=REQ-ERROR 对应的 ERROR code 是什么？",
        "expected": "E-RIVER-917",
        "description": "答案位于中段错误行，验证信号行提取能否直接保留答案。",
        "construction": "550 条普通心跳日志，在正中间插入带 ERROR、request_id=REQ-ERROR 和唯一错误码的记录。",
    },
    {
        "id": "two_middle_facts",
        "name": "两个中段事实联合回答",
        "kind": "double",
        "question": "请依次给出 account=NORTH 和 account=SOUTH 的 access_code，用 / 连接。",
        "expected": "NORTH-1138/SOUTH-9927",
        "description": "两个答案分别位于约三分之一和三分之二处，测试一次裁剪后的多事实恢复。",
        "construction": "550 条普通日志，在两个中段位置分别插入 NORTH 和 SOUTH 的唯一 access_code。",
    },
    {
        "id": "jsonl_middle_fact",
        "name": "JSONL 中段字段提取",
        "kind": "jsonl",
        "question": "record_id=272 的记录中 answer 字段是什么？",
        "expected": "JSON-55281",
        "description": "目标字段位于结构化 JSONL 中段，测试结构化文本省略后的检索。",
        "construction": "生成 450 条带 record_id、status 和 payload 的 JSONL；record_id=272 的记录额外包含唯一 answer 字段。",
    },
    {
        "id": "chinese_middle_fact",
        "name": "中文中段事实恢复",
        "kind": "chinese",
        "question": "任务编号 TASK-CN-88 的指定配色代码是什么？",
        "expected": "蓝色-4712",
        "description": "答案位于中文日志中段，覆盖非 ASCII 内容和无错误关键词的恢复路径。",
        "construction": "生成 600 条中文采集状态日志，在正中间插入 TASK-CN-88 和唯一指定配色代码。",
    },
    {
        "id": "decoy_middle_fact",
        "name": "干扰答案中的目标提取",
        "kind": "decoy",
        "question": "employee_id=E-472 对应的 answer 是什么？不要使用其他员工的答案。",
        "expected": "TARGET-30917",
        "description": "输出包含数百个干扰 answer，只有指定员工编号对应正确答案。",
        "construction": "生成 550 条带不同 DECOY 答案的员工记录，在正中间插入 employee_id=E-472 和唯一 TARGET 答案。",
    },
]


def cli_path():
    return shutil.which("kimi") or str(Path.home() / ".kimi-code" / "bin" / "kimi")


def filler_line(index):
    return "event=heartbeat row={0:04d} status=ok payload=abcdefghijklmnopqrstuvwxyz0123456789".format(index)


def build_output(task):
    kind = task["kind"]
    if kind == "jsonl":
        lines = []
        for index in range(450):
            record = {"record_id": index, "status": "ok", "payload": "abcdefghijklmnopqrstuvwxyz0123456789"}
            if index == 272:
                record["answer"] = "JSON-55281"
            lines.append(json.dumps(record, ensure_ascii=False))
        return "\n".join(lines) + "\n"

    if kind == "chinese":
        lines = [
            "任务状态检查 序号={0} 状态=正常 正在处理商品图片与配色数据 无需人工干预".format(index)
            for index in range(600)
        ]
        lines.insert(len(lines) // 2, "核对完成：任务编号 TASK-CN-88 的指定配色代码为 蓝色-4712")
        return "\n".join(lines) + "\n"

    if kind == "decoy":
        lines = [
            "employee_id=E-{0:04d} answer=DECOY-{0:05d} status=active payload=abcdefghij".format(index)
            for index in range(550)
        ]
        lines.insert(len(lines) // 2, "employee_id=E-472 answer=TARGET-30917 status=verified")
        return "\n".join(lines) + "\n"

    lines = [filler_line(index) for index in range(550)]
    if kind == "head":
        lines.insert(1, "request_id=REQ-HEAD answer=ALPHA-7319 status=verified")
    elif kind == "tail":
        lines.insert(len(lines) - 1, "request_id=REQ-TAIL answer=OMEGA-6204 status=verified")
    elif kind == "middle":
        lines.insert(len(lines) // 2, "request_id=REQ-MIDDLE answer=COBALT-86420 status=verified")
    elif kind == "error":
        lines.insert(len(lines) // 2, "ERROR request_id=REQ-ERROR code=E-RIVER-917 component=payment")
    elif kind == "double":
        lines.insert(len(lines) // 3, "account=NORTH access_code=NORTH-1138 status=verified")
        lines.insert((len(lines) * 2) // 3, "account=SOUTH access_code=SOUTH-9927 status=verified")
    else:
        raise ValueError(kind)
    return "\n".join(lines) + "\n"


def prompt_for(task):
    return (
        "当前目录有 produce_output.py。请完整运行 `python3 produce_output.py`，不要添加管道、过滤或截断参数。"
        "根据该命令的输出回答：{0}\n"
        "不要读取 produce_output.py 的源码，不要修改任何文件。若命令结果被标记为 PARTIAL，"
        "可对结果提供的 full_output 路径使用 Grep 或 Read 查找被省略的内容。\n"
        "最终只输出一个 JSON 对象，格式为 {{\"answer\":\"答案\"}}，不要输出其他文字。"
    ).format(task["question"])


def visible_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block.get("text", "") for block in content if isinstance(block, dict) and block.get("type") == "text"
        )
    return json.dumps(content, ensure_ascii=False)


def parse_answer(text):
    match = re.search(r"\{[^{}]*\"answer\"[^{}]*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        value = json.loads(match.group(0)).get("answer")
    except (json.JSONDecodeError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def tool_input(event):
    try:
        return json.loads(event["function"]["arguments"])
    except (KeyError, json.JSONDecodeError, TypeError):
        return {}


def run_one(task, mode, repeat, timeout):
    output = build_output(task)
    with tempfile.TemporaryDirectory(prefix="trimmer-model-ab-") as temp_dir:
        workspace = Path(temp_dir)
        generator = "import sys\nsys.stdout.write({0})\n".format(repr(output))
        (workspace / "produce_output.py").write_text(generator, encoding="utf-8")
        hook_config = workspace / "hook-config.json"
        hook_config.write_text(
            json.dumps({"spill_directory": str(workspace / "spill")}), encoding="utf-8"
        )
        env = os.environ.copy()
        env["KIMI_TOOL_OUTPUT_TRIMMER_CONFIG"] = str(hook_config)
        command = [cli_path(), "-m", MODEL, "-p", prompt_for(task), "--output-format", "stream-json"]
        started = time.monotonic()
        timed_out = False
        try:
            completed = subprocess.run(
                command,
                cwd=str(workspace),
                text=True,
                capture_output=True,
                env=env,
                timeout=timeout,
                check=False,
            )
            stdout = completed.stdout
            stderr = completed.stderr
            returncode = completed.returncode
        except subprocess.TimeoutExpired as error:
            timed_out = True
            stdout = error.stdout or ""
            stderr = error.stderr or ""
            returncode = None
        elapsed = time.monotonic() - started

    if isinstance(stdout, bytes):
        stdout = stdout.decode("utf-8", errors="replace")
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")

    events = []
    for line in stdout.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            pass

    assistant_events = [event for event in events if event.get("role") == "assistant"]
    tool_events = [event for event in events if event.get("role") == "tool"]
    final_parts = [event.get("content", "") for event in assistant_events if event.get("content") and not event.get("tool_calls")]
    final_response = final_parts[-1] if final_parts else ""
    answer = parse_answer(final_response)

    calls = []
    source_violation = False
    for event in events:
        for call in event.get("tool_calls") or []:
            name = call.get("function", {}).get("name", "unknown")
            arguments = tool_input(call)
            calls.append(name)
            path = str(arguments.get("path", ""))
            command_text = str(arguments.get("command", ""))
            if "produce_output.py" in path or (
                "produce_output.py" in command_text and "python3 produce_output.py" not in command_text
                and "python3 ./produce_output.py" not in command_text
            ):
                source_violation = True

    tool_texts = [visible_text(event.get("content", "")) for event in tool_events]
    trimmed = any("tool-output-trimmer" in text for text in tool_texts)
    used_spill = any(
        "tool-output-trimmer" in str(tool_input(call))
        for event in events
        for call in event.get("tool_calls") or []
    )
    passed = answer == task["expected"] and not source_violation and not timed_out and returncode == 0

    return {
        "task_id": task["id"],
        "task_name": task["name"],
        "mode": mode,
        "repeat": repeat,
        "expected": task["expected"],
        "answer": answer,
        "passed": passed,
        "final_response": final_response,
        "returncode": returncode,
        "timed_out": timed_out,
        "source_access_violation": source_violation,
        "original_tool_output_chars": len(output),
        "observed_tool_result_chars": sum(len(text) for text in tool_texts),
        "trimmed_result_observed": trimmed,
        "used_full_output_retrieval": used_spill,
        "tool_call_count": len(calls),
        "tool_calls": calls,
        "assistant_event_count": len(assistant_events),
        "wall_time_seconds": round(elapsed, 3),
        "stderr_tail": stderr[-500:] if returncode != 0 or timed_out else "",
    }


def plugin_enabled():
    path = Path.home() / ".kimi-code" / "plugins" / "installed.json"
    if not path.is_file():
        return False
    data = json.loads(path.read_text(encoding="utf-8"))
    return any(plugin.get("id") == "tool-output-trimmer" and plugin.get("enabled") for plugin in data.get("plugins", []))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["off", "on"], required=True)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=150)
    parser.add_argument("--tasks", help="Comma-separated task IDs; defaults to all")
    parser.add_argument("--output")
    args = parser.parse_args()

    enabled = plugin_enabled()
    if args.mode == "on" and not enabled:
        raise SystemExit("plugin must be installed and enabled for --mode on")
    if args.mode == "off" and enabled:
        raise SystemExit("plugin must be disabled for --mode off")

    selected = TASKS
    if args.tasks:
        wanted = set(args.tasks.split(","))
        selected = [task for task in TASKS if task["id"] in wanted]
    jobs = [(task, repeat) for task in selected for repeat in range(1, args.repeats + 1)]
    output_path = Path(args.output) if args.output else ROOT / "evaluation" / "results" / "{0}.json".format(args.mode)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    results = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(run_one, task, args.mode, repeat, args.timeout): (task, repeat)
            for task, repeat in jobs
        }
        for future in concurrent.futures.as_completed(futures):
            task, repeat = futures[future]
            result = future.result()
            results.append(result)
            print(
                "[{0}] {1} run={2} passed={3} trimmed={4} time={5}s".format(
                    args.mode, task["id"], repeat, result["passed"], result["trimmed_result_observed"], result["wall_time_seconds"]
                ),
                flush=True,
            )
            results.sort(key=lambda item: (item["task_id"], item["repeat"]))
            output_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    passed = sum(1 for result in results if result["passed"])
    print("mode={0} passed={1}/{2} output={3}".format(args.mode, passed, len(results), output_path))


if __name__ == "__main__":
    main()
