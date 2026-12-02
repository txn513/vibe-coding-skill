/**
 * test_enforcer_r70_summary_file.mjs — R70「文件型 summary」判据的行为固化
 *
 * 用法: node --experimental-strip-types vibe-coding-skill/tests/test_enforcer_r70_summary_file.mjs
 *
 * 判据演进（四轮评审，全部实测；详见 spec §已知漏检）：
 *   r1 子串匹配 cmd → 被注释诈骗 / `||` 串联骗过
 *   r2 加裸提交守卫 → 漏 git -C / bash -c 内层 / 大小写变体
 *   r3 结构判据（切段 + 唯一动作 + 首锚定）→ 漏单个 & 与 $( )
 *   r4 派生字符白名单 + 抹引号 → 漏 "$(raw-commit …)"（双引号内仍执行替换）
 *   **r5 结论：不解析 shell，改为读文件判证据**（与 Python 同源）
 *        —— 本函数从不因「命令里没有别的命令」而放行，因此没有 shell 绕过面。
 *
 * ⚠️ import 真实现（Skill-R-D-73）；readFile 注入以便零副作用测试。
 */
import path from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import test from "node:test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ENFORCER = path.join(HERE, "..", "pi-extension", "vibe-enforcer.ts");
const MOD = await import(pathToFileURL(ENFORCER).href);
const { r70SummaryFileVerdict } = MOD;

const RAW = ["git", "commit"].join(" ");
const VC = "vibe commit";
const REV = "--reviewed";
const ROOT = "/proj";
const WITH_EVIDENCE = "x.js: L1 修复\nSibling-Bug-Scan: grep -rn 'foo' src/ → 2 处，无同类\n";
const WITHOUT = "x.js: L1 修复，语义等价\n";
const readAs = (content) => () => content;
const readThrow = () => { throw new Error("ENOENT"); };

const FILE_CMD = VC + " . -m \"fix(x): y\" " + REV + " --review-summary-file rs.txt";

test("导出存在（防止函数被内联掉导致测试空转）", () => {
  assert.equal(typeof r70SummaryFileVerdict, "function");
});

// ── 正常路径 ──────────────────────────────────────────────────────────────────
test("AC1-a 文件含证据 → pass", () => {
  assert.equal(r70SummaryFileVerdict(FILE_CMD, ROOT, readAs(WITH_EVIDENCE)), "pass");
});

test("AC1-b 无 --review-summary-file → no-file-form（交回 cmd 判据）", () => {
  assert.equal(r70SummaryFileVerdict(VC + " . " + REV + ' --review-summary "x"', ROOT, readAs("")),
    "no-file-form");
});

test("AC1-c 引号包裹的路径也能取到", () => {
  const cmd = VC + " . " + REV + ' --review-summary-file "a b/rs.txt"';
  let seen = "";
  r70SummaryFileVerdict(cmd, ROOT, (p) => { seen = p; return WITH_EVIDENCE; });
  assert.ok(seen.endsWith("a b/rs.txt"), seen);
});

// ── 失败路径（fail-closed）──────────────────────────────────────────────────
test("AC3 文件无证据 → block", () => {
  assert.equal(r70SummaryFileVerdict(FILE_CMD, ROOT, readAs(WITHOUT)), "block");
});

test("AC5 文件读不到 → block（不是放行）", () => {
  assert.equal(r70SummaryFileVerdict(FILE_CMD, ROOT, readThrow), "block");
});

// ── 四轮评审提出的所有 shell 绕过形态：全部不可能 pass ────────────────────────
test("r1/r2/r3/r4 全部绕过形态 → 都不可能是 pass（无证据时一律 block）", () => {
  const shapes = [
    VC + " . " + REV + " --review-summary-file rs.txt ; " + RAW + ' -m "fix(x): y"',
    VC + " . " + REV + " --review-summary-file rs.txt || " + RAW,
    VC + " . " + REV + " --review-summary-file rs.txt & " + RAW,
    VC + " . " + REV + ' --review-summary-file "$(' + RAW + ' --allow-empty)"',
    VC + " . " + REV + " --review-summary-file ` " + RAW + " `",
    RAW + ' -m "fix(x): y" # ' + VC + " . " + REV + " --review-summary-file rs.txt",
    VC + " . " + REV + ' --review-summary-file rs.txt ; bash -c "' + RAW + '"',
  ];
  for (const cmd of shapes) {
    assert.equal(r70SummaryFileVerdict(cmd, ROOT, readAs(WITHOUT)), "block", cmd);
  }
});

test("同样的绕过形态：只要文件里有证据就是 pass（判据对象是文件，不是命令）", () => {
  const cmd = VC + " . " + REV + ' --review-summary-file rs.txt ; ' + RAW;
  assert.equal(r70SummaryFileVerdict(cmd, ROOT, readAs(WITH_EVIDENCE)), "pass");
});

// ── 调用点结构锁（纯函数测不到 handler 是否调用）──────────────────────────────
const SRC = (await import("node:fs")).readFileSync(ENFORCER, "utf8");

test("调用点存在且唯一（删掉 → 本 spec 的 bug 复发）", () => {
  const hits = SRC.match(/r70SummaryFileVerdict\(cmd, projectRoot\)/g) || [];
  assert.equal(hits.length, 1, `expected exactly 1 call site, got ${hits.length}`);
});

test("pass 与 block 两个分支都在（只留 pass = 静默通过）", () => {
  assert.ok(SRC.includes('fileVerdict === "pass"'));
  assert.ok(SRC.includes('fileVerdict === "block"'));
});
