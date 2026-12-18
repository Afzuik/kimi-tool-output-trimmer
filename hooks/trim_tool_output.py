#!/usr/bin/env python3
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_CONFIG = {
    "enabled": True,
    "threshold_chars": 24000,
    "max_output_chars": 12000,
    "head_ratio": 0.3,
    "tail_ratio": 0.55,
    "preserve_signal_lines": True,
    "signal_max_lines": 20,
    "signal_line_chars": 300,
    "signal_pattern": r"(?i)(?:\berror\b|\bfailed\b|\bfailure\b|\bexception\b|\btraceback\b|\bfatal\b|失败|错误|异常|报错)",
    "excluded_tools": ["ReadMediaFile", "Skill", "AskUserQuestion", "ExitPlanMode"],
    "spill_directory": "",
}


class ConfigError(ValueError):
    pass


def kimi_home():
    return Path(os.environ.get("KIMI_CODE_HOME", str(Path.home() / ".kimi-code")))


def load_config():
    plugin_root = Path(
        os.environ.get("KIMI_PLUGIN_ROOT", str(Path(__file__).resolve().parents[1]))
    )
    override = os.environ.get("KIMI_TOOL_OUTPUT_TRIMMER_CONFIG")
    user_config = Path(override).expanduser() if override else kimi_home() / "tool-output-trimmer.json"

    config = dict(DEFAULT_CONFIG)
    for path in (plugin_root / "config.json", user_config):
        if not path.is_file():
            continue
        with path.open("r", encoding="utf-8") as handle:
            values = json.load(handle)
        if not isinstance(values, dict):
            raise ConfigError("configuration must be a JSON object: {0}".format(path))
        config.update(values)

    validate_config(config)
    return config


def validate_config(config):
    for key in ("enabled", "preserve_signal_lines"):
        if not isinstance(config.get(key), bool):
            raise ConfigError("{0} must be a boolean".format(key))

    for key in ("threshold_chars", "max_output_chars", "signal_max_lines", "signal_line_chars"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ConfigError("{0} must be a non-negative integer".format(key))

    if config["threshold_chars"] < 1:
        raise ConfigError("threshold_chars must be positive")
    if config["max_output_chars"] < 500:
        raise ConfigError("max_output_chars must be at least 500")
    if config["max_output_chars"] >= config["threshold_chars"]:
        raise ConfigError("max_output_chars must be smaller than threshold_chars")

    for key in ("head_ratio", "tail_ratio"):
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1:
            raise ConfigError("{0} must be a number in [0, 1)".format(key))
    if config["head_ratio"] + config["tail_ratio"] >= 1:
        raise ConfigError("head_ratio + tail_ratio must be smaller than 1")

    if not isinstance(config.get("excluded_tools"), list) or not all(
        isinstance(item, str) for item in config["excluded_tools"]
    ):
        raise ConfigError("excluded_tools must be an array of strings")
    if not isinstance(config.get("spill_directory"), str):
        raise ConfigError("spill_directory must be a string")

    try:
        re.compile(config["signal_pattern"])
    except (TypeError, re.error) as error:
        raise ConfigError("invalid signal_pattern: {0}".format(error))


def encode_json(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def response_text(response):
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
            pieces.append(encode_json({"structuredContent": response["structuredContent"]}))
        if pieces:
            return "\n".join(pieces)

    if isinstance(response, list):
        pieces = text_blocks(response)
        if pieces:
            return "\n".join(pieces)

    return encode_json(response)


def text_blocks(blocks):
    return [
        block["text"]
        for block in blocks
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ]


def safe_name(value):
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "unknown")).strip("-.")
    return (cleaned or "unknown")[:80]


def spill_original(response, payload, config):
    if config["spill_directory"]:
        root = Path(config["spill_directory"]).expanduser()
    else:
        root = kimi_home() / "tool-output-trimmer" / "results"

    session_name = safe_name(payload.get("session_id"))
    directory = root / session_name
    directory_created = not directory.exists()
    directory.mkdir(parents=True, exist_ok=True)
    if directory_created:
        os.chmod(str(directory), 0o700)

    suffix = ".txt" if isinstance(response, str) else ".json"
    filename = "{0}-{1}-{2}{3}".format(
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
        safe_name(payload.get("tool_name")),
        uuid.uuid4().hex[:10],
        suffix,
    )
    path = directory / filename
    raw = response if isinstance(response, str) else encode_json(response)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(raw)
    os.chmod(str(path), 0o600)
    return path


def select_signal_lines(text, head_chars, tail_chars, budget, config):
    if not config["preserve_signal_lines"] or budget <= 0 or config["signal_max_lines"] == 0:
        return []

    pattern = re.compile(config["signal_pattern"])
    middle_end = len(text) - tail_chars if tail_chars else len(text)
    middle = text[head_chars:middle_end]
    first_line = text[:head_chars].count("\n") + 1
    selected = []
    used = 0

    for index, line in enumerate(middle.splitlines()):
        if not pattern.search(line):
            continue
        cleaned = line.strip()
        if not cleaned:
            continue
        if len(cleaned) > config["signal_line_chars"]:
            cleaned = cleaned[: config["signal_line_chars"]] + "..."
        entry = "line {0}: {1}".format(first_line + index, cleaned)
        required = len(entry) + 1
        if len(selected) >= config["signal_max_lines"] or used + required > budget:
            break
        selected.append(entry)
        used += required

    return selected


def trim_text(text, tool_name, full_path, config):
    total_lines = text.count("\n") + 1
    header = (
        "[tool-output-trimmer] tool={0} original_chars={1} original_lines={2}\n"
        "PARTIAL result. full_output={3}\n"
        "Use Read or Grep on full_output to inspect omitted content."
    ).format(tool_name, len(text), total_lines, full_path)
    marker_template = "\n--- OMITTED {0} CHARS FROM MIDDLE ---\n"
    marker_reserve = marker_template.format(len(text))
    labels = "\n--- HEAD ---\n\n--- SIGNAL LINES FROM OMITTED MIDDLE ---\n\n--- TAIL ---\n"
    available = max(
        0,
        config["max_output_chars"] - len(header) - len(marker_reserve) - len(labels),
    )

    head_chars = int(available * config["head_ratio"])
    tail_chars = int(available * config["tail_ratio"])
    signal_budget = available - head_chars - tail_chars

    head = text[:head_chars]
    tail = text[len(text) - tail_chars :] if tail_chars else ""
    signals = select_signal_lines(text, head_chars, tail_chars, signal_budget, config)

    if not signals:
        tail_chars += signal_budget
        tail = text[len(text) - tail_chars :] if tail_chars else ""

    omitted = len(text) - head_chars - tail_chars
    parts = [header, "--- HEAD ---", head, marker_template.format(omitted).strip("\n")]
    if signals:
        parts.extend(["--- SIGNAL LINES FROM OMITTED MIDDLE ---", "\n".join(signals)])
    parts.extend(["--- TAIL ---", tail])
    return "\n".join(parts)


def replacement_value(response, trimmed):
    blocks = None
    if isinstance(response, list):
        blocks = response
    elif isinstance(response, dict) and isinstance(response.get("content"), list):
        blocks = response["content"]

    if blocks is not None:
        non_text = [
            block
            for block in blocks
            if not (isinstance(block, dict) and block.get("type") == "text")
        ]
        if non_text:
            return [{"type": "text", "text": trimmed}] + non_text
    return trimmed


def run(payload):
    config = load_config()
    if not config["enabled"] or payload.get("hook_event_name") != "PostToolUse":
        return None

    tool_name = str(payload.get("tool_name") or "unknown")
    if tool_name in config["excluded_tools"] or "tool_response" not in payload:
        return None

    response = payload["tool_response"]
    text = response_text(response)
    if len(text) <= config["threshold_chars"]:
        return None

    full_path = spill_original(response, payload, config)
    trimmed = trim_text(text, tool_name, full_path, config)
    return {"hookSpecificOutput": {"updatedToolOutput": replacement_value(response, trimmed)}}


def main():
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("hook input must be a JSON object")
        result = run(payload)
        if result is not None:
            json.dump(result, sys.stdout, ensure_ascii=False)
            sys.stdout.write("\n")
    except Exception as error:
        print("tool-output-trimmer: {0}".format(error), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
