# 独立评审循环规则

## CHANGES_REQUESTED 必须重评审

独立评审返回 CHANGES_REQUESTED 时：

1. **修复后必须重跑独立评审**（fresh session / sub-agent），不能自己宣布“修好了”。
2. 上一轮每条 blocking 都要在下一轮评审中被显式验证。
3. 评审落盘文件记录每轮 verdict（CHANGES_REQUESTED → APPROVED 全过程）。
4. 评审次数无上限，泄漏/缺陷风险优先于速度。

反模式：CHANGES_REQUESTED 后直接 advance——自我宣称的“修好”不是独立验证。
