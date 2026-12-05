# Skill 升级提案 — Execute+Verify 阶段耗时拆解（数据 + 分工边界）

> 提案人: gate-kit 项目 Agent
> 日期: 2026-12-05
> 数据来源: gate-kit 仓 2026-12-04 22:00 – 12-05 03:00，10 个 spec 的完整生命周期
> 性质: **数据提案**（不含 skill 侧实现建议，那部分留给 skill 管理员判断）

---

## 1. 一句话结论

10 个 spec 的生命周期总耗时 ≈ **3h21m**，其中 **Execute + Verify 占 63%（2h23m）**，
而**纯流程仪式（Review + Release + 收尾观察）只占 14%（28m）**。
所以优化点**不在流程仪式**，在「写码 + 调试 + 跑测试 + 录证据」。

---

## 2. 完整耗时表

| 阶段 | 总耗时 | 占比 | 说明 |
|---|---|---|---|
| **Execute + Verify** | **≈ 2h23m** | **63%** | 写码 + 跑测试 + 录证据 |
| Done + Commit | ≈ 57m | 25% | 收尾 + 提交 + 门禁排错 |
| Review | ≈ 12m | 5% | 独立评审（S8 独占 11m） |
| Release | ≈ 7m | 3% | |
| 上线观察 | ≈ 9m | 4% | |
| **合计** | **≈ 3h21m** | 100% | |

### 2.1 Execute + Verify 的内部拆解（按工具实际耗时）

数据源：session jsonl 的 23,522 个 toolCall，按「call → result」时间差聚合，归到 10 个 spec 窗口。

| 类型 | 耗时 | 占 Execute+Verify | 说明 |
|---|---|---|---|
| **写代码/文件** | **65m** | 27% | `cat >` / heredoc / `sed -i` / `write_text` |
| **跑测试** | **63m** | 26% | `pytest` / `gate-kit test`（单次全量 80~101s） |
| **探查** | **55m** | 23% | `grep` / `git show` / `ls` / `git diff` |
| 其它 | 45m | 19% | 模型思考 + 输出被截断的重试 |
| 录证据 | 36m | 15% | `vibe evidence` |
| 独立评审 | 9m | 4% | `pi --print` |
| 提交 | 9m | 4% | `vibe commit` |
| 状态推进 | 3m | 1% | `vibe advance` |

### 2.2 按 spec 拆（窗口总耗时）

| Spec | 窗口 | 调用数 | 主要构成 |
|---|---|---|---|
| **S1** self-test-entry | **124m** ⚠️ | 101 | 跑测试 41m + 录证据 28m + 写码 21m |
| S10 install-e2e | 28m | 41 | 跑测试 13m + 探查 4m（**全是环境排错**） |
| S5 status-all | 32m | 35 | **探查 18m** + 写码 7m |
| S2 discriminating | 24m | 22 | 写码 12m + 录证据 4m |
| S8 equivalent-form | 20m | 18 | **探查 12m** + 写码 4m |
| S6 skillpackages | 16m | 14 | **探查 11m** + 写码 3m |
| S4 doctor-residual | 12m | 18 | 写码 7m |
| S9 content-drift | 9m | 12 | 写码 4m + 提交 3m |
| S3 admission | 9m | 15 | 其它 7m（模型思考） |
| S7 uninstall | 8m | 11 | 探查 5m + 跑测试 3m |

---

## 3. 三个真问题（按可优化空间排序）

### 问题 A — 跑测试 63 分钟，主因是**重复跑全量**

- 全量 `gate-kit test` = 80~101s
- 52 次测试调用里很多是「改一行就跑一次全量」
- 若能只跑受影响的测试文件 → 10~15s/次 → **可省 40 分钟以上**

**gate-kit 侧已做**（本仓 spec `feat-gatekit-test-incremental`，已 done）：
`gate-kit test --changed` —— 19 次真实提交实测 **9 次可跳过、8 次走增量、仅 2 次全量**；
纯治理提交 101s → **1.46s**，checks 改动 → 17.93s。

**skill 侧需自行判断**：是否有类似「全量跑测试」的默认行为需要收敛（例如 verify gate 的实现）。

### 问题 B — 探查 55 分钟（23%），集中在 3 个 spec

S5/S8/S6 的探查占比都超过 60%（18/32、12/20、11/16）。
共同点：**改动前要摸清现有代码怎么写的**（`_dim` 探测串、`NOT_IN_MANIFEST` 逻辑、sha256 比对）。

这是**必要成本**，但如果有「函数级代码地图」可从 55m 压到 20m 左右。
**gate-kit 侧不打算做**（超出工具仓职责）；**skill 侧自行判断**是否需要「上下文预加载」机制。

### 问题 C — S1 一个 spec 吃掉 124 分钟（46%）

S1 是「第一个」spec —— 要从零建 `gate-kit test` 入口，且**每跑一次全量 80~90s**（26 次调用 = 41 分钟）。
后续 spec 复用入口，单次只需 7~12 分钟。

**这是认知问题而非工具问题**：「从零建基础设施」的 spec 不该按平均估时。

---

## 4. 分工边界（避免两边重复做）

| 事项 | 归属 | 状态 |
|---|---|---|
| `gate-kit test --changed` 增量测试集 | **gate-kit** | 已交付（spec `feat-gatekit-test-incremental`，7 轮评审） |
| pre-commit 接 `--changed --precommit` | **gate-kit** | 已交付（101s → 1.46s） |
| `doctor` 内自测保持全量 | **gate-kit** | 有意不改（装完新项目 diff 为空会跳过测试） |
| 挂死取证（faulthandler + 看门狗 + 子树 dump） | **gate-kit** | 已交付（spec `feat-gatekit-self-observability`） |
| `record_evidence.py` 的 `input()` 缺 `isatty()` | **skill** | 已提 `PROPOSAL-20261205-tty-guard-record-evidence.md` |
| 证据记录是否有其它「全量/阻塞」行为 | **skill** | **待 skill 侧判断**（本提案不越界） |
| 函数级代码地图 / 上下文预加载 | **未定** | gate-kit 不做；skill 侧自行判断 |

---

## 5. 本提案**不做**什么

- 不写 skill 侧要改什么代码（那是 skill 管理员的判断）
- 不建议改流程仪式（Review/Release/观察 只占 14%，优化收益低）
- 不建议压缩 `test_run_with_reap.py` 的 sleep（纯调参，另案）

---

## 6. 可复核的数据

- session jsonl: `~/.pi/agent/sessions/--Users-lance-Documents-trae_projects-社交媒体收藏夹工具--/2026-12-02T10-26-58-339Z_01a2364b-0ea3-7471-b3db-12ca3f5f9bd8.jsonl`
- 提取方法：解析 `toolCall` 的 `timestamp`（毫秒）与对应 `toolResult` 时间差，按 spec 窗口聚合
- 窗口定义：每个 spec 的「intent mtime」到「治理 commit 时间」
- gate-kit 仓的 19 次提交：`git log --since="2026-12-04 22:00" --until="2026-12-05 03:00"`
