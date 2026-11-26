"""A2 回归：review 材料包的 diff 不得被粗暴截断。

## 事故（2026-11-26 实测复现）

`generate_review._git_diff()` 返回 `out[:15000] + "... (truncated)"`：
- 实测 56000 字符的 diff → 只留 15016（丢了 73%）
- **reviewer 看不到后面的变更** → 漏审
- 而材料包头部的 Snapshot 仍是完整的 → 看起来「材料齐全」

修法：按文件分块，每块超限时保留头尾并标注省略字符数，末尾附索引列出被裁剪的文件。

## 为什么这条测试有牙（R-D-89e 四道门）

把 `_truncate_diff_by_file` 改回 `out[:15000] + "(truncated)"`：
- `test_no_brutal_truncation` 会红（出现 "(truncated)"）
- `test_all_files_present` 会红（file2.py 消失）
- `test_has_index` 会红（无索引段）
"""
import pathlib
import sys

import pytest

# 相对于本测试文件定位 scripts/ —— 不用绝对路径。
# 为什么（R-D-89e 第 2 道门）：绝对路径会让「拷到临时副本里跑变异」时
# 仍然 import 真实文件 → 反向探针永远不变红（假绿）。
_HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "scripts"))

import generate_review as g  # noqa: E402


def _make_diff(n_files: int = 3, lines_per_file: int = 300) -> str:
    parts = []
    for i in range(n_files):
        name = f"file{i}.py"
        body = "\n".join(f"+line_{j} = '{'x' * 40}'" for j in range(lines_per_file))
        parts.append(
            f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n{body}"
        )
    return "\n".join(parts)


def test_short_diff_unchanged():
    """小 diff 原样返回（不该有任何标注）。"""
    small = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n+one line"
    assert g._truncate_diff_by_file(small) == small


def test_no_brutal_truncation():
    """大 diff 不得出现旧实现的粗暴截断标记。"""
    out = g._truncate_diff_by_file(_make_diff())
    assert "(truncated)" not in out, "旧实现的粗暴截断回来了"


def test_all_files_present():
    """总量未超 _TOTAL_LIMIT 时，每个文件的块都必须还在。"""
    out = g._truncate_diff_by_file(_make_diff(n_files=3, lines_per_file=300))
    for i in range(3):
        assert f"b/file{i}.py" in out, f"file{i}.py 的块丢了"


def test_has_index():
    """必须附索引段，让 reviewer 知道覆盖范围。"""
    out = g._truncate_diff_by_file(_make_diff())
    assert "## diff 索引" in out
    assert "个文件块" in out


def test_marks_omitted_chars():
    """单块超限时必须标注省略了多少字符（否则 reviewer 以为看全了）。"""
    out = g._truncate_diff_by_file(_make_diff(n_files=1, lines_per_file=300))
    assert "省略" in out
    assert "看全文" in out


def test_total_limit_lists_cut_files():
    """总量超限时，被裁掉的文件必须在索引里**显式列出**（不能静默丢）。"""
    big = _make_diff(n_files=30, lines_per_file=300)
    out = g._truncate_diff_by_file(big)
    assert "未包含" in out, "被裁剪的文件没有显式提示"
    assert "git diff HEAD --" in out, "没给查看全文的命令"


def test_old_implementation_would_fail():
    """证明这条测试有牙：旧实现（out[:15000]）会让上面几条变红。"""
    big = _make_diff()
    old_style = big[:15000] + ("\n... (truncated)" if len(big) > 15000 else "")
    assert "(truncated)" in old_style
    assert "b/file2.py" not in old_style, "旧实现居然没丢 file2.py —— 测试数据不够大"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
