"""feat-goal-anchor: 目标归属门禁（AC1~AC7, AC14）。

八例：
1. 无 .agents/goals/ → 零 finding（opt-in 向后兼容 / 反向探针基线）
2. 缺 `> 目标归属:` → goal-owner-missing
3. 声明 goal 但文件不存在 → goal-missing
4. goal 存在但成员表没有它 → goal-member-missing
5. `单 spec` → 放行（且不被 field() 截断成「单」）
6. 双向一致 → 放行
7. doctor_project.py 与 tidy.py 的 known_dirs 集合相等且含 goals
8. 声明指向归档 goal（archive/ 目录 / 状态行 archived 两种形态）→ goal-archived
"""

import re
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))

import set_status  # noqa: E402
import workflow_state  # noqa: E402


def _mk(tmp_path: Path, members: list[str], *, status: str = "active", archived_moved: bool = False) -> Path:
    """建 .agents/goals/<id>.md（或 archive/<id>.md）。返回 goal id。"""
    goals = tmp_path / ".agents" / "goals"
    goals.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"- {m}" for m in members)
    text = (
        f"# goal: g1\n\n> 状态: {status}\n> 目标: 测试用目标\n\n"
        f"## 规格集合\n\n{body}\n\n## 备注\n\n- 无\n"
    )
    if archived_moved:
        (goals / "archive").mkdir(exist_ok=True)
        (goals / "archive" / "g1.md").write_text(text, encoding="utf-8")
    else:
        (goals / "g1.md").write_text(text, encoding="utf-8")
    return goals


def _codes(tmp_path: Path, owner: str, spec: str = "spec-a", *, with_dir: bool = True) -> list[str]:
    if with_dir:
        _mk(tmp_path, ["spec-a"])
    md = {"goal_owner": owner}
    return [f.code for f in set_status._goal_membership_findings(str(tmp_path), spec, md)]


def test_no_goals_dir_is_noop(tmp_path):
    """例 1：项目没启用 goals → 零 finding（这条一红就说明 opt-in 失效）。"""
    assert _codes(tmp_path, "", "spec-a", with_dir=False) == []


def test_missing_declaration_blocks(tmp_path):
    """例 2：有 goals 目录但 spec 没声明 → goal-owner-missing。"""
    assert _codes(tmp_path, "") == ["goal-owner-missing"]


def test_goal_file_missing(tmp_path):
    """例 3：声明了 goal 但文件不存在 → goal-missing。"""
    assert _codes(tmp_path, "ghost") == ["goal-missing"]


def test_member_missing(tmp_path):
    """例 4：goal 存在但成员表没有本 spec → goal-member-missing（双向校验方向②）。"""
    assert _codes(tmp_path, "g1", spec="spec-b") == ["goal-member-missing"]


def test_single_spec_declaration_passes(tmp_path):
    """例 5：`单 spec` 放行 —— 且必须先证 metadata 没把它截成「单」。"""
    _mk(tmp_path, ["spec-a"])
    assert workflow_state.spec_metadata("> 目标归属: 单 spec\n")["goal_owner"] == "单 spec"
    assert _codes(tmp_path, "单 spec") == []


def test_bidirectional_ok(tmp_path):
    """例 6：声明 ∩ 成员表一致 → 放行。"""
    assert _codes(tmp_path, "g1") == []


def test_archived_goal_blocks_both_forms(tmp_path):
    """例 8：归档 goal 两种形态都要拦（reviewer r2-B3：只判路径会漏状态行）。
    - 形态 A：文件已在 goals/archive/
    - 形态 B：文件还在 goals/ 但 `> 状态: archived`
    """
    _mk(tmp_path, ["spec-a"], archived_moved=True)
    md = {"goal_owner": "g1"}
    got_a = [f.code for f in set_status._goal_membership_findings(str(tmp_path), "spec-a", md)]
    assert got_a == ["goal-archived"], got_a

    tmp2 = tmp_path / "b"
    tmp2.mkdir()
    _mk(tmp2, ["spec-a"], status="archived")
    got_b = [f.code for f in set_status._goal_membership_findings(str(tmp2), "spec-a", md)]
    assert got_b == ["goal-archived"], got_b


def test_assume_opt_in_forces_check_without_dir(tmp_path):
    """例 9：dry-run-gate 语义 —— 目录不存在时强制跑，否则永远「0 个将被拦」假绿。"""
    md = {"goal_owner": ""}
    assert set_status._goal_membership_findings(str(tmp_path), "spec-a", md) == []
    forced = set_status._goal_membership_findings(str(tmp_path), "spec-a", md, assume_opt_in=True)
    assert [f.code for f in forced] == ["goal-owner-missing"]

    # 已声明「单 spec」的 spec 即使在强制模式下也放行
    ok = set_status._goal_membership_findings(
        str(tmp_path), "spec-a", {"goal_owner": "单 spec"}, assume_opt_in=True
    )
    assert ok == []


def _known_dirs(path: Path) -> set[str]:
    """从源码里抽 known_dirs 集合字面量（doctor_project 与 tidy 各一份拷贝）。"""
    text = path.read_text(encoding="utf-8")
    m = re.search(r"known_dirs\s*=\s*\{([^}]*)\}", text, re.DOTALL)
    assert m, f"{path.name}: 找不到 known_dirs 字面量"
    return set(re.findall(r'"([^"]+)"', m.group(1)))


def test_known_dirs_copies_agree():
    """例 7：两处 known_dirs 必须相等且都含 goals（否则 vibe next 与 vibe tidy 各报各的）。"""
    doctor = _known_dirs(SKILL / "scripts" / "doctor_project.py")
    tidy = _known_dirs(SKILL / "scripts" / "tidy.py")
    internal = {".vibe-review-pending", ".session-state"}
    assert "goals" in doctor
    assert "goals" in tidy
    assert (doctor - internal) == (tidy - internal)
