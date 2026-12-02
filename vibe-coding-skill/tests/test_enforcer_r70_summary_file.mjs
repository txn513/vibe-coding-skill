/**
 * test_enforcer_r70_summary_file.mjs — R70「交付 Python」判据的行为固化
 *
 * 用法: node --experimental-strip-types vibe-coding-skill/tests/test_enforcer_r70_summary_file.mjs
 *
 * 六轮评审演进（全部实测，完整表见 spec §已知漏检）：
 *   r1 子串匹配 / r2 裸提交守卫 / r3 结构判据 / r4 派生字符白名单 / r5 读 summary 文件
 *   / r6 直接按「非裸提交」交付 —— 每版都被绕过或引入回归。
 * 终版：交付 Python 需要**三个条件同时成立**，任一不成立就走会 block 的老判据。
 *
 * ⚠️ import 真实现（Skill-R-D-73）；断言双向。
 */
import path from "node:path";
import fs from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import test from "node:test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ENFORCER = path.join(HERE, "..", "pi-extension", "vibe-enforcer.ts");
const SRC = fs.readFileSync(ENFORCER, "utf8");
const { r70DelegateToPython } = await import(pathToFileURL(ENFORCER).href);

const RAW = ["git", "commit"].join(" ");
const VC = "vibe commit";
const REV = "--reviewed";
const FILE_FORM = VC + ' . -m "fix(x): y" ' + REV + " --review-summary-file f.txt";

test("导出存在", () => assert.equal(typeof r70DelegateToPython, "function"));

// ── 该交付（Python 会判 summary，两种形态都正确）──────────────────────────────
test("标准文件型 step2 → 交付", () => assert.equal(r70DelegateToPython(FILE_FORM), true));
test("cd / VAR 前缀 → 交付", () => {
  assert.equal(r70DelegateToPython('R=/w\ncd "$R" && ~/.local/bin/' + FILE_FORM), true);
});
test("inline summary → 交付（Python 判其内容）", () => {
  assert.equal(r70DelegateToPython(VC + " . " + REV + ' --review-summary "x.js: L1"'), true);
});

// ── 不该交付（落回只会 block 的老判据）───────────────────────────────────────
test("裸提交 → 不交付", () => assert.equal(r70DelegateToPython(RAW + ' -m "fix(x): y"'), false));
test("r6：git -C . commit 后跟注释里的 step2 → 不交付", () => {
  assert.equal(r70DelegateToPython("git -C . " + ["commit"].join("") + ' -m "fix: x" # ' + VC + " " + REV), false);
});
test("r6 变体：注释里的 step2 + 裸提交 → 不交付", () => {
  assert.equal(r70DelegateToPython(RAW + ' -m "fix: x" # ' + VC + " " + REV), false);
});
test("只有注释里有 step2（没有真命令）→ 不交付", () => {
  assert.equal(r70DelegateToPython("true # " + VC + " " + REV), false);
});
test("命令替换 $( ) → 不交付", () => {
  assert.equal(r70DelegateToPython(VC + " " + REV + " --review-summary-file $(" + RAW + ")"), false);
});
test("反引号替换 → 不交付", () => {
  assert.equal(r70DelegateToPython(VC + " " + REV + " --review-summary-file `" + RAW + "`"), false);
});
test("r2：bash -c 内层裸提交 → 不交付", () => {
  assert.equal(r70DelegateToPython(VC + " " + REV + ' --review-summary-file f ; bash -c "' + RAW + '"'), false);
});
test("r1：文件型 || 裸提交 → 不交付", () => {
  assert.equal(r70DelegateToPython(FILE_FORM + " || " + RAW), false);
});
test("r3：单个 & 串联裸提交 → 不交付", () => {
  assert.equal(r70DelegateToPython(FILE_FORM + " & " + RAW), false);
});
test("step1（无 step2 标志）→ 不交付", () => {
  assert.equal(r70DelegateToPython(VC + " . --review-summary-file f.txt -m \"fix(x): y\""), false);
});

// ── 结构契约 ──────────────────────────────────────────────────────────────────
test("交付点位于 hasScan 判据之前", () => {
  const iHandOff = SRC.indexOf('"vibe commit path — Python gate judges summary"');
  const iHasScan = SRC.indexOf("const hasScan =");
  assert.ok(iHandOff > 0 && iHasScan > iHandOff, `handOff=${iHandOff} hasScan=${iHasScan}`);
});
test("裸提交兜底仍在", () => {
  assert.ok(SRC.includes("const isRawGitCommit ="));
  assert.ok(SRC.includes("const hasScan ="));
});
test("已删净前两版放行函数", () => {
  for (const gone of ["r70ShouldDeferToPython", "r70SummaryFileVerdict", "hasRawGitCommit"]) {
    assert.equal(SRC.includes(gone), false, `${gone} should be gone`);
  }
});
test("pytest 侧两种形态的 R70 用例都在", () => {
  const py = fs.readFileSync(path.join(HERE, "test_workflow.py"), "utf8");
  assert.ok(py.includes("test_bug_fix_requires_sibling_scan"));
  assert.ok(py.includes("test_bug_fix_summary_file_form"));
});

// ── r7 评审提出的两条（含「-m 里塞 step2 字样」与进程替换）────────────────────
test("r7 decoy：裸提交的 -m 参数里塞 step2 字样 → 不交付", () => {
  const cmd = RAW + ' -m "fix: parser" -m "note: ' + VC + " " + REV + '"';
  assert.equal(r70DelegateToPython(cmd), false);
});

test("r7 decoy：进程替换 <( ) 里的裸提交 → 不交付", () => {
  const cmd = VC + " " + REV + " --review-summary-file <(" + RAW + " -m x)";
  assert.equal(r70DelegateToPython(cmd), false);
});

test("r7 decoy：动作不以 vibe 开头（前面挂别的命令）→ 不交付", () => {
  assert.equal(r70DelegateToPython("echo hi " + FILE_FORM), false);
});

test("r7 decoy：动作里带输出重定向 → 不交付", () => {
  assert.equal(r70DelegateToPython(FILE_FORM + " > out.txt"), false);
});

test("r8 decoy：参数展开 ${PATH:+--quick}（伪装逃避开关）→ 不交付", () => {
  const cmd = VC + " . " + REV + ' --review-summary-file f.txt -m "fix: x" "${PATH:+--qu}${PATH:+ick}"';
  assert.equal(r70DelegateToPython(cmd), false);
});
