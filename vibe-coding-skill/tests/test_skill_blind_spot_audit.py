#!/usr/bin/env python3
"""Skill 盲区常驻检测：既验「基线正确不吵」，也验「新增漂移真能抓到」。

2026-12-04 起因：做了一次六维人工枚举（VIBE-SKILL-BLIND-SPOT-AUDIT-20261204.md），
发现的问题都是「一次性看能发现、改代码又会悄悄复发」类。这里把枚举能力变成
doctor 的常驻 audit，用 ratchet 只报新增。

测试必须覆盖「检测器本身退化」——否则它变成永远输出零的摆设，
那正是它要防的那类盲区。
"""
from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import doctor_project  # noqa: E402
import init_project  # noqa: E402
import skill_blind_spot_audit as blind  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parent.parent


def _skill_copy() -> Path:
    """复制 skill 的相关部分到临时目录，供注入漂移用。"""
    tmp = Path(tempfile.mkdtemp())
    for name in ("SKILL.md",):
        shutil.copy2(SKILL_ROOT / name, tmp / name)
    for name in ("scripts", "tests", "pi-extension"):
        shutil.copytree(SKILL_ROOT / name, tmp / name)
    return tmp


class BlindSpotBaselineTests(unittest.TestCase):
    def test_current_skill_has_no_new_drift(self) -> None:
        """基线必须与当前状态一致 —— 否则 doctor 每次都报同样的旧账。"""
        self.assertEqual([], blind.collect(SKILL_ROOT))

    def test_detector_does_not_scan_itself(self) -> None:
        """检测器扫到自己是最容易漏掉的自污染。"""
        text = (SKILL_ROOT / "scripts" / "skill_blind_spot_audit.py").read_text(
            encoding="utf-8"
        )
        needle = "状态:" + chr(92) + "s*(" + chr(92) + "S+)"
        self.assertNotIn(
            needle, text,
            "检测器源码里出现了它自己要检的字面串 —— 会被计成样本",
        )


class BlindSpotDetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = _skill_copy()

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _collect(self) -> list[str]:
        return blind.collect(self._tmp)

    def test_detects_missing_script_reference(self) -> None:
        p = self._tmp / "SKILL.md"
        p.write_text(
            p.read_text(encoding="utf-8") + "\n见 scripts/ghost_probe.py 的说明。\n",
            encoding="utf-8",
        )
        found = self._collect()
        self.assertTrue(any("ghost_probe.py" in f for f in found), found)

    def test_detects_ghost_subcommand(self) -> None:
        p = self._tmp / "SKILL.md"
        p.write_text(
            p.read_text(encoding="utf-8") + "\n用 `vibe ghost-command` 完成。\n",
            encoding="utf-8",
        )
        found = self._collect()
        self.assertTrue(any("ghost-command" in f for f in found), found)

    def test_detects_new_raw_status_parser(self) -> None:
        (self._tmp / "scripts" / "zz_probe.py").write_text(
            "# probe\npattern = r\">" + chr(92) + "s*" + "状态:" + chr(92) + "s*("
            + chr(92) + "S+)\"\n",
            encoding="utf-8",
        )
        found = self._collect()
        self.assertTrue(any("状态正则" in f and "18" in f for f in found), found)

    def test_detects_new_untested_flag(self) -> None:
        # flag 名必须动态拼：若在本测试文件里写出字面量，检测器扫 tests/
        # 时会认为它「已被测试覆盖」—— 检测器被自己的测试污染。
        flag = "--" + "zz-" + "probe-flag"
        p = self._tmp / "scripts" / "vibe.py"
        p.write_text(
            p.read_text(encoding="utf-8").replace(
                "commit_cmd = sub.add_parser(",
                'commit_cmd = sub.add_parser(\n'
                '    "zz-probe",\n'
                ')\n'
                'commit_cmd.add_argument("' + flag + '", action="store_true")\n'
                '    commit_cmd = sub.add_parser(',
                1,
            ),
            encoding="utf-8",
        )
        found = self._collect()
        self.assertTrue(any("从未被测试触碰" in f for f in found), found)
        self.assertTrue(any(flag in f for f in found), found)


class FullEnumerationTests(unittest.TestCase):
    """全量模式：把手动多维度扫描的量化结论一次打全（含存量）。"""

    def test_full_mode_reports_the_same_quantities_as_manual_scan(self) -> None:
        lines = blind.collect(SKILL_ROOT, full=True)
        text = " ".join(lines)
        # 与 2026-12-04 手动六维枚举的数字逐项对齐
        self.assertIn("ENFORCE 声明 37 条", text)
        self.assertIn("无分支存量 14 条", text)
        self.assertIn("从未被任何测试触碰: 31 个", text)
        self.assertIn("自己写状态正则的脚本 17 个", text)
        self.assertIn("走 CLI 入口的", text)

    def test_full_mode_does_not_count_itself(self) -> None:
        """检测器自身的注释里含有要检的模式串，不能被计成样本。"""
        text = " ".join(blind.collect(SKILL_ROOT, full=True))
        self.assertNotIn("skill_blind_spot_audit.py(2)", text)

    def test_ratchet_mode_stays_quiet_at_baseline(self) -> None:
        self.assertEqual([], blind.collect(SKILL_ROOT, full=False))


class DoctorIntegrationTests(unittest.TestCase):
    def test_doctor_runs_skill_blind_spot_audit(self) -> None:
        """doctor 必须真的调用这项 audit —— 只写在列表里不算。"""
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                init_project.init_project(tmp, "generic", force=True)
            # 指向一个注入了漂移的 skill 副本
            fake = _skill_copy()
            self.addCleanup(lambda: shutil.rmtree(fake, ignore_errors=True))
            (fake / "SKILL.md").write_text(
                (fake / "SKILL.md").read_text(encoding="utf-8")
                + "\n见 scripts/ghost_probe.py。\n",
                encoding="utf-8",
            )
            with patch.object(doctor_project, "SKILL_DIR", str(fake)):
                result = doctor_project.doctor(tmp)
            warnings_text = " ".join(result.get("warnings", []))
            self.assertIn("[skill-audit]", warnings_text, warnings_text)


if __name__ == "__main__":
    unittest.main()
