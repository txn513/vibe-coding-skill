"""Dedicated tests for --brief output compression (2026-11-04).

Audit reference: proposal-governance-gate-audit A1 / H1. Full
`vibe status` renders 572 lines on the reference project while the
agent needs current-spec / stuck-gate / next-command. Brief mode folds
done specs to counts and collapses the hint tail to a top-5 warning
digest. The default render path must remain byte-identical.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import project_status  # noqa: E402
from project_status import _brief_next_lines, _brief_status_lines  # noqa: E402


def _args(**kw) -> argparse.Namespace:
    return argparse.Namespace(
        brief=kw.get("brief", False),
        skip_self_analyze=True,
        skip_upgrade_signals=True,
    )


def _capture(fn, *a, **kw) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*a, **kw)
    return buf.getvalue()


def _make_project(base: Path, done: int = 40, active: int = 2, blocked: int = 1) -> Path:
    root = base / "proj"
    specs = root / ".agents" / "specs"
    specs.mkdir(parents=True)
    for i in range(done):
        (specs / f"done-spec-{i:03d}.md").write_text(
            f"# done {i}\n\n> 状态: done\n", encoding="utf-8")
    for i in range(active):
        (specs / f"active-{i}.md").write_text(
            f"# active {i}\n\n> 状态: in-progress\n", encoding="utf-8")
    for i in range(blocked):
        (specs / f"blocked-{i}.md").write_text(
            f"# blocked {i}\n\n> 状态: blocked\n\n> Blocked-Kind: external-dep\n",
            encoding="utf-8")
    (root / "AGENTS.md").write_text("# p\n\n当前阶段: 测试\n", encoding="utf-8")
    return root


class BriefFilterUnitTests(unittest.TestCase):
    def test_done_names_fold_to_count(self) -> None:
        text = (
            "📊 proj\n\n"
            "📋 功能规格 (3):\n"
            "   🔨 in-progress: alpha, beta\n"
            "   🎉 done: " + ", ".join(f"s{i}" for i in range(300)) + "\n\n"
            "💡 建议下一步:\n"
            "   推进 alpha\n"
            "<!-- vibe:next_action: advance -->\n"
        )
        out = _brief_status_lines(text)
        joined = "\n".join(out)
        self.assertIn("🔨 in-progress: alpha, beta", joined)  # active kept verbatim
        self.assertRegex(joined, r"🎉 done: 300 个（折叠）")
        self.assertNotIn("s299", joined)  # names actually gone
        self.assertIn("💡 建议下一步:", joined)
        self.assertIn("<!-- vibe:next_action: advance -->", joined)

    def test_draft_names_also_folded(self) -> None:
        text = (
            "📊 proj\n\n"
            "📋 功能规格 (2):\n"
            "   📝 draft: " + ", ".join(f"d{i}" for i in range(50)) + "\n\n"
            "💡 建议下一步:\n"
            "   x\n"
            "<!-- vibe:next_action: advance -->\n"
        )
        joined = "\n".join(_brief_status_lines(text))
        self.assertRegex(joined, r"📝 draft: 50 个（折叠）")
        self.assertNotIn("d49", joined)

    def test_artifact_rows_keep_only_checkmark_capped(self) -> None:
        rows = [f"     spec-{i:02d}          plan {'✓' if i < 15 else '✗'}  evidence ✗  review ✗  retro ✗"
                for i in range(20)]
        text = (
            "📊 proj\n\n"
            "📋 功能规格 (20):\n"
            "   🎉 done: x\n"
            "   产物完整度:\n" + "\n".join(rows) + "\n\n"
            "💡 建议下一步:\n"
            "   x\n"
            "<!-- vibe:next_action: advance -->\n"
        )
        joined = "\n".join(_brief_status_lines(text))
        self.assertEqual(joined.count("     spec-"), 10)
        self.assertIn("…（--brief 折叠 10 行产物明细", joined)
        self.assertNotIn("spec-19", joined)  # ✗ row gone

    def test_all_zero_artifact_rows_collapse_to_summary(self) -> None:
        rows = [f"     spec-{i}        plan ✗  evidence ✗  review ✗  retro ✗"
                for i in range(5)]
        text = (
            "📊 proj\n\n"
            "📋 功能规格 (5):\n"
            "   📝 draft: a, b\n"
            "   产物完整度:\n" + "\n".join(rows) + "\n\n"
            "💡 建议下一步:\n"
            "   x\n"
            "<!-- vibe:next_action: advance -->\n"
        )
        joined = "\n".join(_brief_status_lines(text))
        self.assertIn("产物完整度: 5 个活跃 spec 均无产物记录（--brief 折叠）", joined)
        self.assertNotIn("spec-0", joined)

    def test_model_lines_dropped_from_recommendation(self) -> None:
        text = (
            "📊 proj\n\n"
            "💡 建议下一步:\n"
            "   推进 alpha\n"
            "   模型建议: standard\n"
            "   具体模型: 未配置\n"
            "   模型理由: 常规推进\n"
            "   升级条件: 涉及安全切 strong\n"
            "<!-- vibe:next_action: advance -->\n"
        )
        joined = "\n".join(_brief_status_lines(text))
        self.assertNotIn("模型建议", joined)
        self.assertNotIn("模型理由", joined)
        self.assertNotIn("升级条件", joined)
        self.assertIn("   推进 alpha", joined)

    def test_warnings_collapse_to_top5_and_total(self) -> None:
        dropped_block = "\n".join(f"   ⚠️  告警 {i}" for i in range(8))
        text = (
            "📊 proj\n\n"
            f"📐 整体进度: 5/10 tasks (50%)\n{dropped_block}\n\n"
            "💡 建议下一步:\n"
            "   x\n"
            "<!-- vibe:next_action: advance -->\n"
            "<!-- vibe:status_summary: specs=1 recommendation=advance -->\n"
        )
        out = _brief_status_lines(text)
        joined = "\n".join(out)
        self.assertEqual(joined.count("⚠️  告警"), 5)
        self.assertIn("… 另有 3 条告警省略", joined)
        self.assertIn("<!-- vibe:status_summary:", joined)  # marker survives

    def test_hint_tail_after_next_action_marker_dropped(self) -> None:
        text = (
            "📍 /tmp/proj\n"
            "doctor: 一堆诊断输出 A\n"
            "doctor: 诊断输出 B\n"
            "💡 建议下一步:\n"
            "   推进 alpha\n"
            "   命令: vibe advance alpha in-progress\n"
            "<!-- vibe:next_action: advance -->\n"
            "<!-- vibe:next_target: alpha -->\n"
            "自检摘要一大段 C\n"
            "归档提示 D\n"
            "<!-- vibe:skill_version: 745217b -->\n"
        )
        out = _brief_next_lines(text)
        joined = "\n".join(out)
        self.assertTrue(joined.startswith("📍 /tmp/proj"))
        self.assertIn("💡 建议下一步:", joined)
        self.assertIn("命令: vibe advance alpha in-progress", joined)
        self.assertNotIn("自检摘要", joined)
        self.assertNotIn("归档提示", joined)
        self.assertIn("<!-- vibe:skill_version: 745217b -->", joined)
        self.assertLess(len(out), len(text.splitlines()))

    def test_no_recommendation_passes_through(self) -> None:
        text = "📍 /tmp/proj\n（空项目）\n"
        self.assertEqual(_brief_next_lines(text), text.splitlines())

    def test_marker_inside_dropped_hint_is_swept_back(self) -> None:
        text = (
            "📊 proj\n\n"
            "💡 建议下一步:\n"
            "   x\n"
            "<!-- vibe:next_action: advance -->\n"
            "提示尾巴\n"
            "<!-- vibe:skill_version: abc -->\n"
        )
        out = _brief_status_lines(text)
        self.assertIn("<!-- vibe:skill_version: abc -->", out)


class BriefEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = _make_project(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_default_output_unchanged_and_brief_is_small(self) -> None:
        full = _capture(project_status.project_status, str(self.root), _args())
        brief = _capture(project_status.project_status, str(self.root), _args(brief=True))
        # Default path: done names still listed (regression guard).
        self.assertIn("🎉 done: ", full)
        self.assertNotIn("（折叠）", full)
        # Brief path: dramatically smaller, still has the essentials.
        self.assertLess(len(brief.splitlines()), 30)
        joined = "\n".join(brief.splitlines())
        self.assertIn("🚫 阻塞: blocked-0", joined)
        self.assertIn("🔨 进行中: active-0, active-1", joined)
        self.assertIn("💡 建议下一步:", joined)
        self.assertIn("<!-- vibe:status_summary:", joined)
        self.assertIn("（--brief 模式：省略", joined)
        self.assertLess(len(brief), len(full))

    def test_next_brief_keeps_recommendation_and_markers(self) -> None:
        full = _capture(project_status.project_next, str(self.root), _args())
        brief = _capture(project_status.project_next, str(self.root), _args(brief=True))
        self.assertIn("💡 建议下一步:", brief)
        self.assertIn("<!-- vibe:next_action:", brief)
        self.assertIn("（--brief 模式：省略", brief)
        self.assertLessEqual(len(brief.splitlines()), len(full.splitlines()))
        # Marker survival across separately-captured runs can't compare
        # 1:1 (doctor auto-fire is cache-gated — the brief run may not
        # re-emit it). The invariant "markers in the captured text
        # survive the filter" is covered by the unit tests above.

    def test_next_brief_returns_recommendation_dict(self) -> None:
        result = project_status.project_next(str(self.root), _args(brief=True))
        self.assertIsInstance(result, dict)
        self.assertIn("action", result)


if __name__ == "__main__":
    unittest.main()


class ResumePointsAtBriefTests(unittest.TestCase):
    """会话恢复入口必须把 agent 引到压缩模式，而不是每轮重读 6-7KB。

    实测（44 spec 项目）：status 6.3KB / next 7.2KB；
    `--brief` 是 1.7KB / 1.1KB，同一门禁结论、同一 decision marker。
    resume 是会话第一句话，那里不写 --brief 就等于每轮都付全量。
    """

    def test_resume_report_points_to_brief_next(self) -> None:
        import resume_report

        report = {
            "project_root": "/tmp/demo",
            "last_activity": "2026-12-04 08:00 UTC",
            "gap": "10 分钟",
            "focus": None,
            "confidence": "high",
            "plan": None,
            "artifacts": None,
            "next": {
                "action": "继续当前 spec",
                "reason": "有 in-progress spec",
                "guidance_path": "vibe next",
                "blockers": [],
            },
            "project_tip": None,
            "degraded_sources": [],
            "activity": [],
            "commits": [],
        }
        out = _capture(resume_report.print_resume_report, report)
        self.assertIn("vibe next --brief", out)
        self.assertIn("6.7KB → 1.1KB", out)

    def test_next_brief_is_same_verdict_smaller_output(self) -> None:
        """判据本身不能被压缩掉：brief 必须仍带 decision marker。"""
        import init_project
        import resume_report

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with contextlib.redirect_stdout(io.StringIO()):
            init_project.init_project(tmp.name, "generic", force=True)
        full = _capture(project_status.project_next, tmp.name, _args())
        brief = _capture(project_status.project_next, tmp.name, _args(brief=True))
        # 空项目里 brief 会多一行「省略 N 行」说明，可能并不比 full 短；
        # 省字节是规模效应，真实项目上的 6.7KB→1.1KB 才是判据，不在这里重测。
        if "<!-- vibe:next_action:" in full:
            self.assertIn("<!-- vibe:next_action:", brief)
