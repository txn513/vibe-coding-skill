"""B1-a + B2 回归：减法类改动的双向守卫。

## B1-a：released 不再自动生成 changelog

实测某项目 `.agents/changelogs/` 有 1020 个文件，其中 **640 个
`unreleased-<时间戳>`**，单日最多 52 个 —— 每次 `released` 转换铸一个没人看的文件。

## B2：update-agents 曾是 100% 死命令

`update_agents.py` 找 `## 阶段强制规范（Phase Gates）` 标记，
但两个模板（`agents.md` / `agents-phase-gates.md`）**都没有这个标题**
（只在 SKILL.md 里）→ 必失败。而 `refresh_context` 用 `except: pass` 吞掉
→ `vibe context-refresh` 看起来正常，实际每次都失败，零测试覆盖。

## 为什么这些测试有牙

- `test_auto_changelog_default_off`：把默认值改回 True → 红
- `test_update_agents_forwards_to_upgrade`：把转发改回旧实现 → 红
- `test_update_agents_actually_upgrades`：让转发变成空操作 → 红（幽灵测试形态）
"""
import pathlib
import sys

import pytest

_HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "scripts"))

import generate_changelog as gc  # noqa: E402
import set_status as ss  # noqa: E402
import update_agents as ua  # noqa: E402


# ── B1-a ──────────────────────────────────────────────────────────

def test_auto_changelog_default_off():
    """默认不自动生成 changelog（止血）。"""
    import inspect
    d = inspect.signature(ss.set_status).parameters["auto_changelog"].default
    assert d is False, f"auto_changelog 默认值应为 False，实际 {d!r}"


def test_changelog_generation_guarded_by_flag():
    """生成处必须仍受 auto_changelog 条件保护（不是删掉整段）。"""
    src = (_HERE.parent / "scripts/set_status.py").read_text(encoding="utf-8")
    assert "and auto_changelog:" in src, "生成处丢了 auto_changelog 条件"


def test_generate_changelog_still_works(tmp_path):
    """逃生舱：显式调用仍能生成。"""
    (tmp_path / ".agents/specs").mkdir(parents=True)
    (tmp_path / ".agents/changelogs").mkdir(parents=True)
    (tmp_path / ".agents/specs/t.md").write_text(
        "# t\n\n> 状态: done\n> 类型: chore\n", encoding="utf-8"
    )
    before = len(list((tmp_path / ".agents/changelogs").glob("*.md")))
    gc.generate_changelog(str(tmp_path), "v1.0", force=True)
    after = len(list((tmp_path / ".agents/changelogs").glob("*.md")))
    assert after > before, "显式调用也没生成 —— 逃生舱坏了"


# ── B2 ────────────────────────────────────────────────────────────

def test_update_agents_forwards_to_upgrade():
    """update_agents 必须转发到 upgrade_agents（不再用旧模板标记逻辑）。"""
    src = (_HERE.parent / "scripts/update_agents.py").read_text(encoding="utf-8")
    # 新实现必须 import upgrade_agents 并调用
    assert "import upgrade_agents" in src
    assert "upgrade_agents.upgrade_agents(" in src


def test_update_agents_no_longer_uses_missing_marker():
    """当前生效的 update_agents 不得再依赖那个不存在的标记。"""
    src = (_HERE.parent / "scripts/update_agents.py").read_text(encoding="utf-8")
    # 拆出 update_agents 函数体（到下一个 def 为止）
    start = src.find("def update_agents(")
    assert start > 0
    nxt = src.find("\ndef ", start + 10)
    body = src[start: nxt if nxt > 0 else len(src)]
    assert "PHASE_GATES_START_MARKER" not in body, \
        "生效的 update_agents 仍在找那个模板里不存在的标记"


def test_update_agents_actually_upgrades(tmp_path):
    """转发必须真的改文件（防幽灵：转发成空操作也会「success=True」）。"""
    agents = tmp_path / "AGENTS.md"
    agents.write_text("# MyProject\n\n## 技术栈\n\n- Python\n", encoding="utf-8")
    before = agents.read_text(encoding="utf-8")

    result = ua.update_agents(str(tmp_path))
    after = agents.read_text(encoding="utf-8")

    assert result["success"] is True, result.get("message")
    assert result["updated"] is True, "过时的 AGENTS.md 应被升级"
    assert len(after) > len(before), "文件没变大 = 没真的补模板段"


def test_update_agents_idempotent(tmp_path):
    """第二次跑不该再改（幂等）。"""
    agents = tmp_path / "AGENTS.md"
    agents.write_text("# MyProject\n", encoding="utf-8")
    ua.update_agents(str(tmp_path))
    latest = agents.read_text(encoding="utf-8")

    result2 = ua.update_agents(str(tmp_path))
    assert result2["success"] is True
    assert result2["updated"] is False
    assert agents.read_text(encoding="utf-8") == latest


def test_update_agents_missing_file(tmp_path):
    """AGENTS.md 不存在 → 结构化报错（不抛异常）。"""
    result = ua.update_agents(str(tmp_path))
    assert result["success"] is False
    assert "不存在" in result["message"]


def test_refresh_context_no_longer_swallows_silently():
    """refresh_context 不得再用 `except Exception: pass` 吞掉升级失败。"""
    src = (_HERE.parent / "scripts/refresh_context.py").read_text(encoding="utf-8")
    # 找 phase_gates 那段
    idx = src.find("update_agents_mod")
    assert idx > 0
    segment = src[idx: idx + 1200]
    assert "except Exception:\n        pass" not in segment, \
        "refresh_context 仍在静默吞异常"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
