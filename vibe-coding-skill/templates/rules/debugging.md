# 调试规则

## verify-before-fix

修复任何 bug 前，先用 `git blame` / grep 确认“缺失的东西”是否真的缺失：

1. 可能是行为不同而非缺失；假设某函数没被调用时必须 grep 确认。
2. 独立评审用 `git blame` 验证“声称缺失”的组件是否真的缺失，避免 no-op 修复。

反模式：凭直觉“缺 X”就直接加 X。

## poll-loop-audit

修“循环 / 轮询 / 一直报错”类 bug 时，必须 grep 项目内所有定时器源：

1. `setInterval` / `setTimeout` 轮询源逐个审计登录态与终止条件。
2. 统一在事件点（如 401 分支）清所有定时器，比逐个轮询函数加门禁更可靠。
3. 自检：`grep -n "setInterval\|setTimeout" frontend/app.js | grep -iE "poll|timer|pending"`，逐个确认登录失效后是否仍触发。

反模式：只修最显眼的轮询，其他高频轮询继续触发。
