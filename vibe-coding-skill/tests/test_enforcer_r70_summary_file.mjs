/**
 * test_enforcer_r70_summary_file.mjs — R70「文件型 summary 让位给 Python 层」的行为固化
 *
 * 用法: node --experimental-strip-types vibe-coding-skill/tests/test_enforcer_r70_summary_file.mjs
 *
 * ⚠️ import 真实现（Skill-R-D-73）；双向断言（只测"该让位"会让无条件 defer 全绿）。
 * ⚠️ RAW / VC / REV 用拼接构造：本文件出现裸字面量会反过来触发自己的门禁。
 *
 * 判据演进（评审两轮）：
 *   r1：命中「flag 在注释里」与「文件型 || 裸提交」→ 加裸提交守卫
 *   r2：守卫仍漏 git -C . commit / bash -c 内层 / 大小写变体
 *       → 改为**结构判据**：切段后只允许唯一动作，且它必须是文件型 step 2
 */
import path from "node:path";
import fs from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import test from "node:test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ENFORCER = path.join(HERE, "..", "pi-extension", "vibe-enforcer.ts");
const MOD = await import(pathToFileURL(ENFORCER).href);
const { r70ShouldDeferToPython } = MOD;

const RAW = ["git", "commit"].join(" ");
const VC = "vibe commit";
const REV = "--reviewed";
const FILE_FORM = VC + ' . -m "fix(x): y" ' + REV + " --review-summary-file f.txt";
const SEP = " ; ";

test("导出存在（防止函数被内联掉导致测试空转）", () => {
  assert.equal(typeof r70ShouldDeferToPython, "function");
});

// ── 该让位 ────────────────────────────────────────────────────────────────────
test("AC1-a 单一文件型 step 2 → 让位", () => {
  assert.equal(r70ShouldDeferToPython(FILE_FORM), true);
});

test("AC1-a2 允许 cd / VAR= 前缀（builder 日常形态）→ 让位", () => {
  const cmd = 'R=/work/x\ncd "$R" && ~/.local/bin/' + FILE_FORM;
  assert.equal(r70ShouldDeferToPython(cmd), true);
});

test("AC1-a3 消息里含单个 & 不算串联 → 让位", () => {
  const cmd = VC + ' . -m "fix: A & B" ' + REV + " --review-summary-file f.txt";
  assert.equal(r70ShouldDeferToPython(cmd), true);
});

// ── 不该让位（含 r1/r2 全部绕过形态）─────────────────────────────────────────
test("AC1-b inline summary → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(VC + " . " + REV + ' --review-summary "x" -m "fix(x): y"'), false);
});

test("AC4 裸提交 → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(RAW + ' -m "fix(x): y"'), false);
});

test("AC1-c step1（无 step2 标志）→ 不让位", () => {
  assert.equal(r70ShouldDeferToPython(VC + ' . --review-summary-file f.txt -m "fix(x): y"'), false);
});

test("等号形态 → 不让位（Python 只认空格形态）", () => {
  assert.equal(r70ShouldDeferToPython(VC + " . " + REV + ' --review-summary-file=rs.txt -m "fix(x): y"'), false);
});

test("r1 decoy：flag 在注释里、执行的是裸提交 → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(RAW + ' -m "fix(x): y" # ' + FILE_FORM), false);
});

test("r1 decoy：文件型 || 裸提交 → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(FILE_FORM + " || " + RAW + ' -m "fix(x): y"'), false);
});

test("r2 decoy：分号后接裸提交 → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(FILE_FORM + SEP + RAW + " --allow-empty"), false);
});

test("r2 decoy：bash -c 内层裸提交 → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(FILE_FORM + SEP + 'bash -c "' + RAW + ' --allow-empty"'), false);
});

test("r2 decoy：大小写变体 → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(FILE_FORM + SEP + "GIT commit --allow-empty"), false);
});

test("r2 decoy：带 -C 的裸提交 → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(FILE_FORM + SEP + "git -C . commit --allow-empty"), false);
});

// ── 调用点结构锁（纯函数测不到 handler 是否调用）──────────────────────────────
const SRC = fs.readFileSync(ENFORCER, "utf8");

test("调用点存在且唯一（删掉 → 本 spec 的 bug 复发）", () => {
  const hits = SRC.match(/if \(r70ShouldDeferToPython\(cmd\)\)/g) || [];
  assert.equal(hits.length, 1, `expected exactly 1 call site, got ${hits.length}`);
});

test("调用点在 isBypass 判定之后（顺序变了会让 bypass 语义漂移）", () => {
  const iBypass = SRC.indexOf('"Documented bypass"');
  const iDefer = SRC.indexOf("if (r70ShouldDeferToPython(cmd))");
  assert.ok(iBypass > 0 && iDefer > iBypass, `bypass=${iBypass} defer=${iDefer}`);
});

test("r3 decoy：单个 & 后台符串联裸提交 → 不让位", () => {
  assert.equal(r70ShouldDeferToPython(FILE_FORM + " & " + RAW + ' -m "fix(x): y"'), false);
});

test("r3 decoy：命令替换 $(…) 藏在参数里 → 不让位", () => {
  const cmd = VC + " . " + REV + ' --review-summary-file $( ' + RAW + " --allow-empty )";
  assert.equal(r70ShouldDeferToPython(cmd), false);
});

test("r3 decoy：反引号替换 → 不让位", () => {
  const cmd = VC + " . " + REV + " --review-summary-file ` " + RAW + " --allow-empty `";
  assert.equal(r70ShouldDeferToPython(cmd), false);
});

test("r3 decoy：子 shell 括号 → 不让位", () => {
  const cmd = "( " + FILE_FORM + " )";
  assert.equal(r70ShouldDeferToPython(cmd), false);
});
