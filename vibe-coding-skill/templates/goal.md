# goal: <goal-id>

> 状态: active
> 目标: <一句话说清这套 spec 要达成什么，≤80 字>
> 创建: <YYYY-MM-DD>

<!--
用法（由 vibe-coding skill 的 gate 读取，opt-in：项目存在 .agents/goals/ 才生效）：

- 只有「≥2 个 spec 属于同一目标」时才建本文件；单 spec 在 spec 头部写 `> 目标归属: 单 spec` 即可。
- 本文件**只存两件事**：目标一句话 + 成员名单。**绝不存进度** ——
  每个 spec 的状态永远以它自己头部的 `> 状态:` 行为准，读取时现算（goal_status.py）。
- 成员变化：新 spec 开工前（advance in-progress）往「规格集合」追加一行；
  拆分时同批把旧名字换成新名字。
- 归档：所有成员状态 ∈ {done, cancelled, superseded} 后，
  1) 把 `> 状态: active` 改成 `> 状态: archived`
  2) `git mv .agents/goals/<goal-id>.md .agents/goals/archive/`
- 复活：`git mv` 回来 + 状态改回 active。
- 不想用本机制：删掉整个 `.agents/goals/` 目录 → gate 的 opt-in 判定不成立 → 自动失效。
-->

## 规格集合

- <spec-name-1>
- <spec-name-2>

## 备注

- <决策台账路径 / 背景链接 / 已知前提>
