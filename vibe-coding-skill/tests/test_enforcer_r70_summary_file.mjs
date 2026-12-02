/**
 * test_enforcer_r70_summary_file.mjs — R70「vibe 路径交给 Python」的职责固化
 *
 * 用法: node --experimental-strip-types vibe-coding-skill/tests/test_enforcer_r70_summary_file.mjs
 *
 * 演进（五轮评审，全部实测；完整表在 spec §已知漏检）：
 *   r1 子串匹配 cmd、r2 裸提交守卫、r3 结构判据、r4 派生字符白名单、r5 读 summary 文件
 *   —— 每一次都被证明可绕过，共同根因：**从命令文本推断「这次到底有没有被真正检查」不可完备**
 *      （注释里的 flag 会被当真、`$( )` 在双引号内照样执行）。
 * 终版：`vibe commit` 路径**整体交给 Python**（按 summary 内容判 rc=9，inline/文件两种形态都正确）；
 *       扩展层只保留裸提交分支的 cmd 判据（Python 不参与那条路）。
 *
 * ⚠️ import 真实现（Skill-R-D-73）；断言必须双向（只测「该放行」时删掉分支仍全绿）。
 */
import path from "node:path";
import fs from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import test from "node:test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ENFORCER = path.join(HERE, "..", "pi-extension", "vibe-enforcer.ts");
const SRC = fs.readFileSync(ENFORCER, "utf8");
const RAW = ["git", "commit"].join(" ");

// 复刻 handler 里两条既有判据（与实现同源：直接读源码里的正则字面量会漏改，
// 所以这里断言的是「分支结构与顺序」，而不是再写一遍匹配逻辑）
test("终版分支存在：非裸提交 → 交给 Python", () => {
  assert.ok(SRC.includes('if (!isRawGitCommit) {'));
  assert.ok(SRC.includes('"vibe commit path — Python gate judges summary"'));
});

test("交付 Python 的分支在 hasScan 判据之前（顺序反了 = 永远走不到）", () => {
  const iHandOff = SRC.indexOf('"vibe commit path — Python gate judges summary"');
  const iHasScan = SRC.indexOf("const hasScan =");
  assert.ok(iHandOff > 0 && iHasScan > iHandOff, `handOff=${iHandOff} hasScan=${iHasScan}`);
});

test("裸提交分支仍保留 cmd 判据（Python 不参与那条路）", () => {
  assert.ok(SRC.includes("const isRawGitCommit ="));
  assert.ok(SRC.includes("const hasScan ="));
});

test("已删掉全部「解析命令文本 → 放行」的函数（回归探针：删干净才没有绕过面）", () => {
  for (const gone of ["r70ShouldDeferToPython", "r70SummaryFileVerdict", "hasRawGitCommit"]) {
    assert.equal(SRC.includes(gone), false, `${gone} should be gone`);
  }
});

test("没有从命令文本里取 summary 文件路径的代码（r5 的绕过面）", () => {
  assert.equal(/--review-summary-file[^/]*\.match\(/.test(SRC), false);
  assert.equal(SRC.includes("readFileSync(abs"), false);
});

// ── 行为层：Python 侧必须真的接住（本文件只验证契约存在，实跑在 pytest）────────
test("pytest 侧存在文件型与 inline 两种形态的 R70 用例（跨层契约）", () => {
  const py = fs.readFileSync(path.join(HERE, "test_workflow.py"), "utf8");
  assert.ok(py.includes("test_bug_fix_requires_sibling_scan"));
  assert.ok(py.includes("test_bug_fix_summary_file_form"));
});
