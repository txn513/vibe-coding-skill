# Skill 升级提案 — 非交互环境下 `input()` 阻塞（tty guard）

> **状态：已实施（2026-12-05）**
> 采纳结论：提案核心成立，已按 §2 的最小改动落地（`isatty()` 守卫）。
> 验证：提案 §7 的复现命令实测——修复前用「打开但不产出的管道」作 stdin
> 会挂到 8s 超时；修复后 0.2s 返回并打印「非交互环境」提示。
> AC4 反向探针已做：把守卫变异成恒假后，2 个测试立即变红（4 passed → 2 failed）。
> 保留提案 §5 的诚实边界：**1805.8s 那次挂死的根因仍未确认**，本次修的是
> 一条已被独立复现的阻塞路径，不声称是那次事故的原因。

> 提案人: 项目 Agent（gate-kit / 社交媒体收藏夹工具）
> 日期: 2026-12-05
> 提出场景: 排查 `bash gate-kit test` 挂死 1805.8s 时发现
> 目标文件: `scripts/record_evidence.py`

---

## 1. 问题

`scripts/record_evidence.py:881`：

```python
def _maybe_prompt_retro_gap_closure(project_root, spec_name, evidence_text, phase):
    if phase != "verify":
        return
    ...
    print(retro_gap_scan.format_candidates(candidates))
    try:
        answer = input("   选择 (Y/n/skip-all): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return
```

### 为什么这是 bug（不是"设计如此"）

`except (EOFError, KeyboardInterrupt)` **只挡住"stdin 已关闭（EOF）"和 Ctrl-C**。
它挡不住第三种情况：**stdin 是一个已打开但永远不会有数据的管道**。

| 环境 | stdin 状态 | `input()` 行为 |
|---|---|---|
| 交互终端 | TTY | 正常等待用户输入 ✅ 设计意图 |
| CI / `subprocess` + `stdin=DEVNULL` | 已关闭 | 立即 `EOFError` → 被 except 捕获 ✅ |
| **pre-commit / hook / 被父进程持有管道** | **打开但不产出** | **永久阻塞，无异常** ❌ |

### 实测场景

在 `vibe commit` 的 pre-commit 钩子链里调 `vibe evidence`（本项目实测）：

- 父进程（git → hook）持有 stdout/stderr 管道
- `vibe evidence` 走到 `input()` → 阻塞
- 没有超时、没有 EOF → **挂到外层超时（1800s）才被杀**
- 表现为「`vibe evidence` 卡住不返回」，且**没有任何输出提示在等输入**

这与本项目 2026-12-04 21:21 的 1805.8s 挂死**现象一致**（该次是否由它引起未能最终确认 —— 我们无法受控复现，见 §5 诚实边界）。

### 同类风险面

全 skill `scripts/*.py` 只有 **1 处** `input()`（已 grep 确认）：

```
$ grep -rn "input(" vibe-coding-skill/scripts/*.py | grep -v .bak | grep -v test
scripts/record_evidence.py:881:        answer = input("   选择 (Y/n/skip-all): ").strip().lower()
```

所以**修这一处即覆盖全部**（不需要全仓排查）。

---

## 2. 建议修法（最小改动）

```python
    print(retro_gap_scan.format_candidates(candidates))
    # 非交互环境（hook / CI / 管道）不要等输入：直接跳过提示。
    # `isatty()` 比 `except EOFError` 严格 —— 后者挡不住"打开但不产出的管道"。
    if not sys.stdin.isatty():
        print("   （非交互环境，跳过 retro gap 提示；需要时请手动跑 vibe evidence）")
        return
    try:
        answer = input("   选择 (Y/n/skip-all): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return
```

需要 `import sys`（文件顶部若无则补）。

### 为什么是 `isatty()` 而不是加超时

| 方案 | 评价 |
|---|---|
| **`sys.stdin.isatty()`** | ✅ 一行、无副作用、语义精确（"有没有人在看终端"）。且 `isatty()` 本身不读流，不会阻塞 |
| `select` + timeout | ⚠️ 跨平台差异（Windows 不支持 pipe），且引入"等 N 秒"的坏体验 |
| 环境变量开关（`VIBE_NO_PROMPT=1`） | ❌ 需要调用方知道要设它 —— 正是本条 bug 的成因（调用方不知道） |
| 捕获 `EOFError` 已有 | ❌ 已存在但不覆盖本场景 |

### 可选的更严做法（若要更保险）

```python
import os
if not (sys.stdin.isatty() and os.environ.get("TERM")):
    ...
```

但 `isatty()` 单独已经足够（`TERM` 在 tmux/screen 里也可能缺失，会误伤交互用户）。

---

## 3. 验收标准（建议）

| # | AC | 判据 |
|---|---|---|
| AC1 | 非 TTY 时 `vibe evidence ... verify` 在 **5 秒内返回**（不挂起） | `printf '' \| timeout 5 vibe evidence ...` → rc≠124 |
| AC2 | 非 TTY 时输出含「非交互环境，跳过」提示 | grep 输出 |
| AC3 | TTY 时行为不变（仍提示、仍能选 Y/n/skip-all） | 手工在终端跑一次 |
| AC4 | 反向探针：把 `isatty()` 判断改成恒真 → AC1 必须变红（挂起 → timeout 124） | 变异后复跑 AC1 |

**AC4 是关键**：没有它，这个修复就是"看起来在工作"（R-D-190 的口径）。

---

## 4. 影响面

| 项 | 影响 |
|---|---|
| 交互用户 | 无变化（`isatty()` 为真 → 走原路径） |
| CI / hook / 自动化 | 从「可能永久挂起」变成「立即跳过 + 一行提示」 |
| 已有测试 | 需检查 `test_retro_gap_scan*` 类测试是否 mock 了 `input()`；若有，改为 mock `isatty` |
| 兼容性 | 纯加法，无接口变化 |

---

## 5. 诚实边界（本项目未能证明的部分）

1. **1805.8s 那次挂死的根因未确认**。它只出现 1 次，之后 80s 稳定复现不出。
   本提案**不声称**"这就是那次挂死的原因"，只指出**这是一条真实存在的阻塞路径**。
2. **触发条件比想象窄**：需要 stdin 是"打开但无数据"的管道。`subprocess.run(capture_output=True)`
   默认继承父 stdin，若父是终端则仍是 TTY → 不触发。所以日常 `vibe evidence` 多半不踩。
3. **本项目已在 gate-kit 侧加了兜底**（`gate-kit test` 看门狗 + faulthandler），
   即使 skill 侧不修，也不会再出现"静默挂 1800s 无证据"。
   **但 skill 侧修了，其它项目也受益**（它们没有 gate-kit 的看门狗）。

---

## 6. 建议优先级

**P2（低风险、低成本、跨项目收益）**

- 改动量：约 4 行 + 1 个 import
- 风险：极低（`isatty()` 只读不阻塞）
- 收益：消除一类"非交互环境静默挂起"，且给其它项目兜底

不建议升 P1：触发条件窄，且本项目已有 gate-kit 侧兜底。

---

## 7. 复现命令（供 skill 管理员验证）

```bash
# 造一个"打开但不产出"的管道作为 stdin
python3 - <<'PY'
import subprocess, sys, os
r, w = os.pipe()          # r 永不写入、不关闭
p = subprocess.run(
    [sys.executable, "vibe.py", "evidence", "<root>", "<spec>", "verify", "passed", "..."],
    stdin=r, capture_output=True, timeout=5)
PY
# 修复前：TimeoutExpired（挂住）
# 修复后：立即返回，stdout 含「非交互环境，跳过」
```

（把 `r` 换成 `/dev/null` 则**不会**复现 —— 因为那是 EOF，已被现有 `except EOFError` 挡住。
这正是本 bug 隐蔽的原因。）
