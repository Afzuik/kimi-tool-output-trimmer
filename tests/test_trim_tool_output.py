import json
import os
import stat
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN_ROOT / "hooks" / "trim_tool_output.py"


class HookTest(unittest.TestCase):
    def run_hook(self, payload, config=None, raw_input=None, wire_output=None, task_output=None):
        temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(temp))
        config_path = temp / "config.json"
        values = {
            "threshold_chars": 1000,
            "max_output_chars": 800,
            "head_ratio": 0.3,
            "tail_ratio": 0.55,
        }
        if config:
            values.update(config)
        config_path.write_text(json.dumps(values), encoding="utf-8")
        env = os.environ.copy()
        env["KIMI_CODE_HOME"] = str(temp / "kimi-home")
        env["KIMI_TOOL_OUTPUT_TRIMMER_CONFIG"] = str(config_path)
        env["KIMI_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        if wire_output is not None:
            wire = temp / "kimi-home" / "sessions" / "wd_test" / "session-test" / "agents" / "main" / "wire.jsonl"
            wire.parent.mkdir(parents=True)
            record = {
                "event": {
                    "type": "tool.result",
                    "toolCallId": "tool-test",
                    "result": {"output": wire_output},
                }
            }
            wire.write_text(json.dumps(record) + "\n", encoding="utf-8")
        if task_output is not None:
            task_log = temp / "kimi-home" / "sessions" / "wd_test" / "session-test" / "agents" / "main" / "tasks" / "bash-test" / "output.log"
            task_log.parent.mkdir(parents=True)
            task_log.write_text(task_output, encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=raw_input if raw_input is not None else json.dumps(payload),
            text=True,
            capture_output=True,
            env=env,
            timeout=5,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout) if completed.stdout else None
        return result, completed, temp

    def payload(self, response, tool_name="Bash"):
        return {
            "hook_event_name": "PostToolUse",
            "session_id": "session-test",
            "tool_name": tool_name,
            "tool_input": {},
            "tool_response": response,
        }

    def test_short_output_is_unchanged(self):
        result, completed, temp = self.run_hook(self.payload("short result"))
        self.assertIsNone(result)
        self.assertEqual(completed.stderr, "")
        self.assertFalse((temp / "kimi-home" / "tool-output-trimmer").exists())

    def test_long_output_is_trimmed_and_spilled(self):
        original = "START-MARKER\n" + "\n".join("line {0}".format(i) for i in range(1000)) + "\nEND-MARKER"
        result, _, _ = self.run_hook(self.payload(original))
        updated = result["hookSpecificOutput"]["updatedToolOutput"]
        self.assertLess(len(updated), len(original))
        self.assertIn("START-MARKER", updated)
        self.assertIn("END-MARKER", updated)
        self.assertIn("OMITTED", updated)
        full_path = Path(updated.split("full_output=", 1)[1].splitlines()[0])
        self.assertEqual(full_path.read_text(encoding="utf-8"), original)
        self.assertEqual(stat.S_IMODE(full_path.stat().st_mode), 0o600)

    def test_error_lines_from_middle_are_preserved(self):
        original = (
            "begin\n"
            + "ordinary prefix\n" * 100
            + "ERROR: middle exploded\n"
            + "ordinary suffix\n" * 100
            + "end"
        )
        result, _, _ = self.run_hook(self.payload(original))
        updated = result["hookSpecificOutput"]["updatedToolOutput"]
        self.assertIn("ERROR: middle exploded", updated)
        self.assertIn("SIGNAL LINES", updated)

    def test_non_text_content_blocks_are_preserved(self):
        image = {"type": "image", "source": {"url": "kimi-file://image"}}
        response = [{"type": "text", "text": "x" * 5000}, image]
        result, _, _ = self.run_hook(self.payload(response, "mcp__demo__query"))
        updated = result["hookSpecificOutput"]["updatedToolOutput"]
        self.assertIsInstance(updated, list)
        self.assertEqual(updated[-1], image)
        self.assertIn("OMITTED", updated[0]["text"])
        full_path = Path(updated[0]["text"].split("full_output=", 1)[1].splitlines()[0])
        self.assertEqual(json.loads(full_path.read_text(encoding="utf-8")), response)

    def test_structured_content_is_included(self):
        response = {"content": [{"type": "text", "text": "summary"}], "structuredContent": {"rows": ["x" * 5000]}}
        result, _, _ = self.run_hook(self.payload(response, "mcp__demo__query"))
        updated = result["hookSpecificOutput"]["updatedToolOutput"]
        self.assertIsInstance(updated, str)
        self.assertIn("structuredContent", updated)
        self.assertIn("OMITTED", updated)

    def test_excluded_tool_is_unchanged(self):
        result, _, _ = self.run_hook(self.payload("x" * 5000, "Skill"))
        self.assertIsNone(result)

    def test_plugin_can_be_disabled(self):
        result, _, _ = self.run_hook(self.payload("x" * 5000), {"enabled": False})
        self.assertIsNone(result)

    def test_invalid_json_fails_open(self):
        result, completed, _ = self.run_hook({}, raw_input="{not-json")
        self.assertIsNone(result)
        self.assertIn("tool-output-trimmer:", completed.stderr)

    def test_kimi_tool_output_reads_full_result_from_task_log(self):
        original = "task-start\n" + "ordinary line\n" * 300 + "task-end"
        preview = "".join(original.splitlines(True)[:5])
        payload = self.payload(preview)
        payload["tool_output"] = payload.pop("tool_response")
        result, _, _ = self.run_hook(payload, task_output=original)
        updated = result["hookSpecificOutput"]["updatedToolOutput"]
        self.assertIn("task-start", updated)
        self.assertIn("task-end", updated)
        full_path = Path(updated.split("full_output=", 1)[1].splitlines()[0])
        self.assertEqual(full_path.read_text(encoding="utf-8"), original)

    def test_kimi_tool_output_reads_full_result_from_session_wire(self):
        original = "wire-start\n" + "ordinary line\n" * 300 + "wire-end"
        payload = self.payload("preview only")
        payload["tool_output"] = payload.pop("tool_response")
        payload["tool_call_id"] = "tool-test"
        result, _, _ = self.run_hook(payload, wire_output=original)
        updated = result["hookSpecificOutput"]["updatedToolOutput"]
        self.assertIn("wire-start", updated)
        self.assertIn("wire-end", updated)
        full_path = Path(updated.split("full_output=", 1)[1].splitlines()[0])
        self.assertEqual(full_path.read_text(encoding="utf-8"), original)

    def test_missing_tool_response_is_unchanged(self):
        result, completed, _ = self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "Bash"})
        self.assertIsNone(result)
        self.assertEqual(completed.stderr, "")


if __name__ == "__main__":
    unittest.main()
