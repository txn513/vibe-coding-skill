#!/usr/bin/env python3
"""G-14：`$var` 紧跟非 ASCII 字符 → bash 吃掉多字节首字节 → 非法 UTF-8。

实测（bash 3.2.57，macOS 自带）：
    x=OK; printf '%s\\n' "$x（说明）"   → 输出 `274 210 说`（非法 UTF-8）
    set -u 时                            → `bash: x?: unbound variable`
    x=OK; printf '%s\\n' "${x}（说明）" → `OK（说明）` ✅

真实代价：脚本 echo 产生非法 UTF-8 → 下游解码抛异常（evidence 录制失败 →
verify 记成 failed → 评审判证据假绿），错误信息离现场很远。
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import check_shell_var_brace as g14  # noqa: E402


class ShellVarBraceTests(unittest.TestCase):
    def _scan(self, text: str) -> list[tuple[int, str]]:
        return [(n, name) for n, name, _line in g14.scan_text(text)]

    # ── 必须检出 ─────────────────────────────────────
    def test_fullwidth_paren_after_name(self) -> None:
        self.assertEqual([(1, "x")], self._scan('echo "$x（说明）"'))

    def test_other_non_ascii_after_name(self) -> None:
        # 不限于括号：任何非 ASCII 都会触发（吃字节与字符类别无关）
        for text in ('echo "$msg中文"', 'echo "$n，结束"', 'echo "$v。"'):
            self.assertEqual(1, len(self._scan(text)), text)

    def test_multiple_hits_on_different_lines(self) -> None:
        hits = self._scan('echo "$a（一）"\necho ok\necho "$b（二）"')
        self.assertEqual([(1, "a"), (3, "b")], hits)

    # ── 不能误报 ─────────────────────────────────────
    def test_braced_form_is_clean(self) -> None:
        self.assertEqual([], self._scan('echo "${x}（说明）"'))

    def test_positional_and_special_params_are_clean(self) -> None:
        """`$1` `$?` `$@` `$$` 是单字符参数，不会吃字节。"""
        for text in ('echo "$1（a）"', 'echo "$?（b）"', 'echo "$@（c）"', 'echo "$$（d）"'):
            self.assertEqual([], self._scan(text), text)

    def test_single_quoted_is_literal(self) -> None:
        self.assertEqual([], self._scan("echo '$x（不展开）'"))

    def test_escaped_dollar_is_literal(self) -> None:
        self.assertEqual([], self._scan('echo "\\$x（字面）"'))

    def test_comment_line_is_skipped(self) -> None:
        self.assertEqual([], self._scan('# echo "$x（注释）"'))

    def test_ascii_after_name_is_clean(self) -> None:
        self.assertEqual([], self._scan('echo "$x: ok"'))

    # ── 端到端（真实 bash 行为对照）────────────────────
    def test_matches_real_bash_behaviour(self) -> None:
        """检出的写法在真 bash 里确实出错，花括号写法确实正常。"""
        good = subprocess.run(
            '/bin/bash -c \'x=OK; printf "%s\\n" "${x}（说明）"\'',
            shell=True, capture_output=True,
        )
        self.assertEqual(b"OK", good.stdout[:2], "花括号写法应当正常输出")

        broken = subprocess.run(
            '/bin/bash -c \'x=OK; printf "%s\\n" "$x（说明）"\'',
            shell=True, capture_output=True,
        ).stdout
        self.assertNotEqual(b"OK", broken[:2], "未加花括号应当被吃掉")

    def test_broken_form_is_invalid_utf8(self) -> None:
        out = subprocess.run(
            '/bin/bash -c \'x=OK; printf "%s\\n" "$x（说明）"\'',
            shell=True, capture_output=True,
        ).stdout
        with self.assertRaises(UnicodeDecodeError):
            out.decode("utf-8")

    # ── 只扫 shell 脚本 ──────────────────────────────
    def test_non_shell_suffix_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / "a.py"
            py.write_text('s = "$x（ok）"\n', encoding="utf-8")
            self.assertEqual([], g14.scan_files([str(py)]))

    def test_shell_file_is_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sh = Path(tmp) / "a.sh"
            sh.write_text('echo "$x（坏）"\n', encoding="utf-8")
            self.assertEqual(1, len(g14.scan_files([str(sh)])))


if __name__ == "__main__":
    unittest.main()


class RatchetTests(unittest.TestCase):
    """棘轮：只拦本次新增行，历史写法不逼人返工。

    实测背景：一个真实项目 138 个 .sh 里已有 72 处这种写法、散在 32 个文件。
    全量阻塞会让「改一行注释」也变成「先重写整个文件」。
    """

    def test_added_lines_are_detected_and_old_ones_are_not(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "-C", tmp, "init", "-q"], check=True)
            subprocess.run(["git", "-C", tmp, "config", "user.email", "t@e"], check=True)
            subprocess.run(["git", "-C", tmp, "config", "user.name", "t"], check=True)
            sh = root / "a.sh"
            sh.write_text('echo "$old（历史）"\n', encoding="utf-8")   # 第 1 行：历史
            subprocess.run(["git", "-C", tmp, "add", "-A"], check=True)
            subprocess.run(
                ["git", "-C", tmp, "commit", "-qm", "base", "--no-verify"], check=True
            )
            sh.write_text(
                'echo "$old（历史）"\necho "$new（新增）"\n', encoding="utf-8"
            )
            subprocess.run(["git", "-C", tmp, "add", "-A"], check=True)

            added = g14.added_lines_in_diff(tmp)
            hits = g14.scan_files([str(sh)], only_lines={str(sh): added.get("a.sh", set())})
            self.assertEqual(1, len(hits), f"应只报新增行，实际 {hits}")
            self.assertEqual(2, hits[0][1])
            self.assertEqual("new", hits[0][2])
