<!-- AGENT-MANDATORY-FIRST-ACTION: 以下段落必须在 Agent 启动 / session 恢复 / compact 后第一秒可见。Host (Codex/Claude/Cursor) 应将此段作为 system prompt 前缀注入，或在 Agent 首次读取 AGENTS.md 时优先展示。 -->

> ⚠️ **每轮动手改代码前必读本文件。** 它只有约 100 行，读完是秒级成本 —— 但不读就等于没约束。流程细则不在本文件：要全文读 `vibe governance`，要项目规则看下面的「规则索引」。违反本要求的改动一律视为无效，必须回退重走流程。

## 🔴 Review 必须独立

> **禁止自己审自己。** 用独立 session / subagent（Pi：`用 reviewer 评审 <spec/diff/evidence>`；其他：`codex exec` 或新开窗口）读完 spec + diff + evidence 再给结论。
> 禁止 `--force` 跳过 review。紧急但起不了独立 session 时用 `override_approver`（role + reason + actor），不能自己 override 自己。全文：`vibe governance Review`。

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

# {{PROJECT_NAME}}

{{PROJECT_DESCRIPTION}}

## 怎么跑起来

- 提交：`vibe commit`（两步 review + verify，**唯一**允许的提交入口；禁止直接 `git commit`）
- 状态 / 下一步：`vibe status` → `vibe next`
- 首次接入本机 hook：`vibe install-precommit-hook <project_root>`
- 流程：Discovery → Spec → Plan → Execute → Verify → Review → Release → Observe → Done → Retro

## 规则在哪

| 要找什么 | 去哪 |
|---|---|
| 阶段级约束、测试有效性、逃逸路径、三道防线、事前/事后 spec 判据 | `vibe governance` |
| 本项目的规则 | `.agents/rules/`（索引见下） |
| 下一步该做什么 | `vibe next` |

正文不内联是有意的：同样内容在 `SKILL.md` 和门禁里已各有一份，三处重复只会让关键那条被埋掉。

## 三条不可机判的准则

1. **改之前先说清改什么、为什么现在改** —— 说不出来就是还没想清。能机判的部分门禁会拦。
2. **测试 / 探针：把你声称保护的东西改坏，它真会红吗？** 用变异回答，不用阅读回答（细则 `vibe governance 测试有效性`）。
3. **不确定当前状态就先 `vibe status`**；compact / 断连后先 `vibe resume`，不凭记忆继续。

## 规则索引（自动生成）

{{RULES_INDEX}}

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
