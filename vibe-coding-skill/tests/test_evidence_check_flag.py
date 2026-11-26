"""A1 回归：`vibe evidence --check` 必须给出可操作诊断。

## 事故（2026-10-21 提案，2026-11-26 复核）

`advance review` 只报「需要当前规格版本的 verify 证据」，不说哪边摘要对不上。
提案建议 1（打印两边值）已在 `set_status.py::_evidence_gap_reasons` 实施，
但**建议 3 缺失**：没有「录完立刻验」的手段 → agent 只能靠再跑一次 advance 试错。

## 修法

`vibe evidence <project> <spec> <phase> <result> --check` → 只校验，不写文件。

## 为什么这条测试有牙

把 `_check_evidence_digest` 改成恒返回 0：
- `test_missing_evidence_returns_nonzero` 会红
- `test_digest_mismatch_returns_nonzero` 会红
"""
import pathlib
import sys

import pytest

_HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "scripts"))

import record_evidence as re_mod  # noqa: E402


def _mk_project(tmp_path: pathlib.Path, spec_body: str = "正文内容") -> pathlib.Path:
    root = tmp_path / "proj"
    (root / ".agents/specs").mkdir(parents=True)
    (root / ".agents/evidence/test-spec").mkdir(parents=True)
    (root / ".agents/specs/test-spec.md").write_text(
        "# test-spec\n\n> 状态: in-progress | 创建: 2026-11-26 UTC\n"
        "> 类型: feature\n> 风险: low\n\n## 意图\n\n" + spec_body + "\n",
        encoding="utf-8",
    )
    return root


def _write_evidence(root: pathlib.Path, digest: str, phase: str = "verify") -> None:
    (root / f".agents/evidence/test-spec/{phase}.md").write_text(
        f"# verify\n\n> 规格: test-spec | 规格摘要: {digest}\n\n## 结果\n\npassed\n",
        encoding="utf-8",
    )


def test_missing_evidence_returns_nonzero(tmp_path):
    """证据文件不存在 → 非 0 + 提示现有证据。"""
    root = _mk_project(tmp_path)
    rc = re_mod._check_evidence_digest(str(root), "test-spec", "verify")
    assert rc != 0


def test_matching_digest_returns_zero(tmp_path):
    """摘要匹配 → 0。"""
    root = _mk_project(tmp_path)
    spec = (root / ".agents/specs/test-spec.md").read_text(encoding="utf-8")
    digest = re_mod.spec_digest(spec)
    _write_evidence(root, digest)
    rc = re_mod._check_evidence_digest(str(root), "test-spec", "verify")
    assert rc == 0


def test_digest_mismatch_returns_nonzero(tmp_path):
    """摘要不匹配 → 非 0（这是本 bug 的核心场景）。"""
    root = _mk_project(tmp_path)
    _write_evidence(root, "0" * 16)  # 故意错的 digest
    rc = re_mod._check_evidence_digest(str(root), "test-spec", "verify")
    assert rc != 0


def test_spec_body_change_invalidates(tmp_path):
    """spec 正文改了 → 旧 digest 失效 → 非 0（复现真实触发路径）。"""
    root = _mk_project(tmp_path)
    spec = (root / ".agents/specs/test-spec.md").read_text(encoding="utf-8")
    _write_evidence(root, re_mod.spec_digest(spec))

    # 改正文
    (root / ".agents/specs/test-spec.md").write_text(
        spec.replace("正文内容", "正文改过了"), encoding="utf-8"
    )
    rc = re_mod._check_evidence_digest(str(root), "test-spec", "verify")
    assert rc != 0


def test_status_change_does_not_invalidate(tmp_path):
    """只改状态/更新时间 → digest 不变 → 0（不该逼人重录）。"""
    root = _mk_project(tmp_path)
    spec = (root / ".agents/specs/test-spec.md").read_text(encoding="utf-8")
    _write_evidence(root, re_mod.spec_digest(spec))

    (root / ".agents/specs/test-spec.md").write_text(
        spec.replace("状态: in-progress", "状态: review"), encoding="utf-8"
    )
    rc = re_mod._check_evidence_digest(str(root), "test-spec", "verify")
    assert rc == 0


def test_missing_spec_returns_two(tmp_path):
    """spec 不存在 → 2（区别于「证据缺失」的 1）。"""
    root = tmp_path / "proj"
    (root / ".agents/specs").mkdir(parents=True)
    rc = re_mod._check_evidence_digest(str(root), "no-such-spec", "verify")
    assert rc == 2


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
