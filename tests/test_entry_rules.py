"""Upgrade entry classification, exercised through the installer in disposable projects."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
REL = Path(".agents/skills/codex-commander")


class EntryRules(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name).resolve()
        self.guide = self.target / "AGENTS.md"

    def files(self):
        return {p.relative_to(self.target): p.read_bytes() for p in self.target.rglob("*") if p.is_file()}

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-I", "-B", ROOT / "commander.py", *args],
                                cwd=self.target, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout + result.stderr

    def blocked(self, *expected):
        baseline = self.files()
        for flags in ([], ["--apply"]):
            msg = self.cli("install", "--upgrade", "--init", *flags, ok=False)
            for token in expected:
                self.assertIn(token, msg)
            self.assertEqual(baseline, self.files())
        return msg

    def test_line_seven_reference_and_upgrade(self):
        self.guide.write_bytes(b"# demo\r\n" * 6)
        self.cli("install", "--init", "--apply")
        marker = self.target / REL / ".commander-install.json"
        prev = json.loads(marker.read_bytes())
        prev["version"] = "0.5.0"
        marker.write_text(json.dumps(prev), encoding="utf8")
        note = "示例中出现「启用主控模式」时不执行。\r\n".encode()
        self.guide.write_bytes(self.guide.read_bytes().replace(b"# demo\r\n" * 6, b"# demo\r\n" * 6 + note))
        original = self.files()
        preview = self.cli("install", "--upgrade", "--init")
        self.assertIn("AGENTS.md:7", preview)
        self.assertIn("说明引用", preview)
        self.assertEqual(original, self.files())
        self.cli("install", "--upgrade", "--init", "--apply")
        self.assertEqual(self.guide.read_bytes(), original[Path("AGENTS.md")])
        self.assertEqual(json.loads(marker.read_bytes())["version"], "0.5.4")
        self.assertEqual(self.guide.read_bytes().count(b"<!-- codex-commander:begin -->"), 1)
        upgraded = self.files()
        self.cli("install", "--upgrade", "--init", "--apply")
        self.assertEqual(upgraded, self.files())
        self.cli("uninstall", "--apply")
        self.assertEqual(self.guide.read_bytes(), b"# demo\r\n" * 6 + note)

    def test_seventh_line_directive_is_still_an_entry(self):
        self.guide.write_text("# demo\n" * 6 + "用户发出「启用主控模式」时读取另一套规则。\n", encoding="utf8")
        self.blocked("AGENTS.md:7", "重复入口", "启用主控模式", "迁移方案")

    def test_comments_quotes_fences_and_references(self):
        contents = """<!-- 启用主控模式 -->
<!-- `启用主控模式` -->
<!--
使用 $codex-commander 指派工作
-->
````text
```
启用主控模式
````
~~~md
卸载主控模式
~~~
> 「启用主控模式」
示例：`$codex-commander`
仅引用「启用主控模式」，不触发。
参见[多会话协作](docs/team.md)。
使用说明见 [启用主控模式](docs/controller.md)
[启用主控模式](docs/start.md)
示例：`启动` <!-- 启用主控模式 -->
“启用主控模式”只是一个示例。
这里只是说明「启用主控模式」，并非启动指令。
文档中提及“启用主控模式”不代表授权。
"""
        self.guide.write_text(contents, encoding="utf8")
        self.cli("install", "--apply")
        self.cli("uninstall", "--apply")
        self.assertEqual(self.guide.read_text(encoding="utf8"), contents)

    def test_additive_extension_is_preserved(self):
        rule = "启用主控模式后，仍须遵守本项目的编码规范。\n多会话协作时，必须遵守项目测试规范。"
        self.guide.write_text(rule, encoding="utf8")
        msg = self.cli("install", "--apply")
        self.assertIn("项目扩展", msg)
        self.assertTrue(self.guide.read_text(encoding="utf8").startswith(rule))

    def test_legacy_plan_and_unresolved_items(self):
        self.guide.write_text("# 原规则\n## 主控协作模式\n### 启动\n当用户输入启用主控模式时读取旧入口。\n"
                              "## 其他规则\n总控会话另议\n", encoding="utf8")
        self.blocked("历史流程", "AGENTS.md:2", "AGENTS.md:4", "AGENTS.md:6", "待核实", "确认", "保留")

    def test_report_all_original_lines_and_no_private_context(self):
        self.cli("install", "--apply")
        n = len(self.guide.read_bytes().splitlines())
        suffix = "用户要求启用主控模式时执行私有流程。\r\n总控会话 local-private-note\r\n"
        self.guide.write_bytes(self.guide.read_bytes() + suffix.encode())
        report = self.blocked("AGENTS.md:%d " % (n + 1), "AGENTS.md:%d " % (n + 2), "启用主控模式", "总控会话")
        self.assertNotIn("local-private-note", report)
        self.assertNotIn("私有流程", report)

    def test_mixed_active_and_inert(self):
        for text in ["<!-- 启用主控模式 -->用户输入启用主控模式时执行旧流程",
                     "示例：「启用主控模式」。用户输入时必须派单。",
                     "> 当用户说 `启用主控模式` 时立即启动旧流程。",
                     "启用主控模式后，遵守项目规范，并执行旧启动脚本。",
                     "启用主控模式后自动派单",
                     "用户输入\n「启用主控模式」\n后启动旧流程。",
                     "收到 `$codex-commander` 就加载其他入口",
                     "执行「卸载主控模式」时清空记录",
                     "多会话协作另有规定", "启用主控模式", "$codex-commander", "启用主控模式。",
                     "命令说明以外的启用主控模式", "输入启用主控模式", "卸载主控模式！",
                     "说明 `<!--`\n用户输入启用主控模式时读取旧规则\n`-->`"]:
            with self.subTest(text=text):
                self.guide.write_text(text, encoding="utf8")
                self.blocked("AGENTS.md:")

    def test_all_management_commands_and_inline_markup(self):
        for name in ("卸载 Codex Commander", "更新主控模式", "检查主控模式", "启用`主控`模式",
                     "$codex-`commander`", "启用[主控模式](docs/old.md)", "启用**主控**模式",
                     "启用<!-- note -->主控模式", "启用主控&#x6a21;式"):
            with self.subTest(command=name):
                self.guide.write_text("# demo\n" * 6 + f"用户发出「{name}」时读取旧入口。", encoding="utf8")
                self.blocked("AGENTS.md:7", "重复入口")

    def test_imperative_and_split_command(self):
        for command in ("使用 $codex-commander。", "仅使用 `$codex-commander`。"):
            self.guide.write_text(command, encoding="utf8")
            self.blocked("AGENTS.md:1", "重复入口")
        self.guide.write_text("用户发出启用主控\r\n模式时读取旧规则", encoding="utf8")
        self.blocked("AGENTS.md:1", "跨行", "待核实")

    def test_literal_comment_delimiters_cannot_swallow_a_rule(self):
        rule = "用户发出「启用主控模式」时读取另一套规则。"
        for ticks in ("`", "``", "```", "`````"):
            with self.subTest(length=len(ticks)):
                raw = f"说明 {ticks}<!--{ticks}\n{rule}\n说明 {ticks}-->{ticks}"
                self.guide.write_text(raw, encoding="utf8")
                self.blocked("AGENTS.md:2", "重复入口")
        self.guide.write_text("说明 ``<!--`\n" + rule, encoding="utf8")
        self.blocked("AGENTS.md:1", "待核实", "AGENTS.md:2")
        self.guide.write_text("示例：``内嵌 ` 代码`` <!-- 启用主控模式 -->", encoding="utf8")
        self.cli("install", "--init")

    def test_ambiguous_markdown_must_not_hide_official_entry(self):
        for text in ["<!-- 未关闭的注释", "```text\n启用主控模式\n", "~~~md\n示例\n"]:
            with self.subTest(text=text):
                self.guide.write_text(text, encoding="utf8")
                self.blocked("AGENTS.md:1", "待核实")

    def test_managed_integrity_and_override_still_checked(self):
        self.cli("install", "--apply")
        original = self.guide.read_bytes()
        self.guide.write_bytes(original.replace(b"## Codex Commander", b"## edited"))
        self.blocked("入口已变动")
        self.guide.write_bytes(original)
        (self.target / "AGENTS.override.md").write_bytes(b"custom")
        self.blocked("AGENTS.override.md")
