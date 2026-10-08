# Rule 71 方案独立评估循环

high / medium-risk spec 的实施计划（plan）在进入 `in-progress` 前，必须经过独立评估循环：

1. 首次生成 plan 时标记 `Plan-Version: v1`。
2. 用独立 agent/session 评估当前版本，结果落盘
   `.agents/reviews/review-<spec>-plan-vN.md`。
3. 评估结论为 APPROVED 且无修改 → 该版本即作为最终方案；APPROVED 结论由
   `.agents/reviews/review-<spec>-plan-vN.md` 记录，不依赖 plan 文件内死状态字段。
4. 评估结论为 CHANGES_REQUESTED → 修改 plan，`Plan-Version` 升为 `vN+1`，
   记录修改摘要，再用独立 session 重评；重复直到 APPROVED 且无修改。
5. 单方案循环上限 5 轮；未收敛必须上报管理员，不得静默跳过。
6. 独立评估必须使用其他 session / sub-agent（当前 Agent 是 Pi 时推荐
   `用 reviewer 评审 <plan path>`；其他 Agent 优先使用自身 subagent，
   无 subagent 时用 `codex exec`），禁止同一 agent 自评。

low-risk plan 不强制此循环；若项目配置 `workflow.json.plan_eval.required: true`，
high/medium 的 advance 到 `in-progress` 会被硬门禁拦截。
