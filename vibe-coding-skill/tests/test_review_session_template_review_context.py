#!/usr/bin/env python3
"""守护测试 —— fix-review-session-template-review-context（2026-12-01）。

## 为什么有这个测试

`vibe session-record` 的**写方**（`review_session.write_artifact`）与
`vibe record-review` 的**校验方**（`record_review._verify_session_file`）
对 `review_context` 字段的口径曾经不一致：校验方强制要求，写方不产出
→ 模板产物**必然**被拒，builder 必须手工补一行才能过。

本测试锁住两件事：
1. **写方默认产出** `> review_context: auto`（模板与校验器口径对齐）
2. **校验方仍能拒**缺该行的会话文件（防止修 D 时顺手放宽了防线）

## 为什么不用「断言模板字符串包含某字样」

那种断言是幽灵测试（Skill-R-D-73b / R-D-140 补强）：
回退实现但保留同名调用时仍会绿。本文件走**真函数**：
真写 → 真校验。反向探针（删掉模板里的 `review_context` 行）会让
`test_template_artifact_passes_b4_verification` 变红。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import record_review  # noqa: E402
import review_session  # noqa: E402

SPEC = "demo-spec-for-review-context"


def _project() -> str:
    root = tempfile.mkdtemp(prefix="review-ctx-")
    os.makedirs(os.path.join(root, ".agents", "specs"), exist_ok=True)
    os.makedirs(os.path.join(root, ".agents", "reviews"), exist_ok=True)
    Path(root, ".agents", "specs", f"{SPEC}.md").write_text(
        f"# {SPEC}\n", encoding="utf-8")
    return root


def _review_file(root: str, name: str = "review-demo-spec-code-r1.md") -> str:
    path = os.path.join(root, ".agents", "reviews", name)
    Path(path).write_text(
        "# review\n> Reviewer: pi-agent-independent-session\n", encoding="utf-8")
    return path


class TemplateReviewContextTests(unittest.TestCase):
    """AC1 / AC2 / AC3 / AC4 / AC5."""

    def setUp(self) -> None:
        self.root = _project()
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))

    # ── AC1 ────────────────────────────────────────────────────────────
    def test_template_has_review_context_line(self) -> None:
        """AC1: 产物含行首锚定的 `> review_context: auto`。"""
        path = review_session.write_artifact(
            self.root, SPEC, "VERDICT: APPROVED\nno blocking",
            command="pi --print --no-session", model="demo-model")
        content = Path(path).read_text(encoding="utf-8")
        lines = content.splitlines()
        self.assertEqual(
            sum(1 for line in lines if line.strip() == "> review_context: auto"),
            1,
            f"应有且仅有 1 行 `> review_context: auto`，实际产物字段："
            f"{[l for l in lines if l.startswith('> ')]}",
        )

    # ── AC2（真行为）──────────────────────────────────────────────────
    def test_template_artifact_passes_b4_verification(self) -> None:
        """AC2: 模板产物不做任何手工编辑，直接进 B4 校验 → 不抛 ValueError。"""
        path = review_session.write_artifact(
            self.root, SPEC, "VERDICT: APPROVED\nno blocking",
            command="pi --print --no-session", model="demo-model")
        review_file = _review_file(self.root)
        # 不抛 = 通过；用 assertRaises 的反面写法，显式捕获意外异常
        try:
            record_review._verify_session_file(path, review_file)
        except ValueError as exc:  # pragma: no cover - 失败路径会走到
            self.fail(f"模板产物应通过 B4 校验，却被拒：{exc}")

    # ── AC3 ────────────────────────────────────────────────────────────
    def test_other_fields_preserved(self) -> None:
        """AC3: 其余 7 个 `>` 字段一个不少，digest 可独立重算。"""
        raw = "VERDICT: APPROVED\nchecked api.py:42"
        path = review_session.write_artifact(
            self.root, SPEC, raw, command="pi --print --no-session",
            model="demo-model", source_name="out.txt")
        content = Path(path).read_text(encoding="utf-8")
        for field in ("spec", "recorded_at", "verdict", "command", "model",
                      "output_sha256_12", "source_file"):
            count = sum(1 for line in content.splitlines()
                        if line.startswith(f"> {field}:"))
            self.assertEqual(count, 1, f"字段 `> {field}:` 应恰好出现 1 次，实际 {count}")
        expected = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        self.assertIn(f"> output_sha256_12: {expected}", content)

    # ── AC4（反向探针）───────────────────────────────────────────────
    def test_b4_still_rejects_artifact_without_review_context(self) -> None:
        """AC4: 删掉 `review_context` 行的产物 → 校验必须抛 ValueError。

        这是「修 D 时不放宽防线」的守护，不能省。
        """
        path = review_session.write_artifact(
            self.root, SPEC, "VERDICT: APPROVED\nno blocking",
            command="pi --print --no-session", model="demo-model")
        stripped = "\n".join(
            line for line in Path(path).read_text(encoding="utf-8").splitlines()
            if not line.startswith("> review_context:")
        ) + "\n"
        tampered = path + ".tampered"
        Path(tampered).write_text(stripped, encoding="utf-8")
        review_file = _review_file(self.root)
        with self.assertRaises(ValueError) as ctx:
            record_review._verify_session_file(tampered, review_file)
        self.assertIn("B4 provenance", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
