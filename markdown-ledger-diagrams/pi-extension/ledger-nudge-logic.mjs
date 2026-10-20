/**
 * ledger-nudge-logic.mjs — ledger-nudge 的**纯逻辑**（.ts 与测试共用同一份 ✓ 零漂移 ✓）
 *
 * 为什么单独一个 .mjs ✗：node 不能直接 import .ts ✓ → 逻辑放这里 ✓ 测试可以直接 import ✓
 * （原方案「从 .ts 源码里 eval 抽函数」实测太脆：TS 类型标注一改就崩 ✗）
 */
export const NUDGE_EVERY = 3;
export const COOLDOWN_MS = 10 * 60 * 1000;

/**
 * 该不该提醒 ✓
 * @param {number} touched      本会话已改的代码文件数
 * @param {boolean} ledgerTouched 台账/图是否已动（动了 = 不欠 ✓）
 * @param {number} lastNudge    上次提醒时间戳（ms）
 * @param {number} now          现在（ms）
 * @param {number} cooldown     冷却（ms）
 * @returns {boolean}
 */
export function shouldNudge(touched, ledgerTouched, lastNudge, now, cooldown = COOLDOWN_MS) {
  if (ledgerTouched) return false; // 台账已动 → 不欠 → 不提醒 ✓
  if (touched === 0 || touched % NUDGE_EVERY !== 0) return false; // 只在 3 / 6 / 9… 提醒
  return now - lastNudge >= cooldown; // 冷却期内不骚扰
}

/** 路径分类 ✓（纯逻辑，便于单测） */
export function classifyPath(rel, codePaths) {
  const p = String(rel || "").split("\\").join("/");
  if (p.startsWith(".agents/notes/") || p.startsWith("docs/diagrams/") || p === ".agents/markdown-ledger.json") {
    return "ledger";
  }
  if ((codePaths || []).some((c) => p.startsWith(String(c)))) return "code";
  return "other";
}
