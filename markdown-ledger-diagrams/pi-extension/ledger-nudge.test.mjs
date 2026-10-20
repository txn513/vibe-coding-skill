/**
 * ledger-nudge 测试 ✓（纯逻辑部分 ✓）
 *
 * 跑法：node .pi/extensions/ledger-nudge.test.mjs
 * ⚠️ 诚实 ✗：这里只覆盖纯函数 ✓；**接线**（pi 是否加载 / event.input.path 真实形状 / ctx.ui.notify 可用）
 *    只能 reload pi 后实际改 3 个代码文件验证 ✓（R-D-229：纯函数绿只证明一半 ✗）
 */
import assert from "node:assert";
import { shouldNudge, classifyPath, NUDGE_EVERY, COOLDOWN_MS } from "./ledger-nudge-logic.mjs";

let n = 0;
const t = (label, fn) => {
  fn();
  n++;
  console.log(`  ✓ ${label}`);
};
const CD = COOLDOWN_MS;

t("第 3 个代码文件 + 台账未动 + 无冷却 → 提醒 ✓", () => assert.equal(shouldNudge(3, false, 0, 1_000_000, CD), true));
t("第 1 个文件 → 不提醒（太吵 ✗）", () => assert.equal(shouldNudge(1, false, 0, 1_000_000, CD), false));
t("第 2 个文件 → 不提醒", () => assert.equal(shouldNudge(2, false, 0, 1_000_000, CD), false));
t(`第 ${NUDGE_EVERY * 2} 个文件 → 再提醒一次`, () => assert.equal(shouldNudge(NUDGE_EVERY * 2, false, 0, 1_000_000, CD), true));
t("台账已动 → 永不提醒 ✓", () => assert.equal(shouldNudge(3, true, 0, 1_000_000, CD), false));
t("冷却期内（1min）→ 不重复骚扰 ✓", () => assert.equal(shouldNudge(3, false, 1_000_000, 1_000_000 + 60_000, CD), false));
t("冷却到点（10min）→ 可以提醒 ✓", () => assert.equal(shouldNudge(3, false, 1_000_000, 1_000_000 + CD, CD), true));
t("0 个文件 → 不提醒 ✓", () => assert.equal(shouldNudge(0, false, 0, 1_000_000, CD), false));

const CPS = ["backend/app/", "frontend/"];
t("代码路径 → code ✓", () => assert.equal(classifyPath("backend/app/api.py", CPS), "code"));
t("台账路径 → ledger ✓", () => assert.equal(classifyPath(".agents/notes/x-DECISIONS.md", CPS), "ledger"));
t("图路径 → ledger ✓", () => assert.equal(classifyPath("docs/diagrams/a/01.mmd", CPS), "ledger"));
t("配置本身 → ledger ✓", () => assert.equal(classifyPath(".agents/markdown-ledger.json", CPS), "ledger"));
t("Windows 反斜杠也认 ✓", () => assert.equal(classifyPath("frontend\\app.js", CPS), "code"));
t("其它文件 → other ✓（不计数 ✗）", () => assert.equal(classifyPath("README.md", CPS), "other"));
t("空 codePaths → 全 other ✓（项目没配就静默 ✗）", () => assert.equal(classifyPath("frontend/app.js", []), "other"));

console.log(`── ${n}/${n} 通过`);
console.log("  ⚠️ 接线未覆盖（必须 reload pi 后用真改动验 ✓）：pi 加载本扩展 / event.input.path / ctx.ui.notify");
