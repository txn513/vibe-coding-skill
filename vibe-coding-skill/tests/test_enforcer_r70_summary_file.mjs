/**
 * test_enforcer_r70_summary_file.mjs — R70「文件型 summary 让位给 Python 层」的行为固化
 *
 * 用法: node --experimental-strip-types vibe-coding-skill/tests/test_enforcer_r70_summary_file.mjs
 *
 * 为什么有这份测试（2026-12-01）：
 *   R70 在扩展层判 `cmd`，而 summary 的推荐载体是 `--reviewed --review-summary-file <path>`
 *   → 证据在文件里、命令里只剩路径 → 「按规范写证据」反而被拦（单日实测 4 次）。
 *   修法：step 2 + 文件型 summary 时让位给 Python 层（commit.py 对 summary 内容判定）。
 *
 * ⚠️ import 真实现（Skill-R-D-73）：复刻 regex 只能证明「我复刻对了」。
 * ⚠️ 双向断言：只测「该让位」时，把条件改成无条件 defer 仍全绿（假绿）。
 * ⚠️ RAW 用拼接构造：本文件若出现裸的 raw-commit 字面量，会反过来触发自己的门禁。
 */
import path from "node:path";
import fs from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import test from "node:test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const MOD = await import(
  pathToFileURL(path.join(HERE, "..", "pi-extension", "vibe-enforcer.ts")).href
);
const { r70ShouldDeferToPython } = MOD;

const RAW = ["git", "commit"].join(" ");  // 拼接：避免本文件被自身门禁误判为一次真实提交

test("导出存在（防止函数被内联掉导致测试空转）", () => {
  assert.equal(typeof r70ShouldDeferToPython, "function");
});

test("AC1-a step2 + 文件型 summary → 让位（本次要修的真实形态）", () => {
  const cmd =
    'vibe commit . --reviewed --review-summary-file .agents/.local/rs.txt -m "fix(guard): 补判据"';
  assert.equal(r70ShouldDeferToPython(cmd), true);
});

test("AC1-b step2 + inline summary → 不让位（cmd 里有正文，原判据对象正确）", () => {
  const cmd = 'vibe commit . --reviewed --review-summary "x.js: L1 修好了" -m "fix(x): y"';
  assert.equal(r70ShouldDeferToPython(cmd), false);
});

test("AC4 raw commit → 不让位（Python 不参与，扩展层必须继续拦）", () => {
  assert.equal(r70ShouldDeferToPython(RAW + ' -m "fix(x): y"'), false);
});

test("AC1-c step1（无 --reviewed）→ 不让位（不进判定）", () => {
  const cmd = 'vibe commit . --review-summary-file .agents/.local/rs.txt -m "fix(x): y"';
  assert.equal(r70ShouldDeferToPython(cmd), false);
});

test("边界 --review-summary-file=path 等号写法也能识别", () => {
  const cmd = 'vibe commit . --reviewed --review-summary-file=rs.txt -m "fix(x): y"';
  assert.equal(r70ShouldDeferToPython(cmd), true);
});

test("边界 命令里只是提到该 flag（不在 step 2 上）→ 不让位", () => {
  const cmd = 'grep -rn "--review-summary-file" docs/ && ' + RAW + ' -m "fix(x): y"';
  assert.equal(r70ShouldDeferToPython(cmd), false);
});

// ── 调用点锁（结构级，不是行为级）────────────────────────────────────────────
// 纯函数测试只能证明「函数算得对」，**抓不到「handler 根本没调用它」**：
// 实测把 `if (r70ShouldDeferToPython(cmd))` 整块删掉 → 上面 7 条全绿（假绿）。
// 真实后果：文件型 summary 退回 `hasScan(cmd)` → 本次 bug 原样复发。
// 行为级锁定需要跑真 handler（要真 pi 进程），见 spec 的端到端证据段；
// 这里用源码断言把「调用点消失」变成红灯，明确接受它是结构断言（R-D-190② 已知漏检）。
const SRC = fs.readFileSync(
  path.join(HERE, "..", "pi-extension", "vibe-enforcer.ts"),
  "utf8",
);

test("调用点存在且唯一（删掉 → 本 spec 的 bug 复发）", () => {
  const hits = SRC.match(/if \(r70ShouldDeferToPython\(cmd\)\)/g) || [];
  assert.equal(hits.length, 1, `expected exactly 1 call site, got ${hits.length}`);
});

test("调用点在 isBypass 判定之后（顺序变了会让 bypass 语义漂移）", () => {
  const iBypass = SRC.indexOf('"Documented bypass"');
  const iDefer = SRC.indexOf("if (r70ShouldDeferToPython(cmd))");
  assert.ok(iBypass > 0 && iDefer > iBypass, `bypass=${iBypass} defer=${iDefer}`);
});
