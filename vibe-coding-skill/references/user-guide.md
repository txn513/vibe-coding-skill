# Vibe Coding Skill — 自然语言速查手册

> @vibe-coding 之后，用以下任意一句话触发对应功能。
> 不需要记命令名，说人话就行。

---

## 一、项目接入

| 你说 | Skill 做什么 |
|---|---|
| `接入这个项目` | 扫描项目结构，初始化 `.agents/` 目录和 AGENTS.md |
| `这是新项目，帮我初始化` | 创建全新项目治理上下文 |
| `检查一下项目健康` | 运行 doctor，检查结构完整性、规范冲突、配置缺失 |
| `刷新上下文` | 更新 AGENTS.md 里的技术栈、当前阶段等项目信息 |
| `有哪些待确认的规范` | 列出接管老项目后尚未确认的规范差异 |
| `更新 AGENTS.md 的阶段规范` | 把 Skill 最新的阶段强制规范同步到项目 AGENTS.md（保留项目覆盖声明） |
| `老项目升级阶段规范` | 同上；`vibe update-agents <project>` 或 `vibe update-agents <project> --force` |

---

## 二、日常推进

| 你说 | Skill 做什么 |
|---|---|
| `下一步做什么` | 读取项目状态，告诉你当前最该做的一件事 |
| `检查状态` | 列出当前绑定项目路径、所有 spec 及其当前状态 |
| `这个功能做到哪了` | 查看当前 spec 的进度、证据、门禁情况 |
| `创建一个 spec：xxx` | 新建功能规格，引导你填写验收标准 |
| `帮我规划一下这个功能` | 创建 spec + 生成实施计划 |
| `创建 spec 时显示项目规则摘要` | create_spec 创建后自动列出 AGENTS.md 章节标题 + rules/*.md 文件标题,让 Agent 写 spec 时能引用 (候选 3 落地) |
| `生成计划` | 为当前 spec 生成任务分解计划 |
| `能推进到 review 吗` | 检查从 in-progress 到 review 的所有门禁 |
| `推进到 review` / `推进到 done` | 推进状态（会先检查门禁） |
| `跳过检查直接推进` | --force 推进（会记录强制原因） |
| `记录验证证据：xxx passed` | 记录 verify 阶段的证据 |
| `verify 完成后下一步是什么` | 直接说 "记录 xxx verify passed" 即可，CLI 会在 verify 通过后自动打印 risk-aware 的剩余 gate 提示（Rule 22） |
| `记录 evidence 并跑命令验证` | 必须 `--purpose` / `--configured` 放在 `--command` 之前,否则 fail-fast (record_evidence 强制顺序约束, Rule 36) |
| `证据命令含空格/引号时怎么写` | `--command` 后直接写完整命令即可,CLI 会用 shlex 自动拆分;`--command "node /tmp/x.cjs"` 与 `--command node /tmp/x.cjs` 等价 |
| `清理 .agents/ 下的陈旧文件` | `vibe archive-stale <project_root>` 预览;加 `--apply` 执行归档到 `.agents/archive/<时间戳>/`(Rule 45) |
| `spec 卡在某个阶段很久了` | 直接说「`下一步做什么`」或「`检查状态`」;Skill 会按 spec 的 risk 与 stage_stall_sla 显示已经停留多久(Rule 46) |
| `高风险 spec 进 spec-ready 报缺规则` | 在 `.agents/workflow.json` 的 `risk_required_rules.high` 列表里加上 / 删除对应 stem;然后在 `.agents/rules/<stem>.md` 写规则并标记为 adopted(Rule 15) |
| `通过审查` | 审查通过，推进到 released |
| `审查不通过，原因是 xxx` | 审查驳回，记录原因 |
| `生成 changelog` | 为已 released 的 spec 生成变更日志 |
| `有哪些 blocker` | 列出当前所有阻塞项 |
| `跑一下验证` | 运行 `vibe verify`，跑全量 verify 命令，不提交代码 |
| `跑一下快速验证` | 运行 `vibe verify --scope`，只跑 verify_scope (快速) |
| `跑一下全量验证` | 运行 `vibe verify --full`，跑 verify_full (含集成/e2e) |

---

## 三、UI 设计与重设计

| 你说 | Skill 做什么 |
|---|---|
| `为这个前端需求生成 UI Design Contract` | 创建 `.agents/specs/<spec>/ui-design-contract.md`，把视觉意图转成可实现、可验收的合同 |
| `这是新前端项目，先做 UI 设计引导` | 在首个实现 spec 前先澄清产品意图、核心流程、页面结构、UI 状态和是否需要 UI Design Contract |
| `用 Open Design 为这个新项目探索 UI 方向` | 把 Open Design 作为项目级设计来源，要求输出落到项目本地，再转换成 UI Design Contract |
| `用 Open Design 先探索 UI，再生成 spec` | 先把 Open Design 输出治理化为 UI Design Contract，再创建对应实现 spec |
| `Open Design 怎么接入` | 读取 `references/adapters/opendesign.md`，按 daemon/CLI/MCP/API 检查清单接入 |
| `从 Open Design 结果生成 UI 合同` | 读取或引用 Open Design 产物，整理 source、layout、component map、states、UI-AC 和 evidence plan |
| `不要把 Open Design 推断成某套 UI 风格` | 明确 Open Design 只是设计来源；AGENTS.md 和项目视觉禁令优先 |
| `从 Penpot/Figma/截图整理 UI 合同` | 将外部设计工具或截图作为 source artifact，不直接当作验收标准 |
| `检查这个 UI spec 能不能交给纯文本模型实现` | 检查合同是否包含足够文本信息：tokens、layout、组件映射、状态、UI-AC |
| `基于当前 UI 设计继续迭代一版` | 自动按 Rule 42 版本化处理，不覆盖旧版；生成 v2/v3 设计修订并记录 changed/preserved/abandoned/rollback/AC impact/evidence update |
| `这版设计不要覆盖上一版` | 显式提醒版本化处理；必要时触发 amend 或 follow-up spec |
| `盘点当前项目 UI，准备重设计` | 先整理现有路由、页面、组件、状态、截图和关键路径 |
| `生成 UI Redesign Contract` | 创建 `.agents/specs/<spec>/ui-redesign-contract.md`，明确 preserve/replace 边界 |
| `用 Open Design 重设计当前 UI，但保留现有业务流程` | 先要求保留行为边界，再把设计探索转换成 UI Redesign Contract |
| `验证这个 UI 改动的视觉证据` | 检查截图、录屏、浏览器输出、Storybook capture 或 visual diff 是否映射到 UI-AC |

手动命令示例：

```bash
vibe ui-contract <spec> --source-type opendesign --source-artifacts design/opendesign/DESIGN.md --model-capability text-only
vibe ui-redesign-contract <spec> --source-type opendesign --source-artifacts design/opendesign/
```

---

## 四、Bug 修复

| 你说 | Skill 做什么 |
|---|---|
| `修一下 xxx bug` | 创建 bug spec，走复现→修复→回归完整流程 |
| `这个 bug 是回归问题` | 标记为回归，关联原始 spec |
| `记录复现证据` | 记录 bug 在修复前的复现证据 |
| `记录回归证据` | 记录修复后回归测试通过的证据 |
| `这个 bug 影响了哪些功能` | 查看依赖关系和影响范围 |

---

## 五、验收与复盘

| 你说 | Skill 做什么 |
|---|---|
| `验收一下 xxx 功能` | 对比 spec 验收标准与实际 evidence，输出差距报告 |
| `Vibe 复盘这个问题` | 自动定位最近完成的 spec，生成 retro + 结构化报告 |
| `复盘一下 xxx 功能` | 指定 spec 复盘 |
| `严格复盘: 复盘一下 xxx` | `vibe.py retrospective <root> <spec> --strict`, retro 缺 [复现命令/logcat/截图/unverified historical note] 任一 evidence 引用时 fail-fast (候选 2 落地, 默认仅 warning) |
| `分析一下项目改进点` | 扫描所有 retro，找重复失败模式和治理候选 |
| `有什么可以沉淀的吗` | 同上，分析历史回顾中的共性问题 |
| `发现 N 条 Skill 升级候选，是否应用？` | Agent 主动询问，你说 `应用` 才会修改 Skill |

---

## 六、规范与边界

| 你说 | Skill 做什么 |
|---|---|
| `检查规范冲突` | 对比 Skill 核心规则与项目本地规则，列出冲突 |
| `xxx 规范以项目为准` | 解决规范冲突，项目规则优先 |
| `这个项目的测试策略是什么` | 查看 `.agents/rules/testing.md` |
| `补充一下测试规则` | 帮你填写 testing.md 中的待确认项 |
| `这个功能涉及 fallback，验证一下` | 触发降级链路验证规则 |
| `这个功能涉及缓存过期，验证一下` | 触发 TTL/过期验证规则 |
| `这个改动要不要同步台账 / 图 / 契约` | 检查 `## 真相源影响清单`，逐项列出变更证据或“不变 + 理由”；同步门禁按预期变更集校验，不用“任一来源变过”放行（Skill-R-D-87） |
| `这个治理源扫描器不识别, 我手动声明保留` | 跑 `vibe policy-override-add <root> <source_id> --reason "..." --actor <you>`, 把 `manifest_override: true` + reason + actor 写进 manifest + audit.md, doctor 不再报 missing warning |
| `这是我的账还是别人的账` | 发现自己造成的欠账（自己写的 follow-up 标签 / 自己的 TODO / 该建的记录 / 自己写错的证据）→ **当轮闭掉再报**，不递选择题。判据：责任人能不能填成自己（IC7） |
| `项目有自己的阶段规范覆盖` | 在 AGENTS.md 中添加 `## 阶段覆盖声明（Phase Gates Override）` 章节，声明覆盖的阶段、标准规则、覆盖为、生效条件。`vibe update-agents` 合并时保留项目覆盖 |

---

## 七、多会话协作

| 你说 | Skill 做什么 |
|---|---|
| `上次做到哪了` | 读取 spec 状态、evidence、plan，汇报进度 |
| `继续上次的功能` | 定位最近的 in-progress spec，从断点继续 |
| `这个功能做了一半，帮我看看还差什么` | 对比 spec 验收标准，列出未完成项 |

---

## 八、Skill 自身

| 你说 | Skill 做什么 |
|---|---|
| `Skill 有哪些规则` | 列出 SKILL.md 中的核心规则 |
| `这个规则是什么意思` | 解释某条具体规则 |
| `Skill 有哪些辅助工具` | 列出 reviewer、debugger 等辅助 Skill |
| `安装辅助 Skill` | 运行 `vibe install-auxiliary --all` |

---

## 八点五、Retro 行动项与 multi-call-site gap (Rule 60 / 61)

| 你说 | Skill 做什么 |
|---|---|
| `哪些 retro 行动项还停在 [ ]` | `python scripts/retro_gap_scan.py <project> --audit-stale` 列出所有跨 retro cycle 仍为 `[ ]` 的行动项 |
| `把这条行动项升级成正式规则` | 改成 `- [active: <rule-id>] <text>` 写入项目 `.agents/rules/` |
| `这条行动项先放着` | 改成 `- [deferred: <reason>] <text>` |
| `这条已经被另一条 retro 覆盖了` | 改成 `- [superseded: <other-id>] <text>` |
| `我改的 __init__ 行为会影响哪些调用点` | grep `<ClassName>(` 全项目，每行标注 adapted / needs-adaptation / n/a + 写入 spec §调用点 |
| `reviewer 怎么验证调用点没漏` | reviewer 必须独立 grep 并展示原始输出，不能只信 builder 报告 |

行动项的合法终止态 (Rule 60):
- `[ ]` 停留超过项目最近的 2 个 retro cycle → `python scripts/retro_gap_scan.py <project> --audit-stale` 会标记为 stale
- `[active: <rule-id>]` → 已沉淀成规则
- `[deferred: <reason>]` → 显式延后（理由不能是 "等等再说"）
- `[superseded: <id>]` → 被后续工作替代

调用点清单 (Rule 61) 状态机:
- `active` 当前工作正常
- `pending` 需要本次 fix 适配
- `latent` 当前测试通过但依赖的行为正在被改（"看起来 done 实则依赖原行为"）
- `n/a` 不适用 + 理由

`vibe next` 也会在每次推进前 surface stale 行动项，作为 advisory 提示。

---

## 八点六、调用点门禁 (Rule 62)

| 你说 | Skill 做什么 |
|---|---|
| `检查 spec 调用点是否已列` | `vibe next` 会在 spec-ready 推进时被 Rule 59 warning 拦截（如果 Call Sites 段没列调用点也没标 N/A） |
| `在 workflow.json 加 call_site_check` | 项目级可选配置。配了之后 `vibe commit` 会在 verify 之后跑调用点覆盖检查，失败时 exit 8 |
| `扫描所有 retro 的调用点覆盖` | `python scripts/retro_gap_scan.py <project> --check-call-site-coverage` 列出提到调用点但缺 grep 清单的 retro |

配置 call_site_check 的例子（项目 `.agents/workflow.json`）:

```json
{
  "commands": {
    "verify": [["pytest", "tests/", "-v"]],
    "call_site_check": [
      ["bash", "-c", "grep -rn 'parse_link(' backend/ | wc -l | grep -q 6"]
    ]
  }
}
```

Rule 62 的门禁结构:
- **spec-ready gate（强）**: validate_spec Rule 59 warning 阻止 draft → spec-ready
- **commit verify gate（可选）**: 项目配 `commands.call_site_check` 时启用，未配不强制
- **retro gate（advisory）**: `python scripts/retro_gap_scan.py <project> --check-call-site-coverage` 列出 retro gap，不阻断流程
- **commit review gate（文本约束）**: 保持 Rule 59 "reviewer 必须独立 grep" 的 MUST 要求；不做机械化 parse（review content 不可靠解析）

---

## 九、特殊场景

| 场景 | 你说 |
|---|---|
| 功能做了一半要切走 | `记录一下当前进度`（生成 evidence 快照） |
| 不确定风险等级 | `这个功能风险高吗`（Agent 会评估并建议） |
| 想修改已提交的 spec | `amend 一下这个 spec`（创建修订记录） |
| 想查看某个 spec 的审查记录 | `看一下 xxx 的审查` |
| 想查看某个 spec 的证据链 | `看一下 xxx 的证据` |
| 上下文可能过期了 | `刷新上下文`（更新 AGENTS.md） |
| `刷新 plan 上下文摘要` | 改了 adopted rules 或 AGENTS.md 后，运行 `vibe plan <spec> --refresh-context` |
| `改了 spec 之后 plan 怎么刷` | 改 spec frontmatter / 内容后，运行 `vibe plan <spec> --force`；`vibe next` 会按 stale 类型推荐命令 |
| 刚在多个项目间切换 | `下一步做什么` 或 `检查状态`（输出会显示当前绑定的项目路径） |
| 子 spec 拆分后不知道是否覆盖了原 spec | `核对一下原 spec 的意图`（触发意图对账） |
| `xxx 的 plan 任务粒度是不是太粗` / `拆一下 xxx 的 plan` | Agent 重读 spec 的 AC,把"展示/查看"和"操作/支持"拆成独立 plan 任务;已经合并的任务重新打开,分别打勾 |
| 验证证据不够明确 | `这条证据对应哪条验收标准`（触发条款引用检查） |
| 依赖的 spec 还没做完 | `检查一下依赖`（触发依赖门禁检查） |
| `验证证据覆盖了哪些 AC` / `xxx 的 AC 覆盖情况` | 直接说 spec 名,Skill 会读 spec 的 AC 列表 + 最新 verify 证据,逐条告诉你哪些 AC 已被证据引用、哪些缺失(Rule 30) |

---

## 十、你不需要记的

以下事情 Skill 会自动做，不需要你手动触发：

- 推进状态前自动检查门禁（Rule 22）
- 推进后自动汇报状态（Rule 22）
- 运行 `下一步做什么`、`检查状态`、验收、复盘或推进前，自动绑定当前项目根目录；跨项目切换时不沿用上一个项目上下文（Rule 35）
- spec 已到 review/released/done 但 plan checkbox 进度明显滞后时，自动提示同步计划或记录移交/延期任务（Rule 43）
- Bug 修复自动要求复现+回归证据（Rule 10）
- 复盘 retro 反复出现同一条 failure-mode label 且项目已 adopted 对应 rule 时，`下一步做什么`/`doctor` 会提示这条 rule（Rule 25.1，Skill 不会自动生成 rule，只引用项目已 adopted 的）
- 高风险变更自动要求观察证据（Rule 6）
- Out of Scope 项自动跟踪去向（Rule 26）
- 引入新存储位置的 spec 自动要求旧位置清理步骤（Rule 26 子规则）
- 验证自动要求用户可感知证据（Rule 28）
- 记录 evidence 时如果只写"跑了 pytest"而没附可重跑命令，会出 non-blocking 提示让你补 --command 或在证据里贴完整命令行（Rule 28.3）
- evidence 里引用的每个计数/阈值都要能由计数命令复算，并附原始命中行；优先引用工具自己报告的 `N 条` 行，不要用 `grep -c "<关键词>"` 重数输出（Rule 28.3c）
- 新建的 spec 会自动写 `> Prompt version: 1`，`spec amend` 时自动 bump 到 N+1；老 spec 缺这行时 `doctor` 会提醒补（Rule 47）
- AGENTS.md 中的 `## 阶段强制规范（Phase Gates）` 章节会在 Skill 升级后自动提示更新；`vibe context-refresh` 会自动检查并更新，版本由 `<!-- vibe:phase-gates-version: <hash> -->` 标记跟踪
- 项目级阶段覆盖声明（`## 阶段覆盖声明`）在 `vibe update-agents` 合并时始终保留，项目规则优先于 Skill 默认
- `vibe status`/`next`/`doctor`/`advance` 输出末尾会带 `<!-- vibe:<key>: <value> -->` 标记（如 `next_action`、`gate_verdict`），agent 可以 grep 这些 marker 做结构化解析；不识别 marker 的消费者照常看自然语言（Rule 50）
- type=bug 的 spec 会在创建时自动加 `## 修复范围 (Fix Scope)` 段（已修位置 / 故意不改的相邻位置 / 判断依据），老 spec 缺这节时 `doctor` 会提醒补；目的是防止"bug 改了一处漏改 N 处"的回归（Rule 51）
- `vibe doctor` 会自动检查 Skill 版本：项目记录的版本（旧 `.agents/.skill-version`）vs Skill 当前安装版本（`VERSION`），不一致时出 advisory 提醒你开新 session 或重载 skill（Rule 52）
- `vibe next` / `vibe status` 末尾也会显示 Skill 版本漂移 hint（`<!-- vibe:skill_version: ... -->` marker），agent 跑 next 就能看到 Skill 是不是落后了，不用单独跑 doctor（Rule 52）
- `vibe next` / `vibe status` 末尾会检测工作区未提交改动（`git status --porcelain`），有改动时提示 agent 用 `vibe commit` 而不是裸 `git commit`（`<!-- vibe:uncommitted_work: N files -->` marker，让 agent 知道该提交了）
- `vibe next` / `vibe status` 末尾会列出 `.agents/rules/` 里状态为 `proposed` 的规则（`<!-- vibe:proposed_rules: N -->`）——retro 沉淀后没人评审的规则会卡在这里；决定 `vibe rule-status <project> <stem> adopted` 还是 `abandoned`
- 同上会列出 `> 状态: done|released` 但没写 retro 的 spec（`<!-- vibe:missing_retros: N -->`）——没 retro self_analyze 就看不到失败模式
- 同上会列出 `> 状态: done|released` 但没生成 CHANGELOG 的 spec（`<!-- vibe:missing_changelogs: N -->`）
- commit 是强制两步操作（Rule 53）：第 1 步 `vibe commit` 展示 diff 后退出并写 marker `.agents/.vibe-review-pending`；第 2 步 `vibe commit --reviewed -m '...'` 必须检测到 marker 才允许 commit（缺失 marker 直接退出 6）。Agent 无法合法跳过第 1 步
- `vibe next`/`vibe status`/`vibe doctor` 的 warning 不是"仅供参考"，Agent 必须处理或显式推迟并记录原因（Rule 54）；忽略 warning 等于没看到
- 审查（review）必须引用具体的 diff 观察、spec 条款或验收标准编号，"看起来没问题"不是有效审查（Rule 55）
- bug spec 的"故意不改的相邻位置"应有保护性测试或显式声明"风险已知晓"，`vibe doctor` 会提醒缺失的（Rule 56）
- spec 的读取路径必须标注影响类型（新增/修改/删除），"修改"和"删除"类需要 before-vs-after 验证（Rule 57）
- 改变了已有行为的 retro 必须记录行为变化、影响范围、业务决策和回退方案（Rule 58）
- 三级 verify 模型（fastest → slowest）：`verify_scope`（快速 scoped 验证，适合批量中间 commit）→ `verify`（默认全量，向后兼容）→ `verify_full`（显式全量，`--full-verify` 触发，适合批量最终 commit）
- 批量提交模式：中间 commit 用 `vibe commit --staged --no-verify -m 'task N'`，最终 commit 用 `vibe commit --full-verify -m 'batch done'`；如果项目配了 `verify_scope`，默认 `vibe commit` 就走快速验证
- `vibe commit --paths a.py,b.py -m '...'` 只提交指定文件；`vibe commit --staged -m '...'` 只提交已 stage 的文件（支持一个逻辑单元一个 commit）
- 项目没配 verify 命令时 vibe commit 直接拒绝并提示怎么配；`vibe commit --no-verify` 是显式 escape hatch，建议只在 docs-only 或紧急 hotfix 时用
- 第 2 步 `vibe commit --reviewed` 强制要求 `--review-summary '<文本>'`：空摘要直接退出 7 并打 marker `missing_summary`；非空摘要写入 commit trailer `Review-Summary: <文本>` 让 `git log --grep='^Review-Summary:'` 可审计 Agent 到底有没有读 diff
- `vibe commit --quick` 跳过 review gate 但保留 verify，适合 docs-only 或低风险 chore commit；trailer 为 `Vibe-Commit: quick`，doctor 可识别
- verify 阶段异常时自动 fail-open：打印警告、允许 commit 继续、trailer 加 `Verify-Crash: <ErrorType>`，doctor 可识别
- 老项目升级到新版 Skill：跑 `vibe upgrade <project>`，会自动写 `.agents/.skill-version` 让 Rule 52 开始工作，并诊断 `commands.verify` 是否已配（Rule 53 前置条件）；命令幂等，可重复跑
- 子 spec 全部 done 后自动要求父 spec 意图对账（Rule 29）
- 新 spec 模板自动使用 `AC1`、`AC2`... 显式验收标准编号（Rule 30）
- 记录 verify evidence 时会提示缺失的 AC 引用；medium/high 风险会被门禁检查 AC 覆盖（Rule 30）
- 重要操作前自动检查上下文是否过期（Rule 31）
- 依赖未完成的 spec 自动阻止进入实施（Rule 32）
- 切换任务前自动记录当前 spec 进度（Rule 33，你不需要说"先记一下"）
- 记录命令证据时，如果 `--purpose`/`--configured` 这类会改变证据语义的参数误放在 `--command` 后面，会直接报错并提示顺序（Rule 36）
- 复盘里的 Bug、失败行为或回归结论必须引用证据，或者标注为未复验历史观察（Rule 37）
- 创建 spec 后会显示项目规则来源，并立即输出 draft 校验报告（Rule 38）
- `下一步做什么` 会给出 vendor-neutral 的模型档位建议（lite/standard/strong/review）；具体模型可在项目配置中映射，不配置也能使用（Rule 39）
- UI 需求使用 Open Design、Penpot、Figma、截图或手写 brief 时，会先转换成项目本地 UI 合同；工具输出不能直接当成唯一需求或验收来源，也不能覆盖 AGENTS.md 或项目视觉禁令（Rule 40）
- 新的用户可见 UI 项目在首个实现 spec 前，会先提示产品/UX/UI 设计引导；你明确选择 code-first spike 或非 UI 项目时可以跳过（Rule 41）
- UI 设计反复修改时会自动版本化，不需要你额外说"不要覆盖旧版"；每版有版本号并保留回退目标，影响已计划/实施/验收的 spec 时会走 amend 或 follow-up spec（Rule 42）
- `doctor` 和 `下一步做什么` 会提示 `.agents/` 下陈旧文件数量，但不会自动归档；要执行归档运行 `vibe archive-stale <project_root> --apply`(Rule 45)
- `status` 和 `下一步做什么` 会自动列出停留超过 risk SLA 的 spec(默认 low 72h / medium 24h / high 8h,可在 `workflow.json.stage_stall_sla` 调整),仅提示不阻塞推进(Rule 46)

---

## 十一、分界速查(Skill 核心 vs 项目规则)

如果你不确定某条约束来自 Skill 核心还是项目级约定,先看:

- [skill-vs-project-boundary.md](skill-vs-project-boundary.md) — 通用决策表 + 5 问判断法 + 易混场景
- `Vibe 边界审计` / `Vibe 跑一次 boundary` — 对当前项目跑一次 `vibe.py boundary`

## 十二、最省心的三句话


如果你只记三句，记这三句：

1. **`下一步做什么`** — 随时问，永远不会错
2. **`Vibe 复盘这个问题`** — 做完一个功能后说
3. **`验收一下 xxx`** — 不确定进度时说
