<!-- AGENT-MANDATORY-FIRST-ACTION: 以下段落必须在 Agent 启动 / session 恢复 / compact 后第一秒可见。Host (Codex/Claude/Cursor) 应将此段作为 system prompt 前缀注入，或在 Agent 首次读取 AGENTS.md 时优先展示。 -->

> ⚠️ **每轮动手改代码前必读本文件。** 它只有约 100 行，读完是秒级成本 —— 但不读就等于没约束。流程细则不在本文件：要全文读 `vibe governance`，要项目规则看下面的「规则索引」。违反本要求的改动一律视为无效，必须回退重走流程。

## 首次接入安装

第一次接入本项目，先装本机 hook（阻止绕过 `vibe commit` 的直接提交）：

```bash
vibe install-precommit-hook /path/to/project
```

安装后，任何没有 `Vibe-Commit` trailer 的 `git commit` 都会被阻止。

## 🔴 Review 必须独立

> **禁止自己审自己。** 用独立 session / subagent（Pi：`用 reviewer 评审 <spec/diff/evidence>`；其他：`codex exec` 或新开窗口）读完 spec + diff + evidence 再给结论。
> 禁止 `--force` 跳过 review。紧急但起不了独立 session 时用 `override_approver`（role + reason + actor），不能自己 override 自己。全文：`vibe governance Review`。

# {{PROJECT_NAME}}

{{PROJECT_DESCRIPTION}}

## 怎么跑起来

- 提交：`vibe commit`（两步 review + verify，**唯一**允许的提交入口；禁止直接 `git commit`）
- 状态 / 下一步：`vibe status` → `vibe next`
- 流程：Discovery → Spec → Plan → Execute → Verify → Review → Release → Observe → Done → Retro
  每个阶段推进前必须先过当前阶段门禁，否则不得 advance。

## 规则在哪

| 要找什么 | 去哪 |
|---|---|
| 阶段级约束（逐阶段必做项）、测试有效性、逃逸路径、三道防线、事前/事后 spec 判据 | `vibe governance` |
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
