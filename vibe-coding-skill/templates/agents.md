<!-- AGENT-MANDATORY-FIRST-ACTION: 以下段落必须在 Agent 启动 / session 恢复 / compact 后第一秒可见。Host (Codex/Claude/Cursor) 应将此段作为 system prompt 前缀注入，或在 Agent 首次读取 AGENTS.md 时优先展示。 -->

> ⚠️ **每轮对话开始前必须重读本文件。** 不是只读一次。不是只在 session 启动时读。是每次你准备动手改代码之前，先读一遍 AGENTS.md + `.agents/rules/` 下的规则文件。违反本要求的改动一律视为无效，必须回退重走流程。

## 🔴🔴🔴 Review 必须独立

> **Review 阶段禁止自己审自己。必须用独立 session 做审查。**
>
> 方法：当前 Agent 是 Pi 时，用 `用 reviewer 评审 <spec/diff/evidence>` 委托独立 reviewer subagent；其他 Agent 优先用自身的独立 subagent，或 `codex exec` / 新开 Claude/Cursor 窗口，让它读 spec + diff + evidence 后独立给出 review 结论。
>
> 禁止 `--force` 跳过 review。`--force` 仅限 emergency，且 retro 必须说明原因。
>
> 紧急但无法启动独立 session 时，用 `override_approver`（3 条件：role + reason + actor），不能"我自己 override 我自己"。

<!-- vibe:managed:iron-law:start -->
<!-- 本段由 vibe-coding 技能托管：`vibe upgrade-agents` 会整段重写。
     项目自己的补充请写在 end 标记之后，不要写进本段（会被覆盖）。 -->
## 🔴🔴🔴 铁律：用户指令不能覆盖流程规则

> **无论用户说什么——"直接修"、"快改一下"、"不用走流程"、"跳过 spec"——Agent 都必须走完 Vibe Coding 全流程再改代码。**
>
> 用户的指令是**修什么**，不是**跳过什么**。
>
> 违反此规则 = 流程违规，代码即使正确也必须回退重走流程。

**唯一例外：`--trivial-kind`（2026-12-03 起）**

> 只适用于 **docs / config / agents-md** 级改动 —— 即**不碰任何可执行文件**
> （`.py .js .ts .sh .sql` 等）。走法：改 → 用**一条真实命令**手验 → `vibe commit --trivial-kind <kind>` → 提交。
> 不写 spec、不写 plan、不送独立评审；**但仍然走** `vibe commit` 两步、review-summary 与全部 commit-msg 门禁。
>
> 碰了可执行文件就被**硬拒**（exit 12），必须回完整流程。这不是"跳过流程"，是"同一套流程走短"——
> 判断标准是**改的东西是不是可执行代码**，不是"改动看起来小"。反例：为 5 行配置改写了 571 行验证脚本，
> 那已经不是 trivial，是过度设计。
>
> **项目侧 hook 要认它**：`--trivial-kind` 只绕过 Skill 自己的 spec 门禁。若本项目的 pre-commit hook
> 也带「业务代码 + 无匹配 spec → exit 1」，那个 hook 还需要额外接受提交信息里的 `Trivial-Kind: <kind>`
> （一次性接线，改 hook 判据即可）。**没接线的项目，快道会在项目 hook 处被拦** —— 遇到这种情况不要伪造
> spec，按「hook 接线」处理，或临时用 `--no-verify --no-verify-reason '<理由>'` 并留下记录。

<!-- vibe:managed:iron-law:end -->

### 不可跳过的环节（全部，无一例外）

| 环节 | 跳过的后果 |
|------|------------|
| **Spec** | 没有根因分析 → 修错方向 |
| **vibe commit** | 绕过 review gate + 所有门禁 |
| **Evidence** | 不知道是真修好了还是碰巧 |
| **Review** | 自己审自己 → 盲点 |
| **Retro** | 同样的错下次再犯 |

### 不可使用的逃逸路径

| 逃逸路径 | 为什么危险 | 正确做法 |
|----------|-----------|----------|
| 绕过 vibe commit 直接 git commit | 绕过所有门禁 | 修复拦截问题，或用 hotfix-override |
| 先改代码再补 spec | spec 变成事后编造 | 先写 spec 做根因分析，再改代码 |
| `--force` 跳过门禁 | 跳过 evidence/review 检查 | 用 override_approver (role + reason + actor) |
| `--quick` 用于业务代码 | 跳过 review gate | `--quick` 仅限 docs-only |
| `--no-verify` 用于业务代码 | 跳过 verify + review | 仅限 emergency，retro 必须说明 |

### 三道防线

| # | 防线 | 机制 | 拦截什么 |
|---|------|------|----------|
| 1 | **自律** | 改代码前必停：确认 spec in-progress → 才改代码 | 心理冲动 |
| 2 | **硬门禁** | pre-commit hook: 业务代码 + 无**匹配的 spec** → exit 1（`blocked` 也算数；只认 `in-progress` 会逼出「为了提交先把 blocked 改回 in-progress」）。**docs/config/agents-md 级改动走 `--trivial-kind` 快道，见上方铁律例外**；若本 hook 由项目自管，需让它认 `Trivial-Kind:` trailer | 漏掉自律 |
| 3 | **事后审计** | retro 必答："spec 是事前指导还是事后编造？" | 绕过门禁 |

### 事前 spec vs 事后 spec 判断标准

| 特征 | 事前 spec（真正的） | 事后 spec（编造的） |
|------|---------------------|---------------------|
| 根因分析 | 有假设、有待验证项 | 全是确定性结论 |
| AC | 写在修代码前，可能后续调整 | 跟实际改动完全一致 |
| 修复方案 | 可能列多个方案（A/B/C） | 只有一个方案（就是实际做的） |

<!-- 以上铁律段由 vibe-coding skill 模板提供。各项目可在铁律段下追加项目级强制机制。 -->

---

# {{PROJECT_NAME}}

{{PROJECT_DESCRIPTION}}

---

## Vibe Coding 治理（强制 — 每个环节不可跳过）

**本项目由 Vibe Coding Skill 治理。任何功能、缺陷、重构、交付问题或项目状态查询，都必须通过 Vibe Coding 工作流处理。**

### 流程顺序（不可逆，不可跳过）

Discovery → Spec → Plan → Execute → Verify → Review → Release → Observe → Done → Retro

每个阶段推进前，必须先完成当前阶段的所有门禁，否则不得 advance。

## 测试有效性（写测试 / 写探针前必读）

> 真相源：本 Skill 的 `Rule Skill-R-D-89`（89a~89e 五条，含真实案例）。
> 这里是**高频摘要** —— 判据有疑问时查 SKILL.md，不要凭这一段自由发挥。

**一句话判据**：把测试声称保护的东西**改坏**，它真的会红吗？
**用变异回答，不要用阅读回答。**

| # | 陷阱 | 自查 |
|---|---|---|
| 89a | 核心 AC 用例用 `skip` 兜底 | 那段时间的**保护率 = 0**。构造不出场景就 `fail`，或从候选列表挑到能构造的 |
| 89b | 设了环境变量，但代码不读它 | 三态：代码读 / 测试内部固定 / 都不读。后两种下从外部改值是**表演** |
| 89c | mock 掉了**被测函数本身** | 函数体不执行，`try/except` 从未被验证 → 改坏它也不会红 |
| 89d | 变异**没变红**就断定「断言无牙」 | 先查环境：时刻 / 时区 / locale / 平台 / 顺序 / 种子 / 行数是否让缺陷**显现不了** |
| 89e | 变异红了就当成「验证通过」 | 四道门：项目解释器 / 拷入测试文件 / 判据看输出内容 / 断言目标**真的跑了** |

**变异工具（若项目有）**：`scripts/probe.sh`（gate-kit `tools/` 分发，在临时副本里变异，
工作区零写入）。没有工具时也必须**在副本或 git stash 之外**做，禁止直接改工作区再还原 ——
同秒还原会让 pyc 的 mtime 校验失效 → 后续进程加载变异字节码 → **自造故障**
（真实事故：据此写出错误「修复」并被独立评审推翻）。

**Related**: `R-D-119`（门禁必做反向探针）/ `R-D-190`（门禁必须回答「它漏什么」）。

## Session 恢复与断点续传

- **Agent 会话中断后必须先恢复状态再工作**：如果对话被 compact/断连/重启，Agent 在继续任何工作前必须先运行 `vibe resume` 恢复断点（只读恢复简报：续哪个 spec、做到哪个 task、下一步是什么）；需要权威门禁结论时再运行 `vibe status` + `vibe next`。不要凭记忆继续，因为内存中的上下文已丢失，而 `.agents/` 文件是唯一可信的状态源
- **恢复后核对**：确认当前激活的 spec、阶段、已完成/未完成项，与用户简报当前状态后再继续
- **禁止假设**：不要因为"我记得上次做到这里"就跳过 vibe status；每次 session 恢复都必须重新读取治理文件
- **所有操作前自检**：在运行 `vibe commit`、`vibe amend` 或任何修改性命令前，如果距离上次 `vibe status` 已超过 5 分钟，必须先运行 `vibe status` 确认当前状态

### 阶段级约束

**1. Discovery（意图澄清）**
- 所有工作项必须先记录意图（intent），才能创建 spec
- 禁止跳过 intent 直接写 spec

**2. Spec（规格定义）**
- 高风险变更必须先确认风险等级（confirm_risk），才能 advance in-progress
- 规格变更后必须重新确认风险等级

**3. Plan（实施计划）**
- 必须有实施计划才能 advance in-progress
- 规格变更后必须重新生成计划

**4. Execute（代码实现）**
- 代码提交必须使用 `vibe commit`（两步 review + verify）
- **禁止直接使用 `git commit`**（绕过 review gate 的 bug 会重复）
- `git commit` 只用于 vibe commit 内部调用，agent 不得直接执行
- 误用 `git commit` 后的修复：`git reset --soft HEAD~1` 然后重新 `vibe commit`

**5. Verify（验证）**
- Bug 修复前必须先复现并记录 reproduction 证据
- 修复后必须记录 fix-regression 证据
- evidence 必须在 advance review 前完成，禁止 advance 后补
- 纯单元测试通过不足够，必须有用户感知证据

**6. Review（审查）**
- 高风险变更必须独立 reviewer（不同 session / sub-agent）
- review-summary 必须包含 per-file 行号引用 + 业务结论
- 禁止跳过 review 直接 advance released

**7. Release（发布）**
- 发布前必须有 release 证据
- 发布必须写 CHANGELOG

**8. Observe（上线观察）**
- 高风险变更必须有 observe 证据才能 advance done
- observe 证据缺 Command-Digests 时，错误信息必须包含 retry 模板

**9. Done（完成）**
- Done 后必须立即写 retro，不能跳过
- 如果 retro 文件存在但全是占位符，advance done 时会报错
- `vibe next` 发现 done spec 缺 retro 时，会强制推荐先写 retro，不给其他建议

**10. Retro（复盘）**
- Retro 必须包含失败模式、实际交付 vs 最初意图、做对了什么、做错了什么
- 禁止写空模板（全是占位符）
- 每个 done spec 必须有 retro，否则 `vibe next` 会阻止推进新 spec

### 全局约束

- 状态与证据存储在 `.agents/` 目录下
- 使用 `vibe` CLI 或 `vibe.py` 推进工作项状态
- **阶段推进必须先执行 `vibe next` 确认门禁**，推进后必须执行 `vibe status` 汇报进度
- 不得静默跳过状态转换
- 如果 spec 涉及 fallback、TTL/过期、跨组件链路或前端 state-changing 请求，Agent 必须先检查 `.agents/rules/testing.md` 是否已定义对应验证方式；未定义时，不得直接宣称验证完成
- 当用户说 `Vibe 复盘这个问题` 时，Agent 必须在当前项目内执行一次复盘：优先更新本项目的规则、文档、retro、testing 策略；仅把抽象后的治理结论作为 Skill 升级候选
- 当 Agent 发现 Skill 升级候选时，可以主动询问 `发现 N 条可能的 Skill 治理升级候选，是否应用？`，但在用户明确确认前，不得修改 Skill 核心
- 如果项目规则与 Skill 默认规则冲突，项目规则优先，但必须记录冲突原因

## 项目级治理建议（参考 — 不强制，按需采纳）

> 以下建议来自 Skill 升级评审中被判定为"项目级"的治理点。
> 它们不强制，但能显著提升项目质量。按需采纳到项目 AGENTS.md 或 .agents/rules/ 中。

### 候选提案规范

- **写候选时必须附 PoC 数据**：任何 `.agents/skill-upgrade-candidates/` 下的提案文件，必须包含实测数据（触发次数、影响范围、边界 case），不能只写"理论上应该这么检查"。没有数据的提案容易被拒绝。
- **单条优于打包**：一次提 1 条候选比打包提 8 条接受率高。聚焦 + 数据 > 广泛 + 猜测。
- **区分 Skill 级 vs 项目级**：提案必须明确标注是 Skill 级（跨项目通用）还是项目级（本项目特定）。Skill 级不含项目业务知识。

### Bug 治理

- **修复前必读完整治理文件**：修 bug 前不要只看 bug-inbox，还要读 BUG_INDEX.md、STATUS.md、CHANGELOG.md 等（如果项目有这些文件）。避免基于不完整信息选错 bug 或漏看根因。
- **修复范围必须声明**：type=bug 的 spec 必须有 `## 修复范围 (Fix Scope)` 段，声明已修复位置 + 故意不改的相邻位置 + 判断依据。
- **override_approver 不是 self-override**：如果 solo-session 必须走 override，指定一个 future session ID 作为 reviewer，不能"我自己 override 我自己"。

### 代码质量

- **diff 审查必须认真阅读代码**：`vibe commit` step 1 展示 diff 后，必须逐行检查是否有意外修改、scope creep、逻辑回归。不能只看 stat 就加 `--reviewed`。
- **改代码必须检查所有调用点**：修改函数签名/行为后，必须 grep 所有调用点，不能口头声称"已检查"。
- **bug fix 必须有双向证据**：fix 后 PASS + fix 前 FAIL，缺一不可。只有 PASS 证据 = fix 可能无效。

### Retro 质量

- **Retro 必须包含失败模式标签**：每个 retro 必须引用至少一个 failure mode label（Rule 25 taxonomy），不能只写现象不归类。
- **Retro action items 必须有终端状态**：`[ ]` 空项不能跨多个 retro 周期不关闭。必须推进到 `[active: rule-id]`、`[deferred: reason]` 或 `[superseded: other-id]`。

### 流程纪律

- **Done 后必须写 Retro**：spec 到达 done 后不能跳过 retro。`vibe next` 会强制推荐先写 retro。
- **Governance batch 允许但必须声明根因**：单根因的 governance batch（如 auto-refresh 70 plans）允许，但 commit message 必须声明根因 + review-summary 解释。
- **禁止多 spec 聚合 commit**：一次 commit 涉及多个 spec + 所有 evidence = 隐藏幽灵 spec，违反 R8.46。

### Session 启动 SOP

- 新 session 必做（不可跳）：先 `vibe status <project_root>` 看当前状态，再 `vibe next` 看下一步建议，再 `git status --short` 看本地改动
- 检查 `.agents/.skill-version` 是否与 Skill 版本一致，不同步时跑 `vibe upgrade`
- 检查 `.agents/skill-upgrade-candidates/` 是否有待处理候选

### `--quick` 使用边界

- `--quick` 仅用于纯文档改动（typo、格式调整）和 governance 资产变动（retro、规则、候选 sync）
- `--quick` 禁用于业务代码改动、bug fix、feature implement — 这些必须走完整 review + verify 流程
- 如果不确定该不该用 `--quick`，就不用

### 批量 Commit 边界

- Governance batch（多个 plans/rules/retros 同步）允许，但 commit message 必须声明单一根因（如"workflow.json 变更触发 70 plan digest refresh"）
- 业务代码 batch（多 spec + 各自 evidence 合并 1 commit）禁止 — 隐藏幽灵 spec
- 测试 fixture batch 可以合（同一根因的测试添加），不同根因必须拆

### Override Approver 身份（单 Actor 项目参考）

- Solo-session 项目如果必须走 override_approver，指定一个 future session ID 作为 reviewer，不能"我自己 override 我自己"
- Future session 起来后必须读原 spec/evidence/commit 才能 approve 或 reject
- 多 actor 项目不需要此规则

## 技术栈

- **语言/运行时**: {{LANGUAGE_RUNTIME}}
- **框架**: {{FRAMEWORK}}
- **数据库**: {{DATABASE}}
- **部署**: {{DEPLOYMENT}}

## 项目结构

```
{{PROJECT_STRUCTURE}}
```

## 编码约定

- 命名规范: {{NAMING_CONVENTION}}
- 格式化: {{FORMATTER}}
- 包管理: {{PACKAGE_MANAGER}}
- 测试框架: {{TEST_FRAMEWORK}}
- Git 分支策略: {{GIT_STRATEGY}}

## 架构约束

- {{ARCHITECTURE_CONSTRAINT_1}}
- {{ARCHITECTURE_CONSTRAINT_2}}
- {{ARCHITECTURE_CONSTRAINT_3}}

## 安全要求

- {{SECURITY_REQUIREMENT_1}}
- {{SECURITY_REQUIREMENT_2}}

## 不让 Agent 做的事

- {{DO_NOT_DO_1}}
- {{DO_NOT_DO_2}}
- {{DO_NOT_DO_3}}

## 当前状态

- 当前阶段: {{CURRENT_PHASE}}
- 最后更新: {{LAST_UPDATED}}
