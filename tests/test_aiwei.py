import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "aiwei" / "scripts" / "aiwei.py"
sys.path.insert(0, str(SCRIPT.parent))

import aiwei  # noqa: E402


def rule_ids(text, **kwargs):
    return {f.rule.id for f in aiwei.check_text(text, **kwargs).findings}


class RuleExamples(unittest.TestCase):
    def test_rules_are_well_formed(self):
        ids = [rule.id for rule in aiwei.RULES]
        self.assertEqual(len(ids), len(set(ids)))
        for rule in aiwei.RULES:
            with self.subTest(rule=rule.id):
                self.assertIn(rule.category, aiwei.CATEGORIES)
                self.assertIn(rule.weight, (1, 2, 3))
                self.assertTrue(rule.examples)
                self.assertTrue(rule.counter)
                self.assertFalse(rule.message.endswith("。"))
                self.assertFalse(rule.suggestion.endswith("。"))

    def test_examples_are_flagged(self):
        for rule in aiwei.RULES:
            for example in rule.examples:
                with self.subTest(rule=rule.id, example=example):
                    self.assertIn(rule.id, rule_ids(example))

    def test_counter_examples_are_not_flagged(self):
        for rule in aiwei.RULES:
            for example in rule.counter:
                with self.subTest(rule=rule.id, example=example):
                    self.assertNotIn(rule.id, rule_ids(example))


class Markdown(unittest.TestCase):
    def test_code_and_links_are_ignored(self):
        text = (
            "```text\n值得注意的是\n```\n"
            "用 `值得注意的是` 举例，见 [说明](https://example.com/至关重要)。\n"
            "<span title=\"至关重要\">正文</span>\n"
        )
        self.assertEqual(aiwei.check_text(text).findings, [])

    def test_front_matter_is_ignored(self):
        text = "---\ntitle: 值得注意的是\n---\n正文。\n"
        self.assertEqual(aiwei.check_text(text).findings, [])

    def test_unclosed_fence_hides_the_rest(self):
        self.assertEqual(aiwei.check_text("```\n值得注意的是\n").findings, [])

    def test_positions_survive_masking(self):
        text = "```\ncode\n```\n\n第二段。值得注意的是，这里。"
        finding = aiwei.check_text(text).findings[0]
        self.assertEqual((finding.line, finding.column), (5, 5))
        self.assertEqual(finding.text, "值得注意的是")

    def test_windows_line_endings(self):
        finding = aiwei.check_text("第一行\r\n值得注意的是\r\n").findings[0]
        self.assertEqual((finding.line, finding.column), (2, 1))


class Directives(unittest.TestCase):
    def test_disable_next_line(self):
        text = "<!-- aiwei-disable-next-line -->\n值得注意的是，甲。\n值得注意的是，乙。"
        lines = [f.line for f in aiwei.check_text(text).findings]
        self.assertEqual(lines, [3])

    def test_disable_line(self):
        text = "值得注意的是，甲。<!-- aiwei-disable-line filler-notable -->"
        self.assertEqual(aiwei.check_text(text).findings, [])

    def test_disable_region_by_category(self):
        text = (
            "<!-- aiwei-disable filler -->\n值得注意的是，甲。\n赋能业务。\n<!-- aiwei-enable -->\n"
            "值得注意的是，乙。"
        )
        found = [(f.line, f.rule.id) for f in aiwei.check_text(text).findings]
        self.assertEqual(found, [(3, "jargon"), (5, "filler-notable")])

    def test_directives_inside_code_are_ignored(self):
        text = "用 `<!-- aiwei-disable -->` 关闭检查。\n```\n<!-- aiwei-disable -->\n```\n值得注意的是，甲。"
        self.assertEqual(rule_ids(text), {"filler-notable"})

    def test_disable_argument(self):
        self.assertEqual(rule_ids("值得注意的是，赋能业务。", disable={"filler"}), {"jargon"})


class Scoring(unittest.TestCase):
    def test_empty_text(self):
        report = aiwei.check_text("")
        self.assertEqual((report.score, report.level, report.findings), (0, "清爽", []))

    def test_only_excess_density_hits_are_reported(self):
        findings = aiwei.check_text("甲——乙——丙——丁。").findings
        self.assertEqual(len(findings), 2)
        self.assertEqual(findings[0].note, "全文 3 次，建议不超过 1 次")

    def test_examples_are_ranked(self):
        ai = aiwei.check_text((ROOT / "examples" / "ai.md").read_text(encoding="utf-8"))
        human = aiwei.check_text((ROOT / "examples" / "human.md").read_text(encoding="utf-8"))
        self.assertGreaterEqual(ai.score, 60)
        self.assertLess(human.score, 20)

    def test_score_is_bounded(self):
        report = aiwei.check_text("值得注意的是，至关重要。" * 200)
        self.assertLessEqual(report.score, 100)
        self.assertEqual(report.level, "浓重")


class CommandLine(unittest.TestCase):
    def run_cli(self, *args, stdin=None):
        env = dict(os.environ)
        env.pop("PYTHONIOENCODING", None)
        result = subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(ROOT),
            env=env,
        )
        return result.returncode, result.stdout.decode("utf-8"), result.stderr.decode("utf-8")

    def test_text_output(self):
        code, out, _ = self.run_cli("examples/ai.md")
        self.assertEqual(code, 0)
        self.assertIn("examples/ai.md  AI 味", out)
        self.assertIn("[opening-era] 「在当今软件快速迭代的时代」", out)

    def test_json_output(self):
        code, out, _ = self.run_cli("examples/ai.md", "examples/human.md", "--format", "json")
        self.assertEqual(code, 0)
        files = json.loads(out)["files"]
        self.assertEqual([f["path"] for f in files], ["examples/ai.md", "examples/human.md"])
        self.assertEqual(files[1]["findings"], [])
        self.assertEqual(files[0]["findings"][0]["rule"], "opening-era")

    def test_fail_above(self):
        self.assertEqual(self.run_cli("examples/ai.md", "--fail-above", "50")[0], 1)
        self.assertEqual(self.run_cli("examples/human.md", "--fail-above", "50")[0], 0)

    def test_github_annotations(self):
        code, out, _ = self.run_cli("examples/ai.md", "--format", "github")
        self.assertEqual(code, 0)
        first = out.splitlines()[0]
        self.assertTrue(first.startswith("::warning file=examples/ai.md,line=3,col=1,title=aiwei opening-era::"))
        self.assertIn("::notice file=examples/ai.md,title=aiwei::AI 味", out)

    def test_stdin(self):
        code, out, _ = self.run_cli("-", "--format", "json", stdin="值得注意的是，这样。".encode("utf-8"))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["files"][0]["findings"][0]["rule"], "filler-notable")

    def test_directory_scan(self):
        code, out, _ = self.run_cli("examples", "--format", "json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["files"]), 2)

    def test_errors(self):
        code, _, err = self.run_cli("no-such-file.md")
        self.assertEqual(code, 2)
        self.assertIn("找不到文件或目录", err)
        self.assertEqual(self.run_cli("examples/ai.md", "--disable", "no-such-rule")[0], 2)
        self.assertEqual(self.run_cli("examples/ai.md", "--fail-above", "101")[0], 2)
        self.assertEqual(self.run_cli()[0], 2)

    def test_list_rules(self):
        code, out, _ = self.run_cli("--list-rules", "--format", "json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), len(aiwei.RULES))
        code, out, _ = self.run_cli("--list-rules")
        self.assertEqual(code, 0)
        self.assertIn("opening-era", out)


if __name__ == "__main__":
    unittest.main()
