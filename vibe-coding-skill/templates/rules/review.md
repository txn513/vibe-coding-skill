# 独立评审循环规则

## CHANGES_REQUESTED 必须重评审

独立评审返回 CHANGES_REQUESTED 时：

1. **修复后必须重跑独立评审**（fresh session / sub-agent），不能自己宣布“修好了”。
2. 上一轮每条 blocking 都要在下一轮评审中被显式验证。
3. 评审落盘文件记录每轮 verdict（CHANGES_REQUESTED → APPROVED 全过程）。

## 收敛判据：blocking 才拦，nit 不拦

评审循环必须**可收敛**。从第 2 轮起，每条发现必须归类为二者之一：

- **blocking** —— 能指向**可复现的失效路径**、未满足的 AC、正确性/安全/数据丢失缺陷，
  或具体 file:line 的真实行为缺陷。blocking 必须修复。
- **nit** —— 措辞、编号、排序、格式、文档一致性等**无行为影响**的问题。
  nit 记入评审文件，但**不得**阻止 APPROVED。

**本轮 0 条 blocking → verdict 必须为 APPROVED**，并附 nit 清单作为非阻塞后续项。
评审者不得仅凭 nit 返回 CHANGES_REQUESTED。

归类以**证据**为准，不以评审者的严重程度主观判断为准：声称 blocking 但拿不出可复现
失效路径或未满足 AC 的，按定义就是 nit；反之，只要有可复现失效路径，无论修起来多小
都是 blocking，不得降级为 nit。

## 轮次上限

项目若定义了评估轮次上限，达到上限仍未收敛时，Agent **必须显式上报未收敛**
（附未解决的 blocking 清单），不得静默超限继续。静默超限本身就是本条要防的失效模式。

反模式：CHANGES_REQUESTED 后直接 advance——自我宣称的“修好”不是独立验证；
只靠 nit 反复打回——评审循环永远不收敛。
