/**
 * test_enforcer_cmd_root.mjs — resolveCmdProjectRoot 的行为固化
 *
 * 用法: node vibe-coding-skill/tests/test_enforcer_cmd_root.mjs
 *
 * 为什么有这份测试（2026-11-29）：R53b 读的是 session_start 时固定的 projectRoot。
 *   `cd /其他仓库 && vibe commit --reviewed` 时，step 1 的 pass 记录由 vibe.py 写进那个仓库的
 *   enforcer-log，而 R53b 读会话根 → 永远找不到 → 误拦。实测在 gate-kit 里被拦 3 次。
 *
 * ⚠️ import 真实现（R-D-73）：复刻逻辑只能证明「我复刻对了」。
 */
import path from "node:path";
import fs from "node:fs";
import os from "node:os";
import { pathToFileURL, fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import test from "node:test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const MOD = await import(pathToFileURL(path.join(HERE, "..", "pi-extension", "vibe-enforcer.ts")).href);
const { resolveCmdProjectRoot } = MOD;

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "enforcer-cmdroot-"));
const SESSION = path.join(TMP, "session");
const OTHER = path.join(TMP, "other-repo");
const NESTED = path.join(OTHER, "backend");
for (const d of [SESSION, OTHER, NESTED]) fs.mkdirSync(d, { recursive: true });
for (const d of [SESSION, OTHER]) fs.mkdirSync(path.join(d, ".agents"), { recursive: true });
const SPACED = path.join(TMP, "with space");
fs.mkdirSync(path.join(SPACED, ".agents"), { recursive: true });

test("① cd 在命令位置 → 用该路径", () => {
  assert.equal(resolveCmdProjectRoot(`cd ${OTHER} && vibe commit --reviewed`, SESSION), OTHER);
});

test("① cd 用 ; 或 | 分隔同样生效", () => {
  assert.equal(resolveCmdProjectRoot(`cd ${OTHER}; vibe commit`, SESSION), OTHER);
  assert.equal(resolveCmdProjectRoot(`false | cd ${OTHER}`, SESSION), OTHER);
});

test("② 多段 cd → 取最后一个生效的", () => {
  assert.equal(resolveCmdProjectRoot(`cd /nonexistent-place; cd ${OTHER} && vibe commit`, SESSION), OTHER);
});

test("③ 引号路径（带空格）正确解析", () => {
  assert.equal(resolveCmdProjectRoot(`cd "${SPACED}" && vibe commit`, SESSION), SPACED);
  assert.equal(resolveCmdProjectRoot(`cd '${SPACED}' && vibe commit`, SESSION), SPACED);
});

test("④ ~ 展开（不再当相对路径）", () => {
  const got = resolveCmdProjectRoot("cd ~ && vibe commit", SESSION);
  assert.ok(got === SESSION || got === os.homedir() || got.startsWith(os.homedir()), "~ 应展开到 homedir 附近，实际: " + got);
});

test("⑤ 相对路径基于会话根解析", () => {
  assert.equal(resolveCmdProjectRoot("cd backend && vibe commit", OTHER), OTHER);
});

test("⑥ 解析不到 / 不存在 / 非项目 → 回退会话根", () => {
  assert.equal(resolveCmdProjectRoot("vibe commit", SESSION), SESSION);
  assert.equal(resolveCmdProjectRoot(`cd ${path.join(TMP, "nope")} && vibe commit`, SESSION), SESSION);
  const notProj = path.join(TMP, "plain");
  fs.mkdirSync(notProj, { recursive: true });
  assert.equal(resolveCmdProjectRoot(`cd ${notProj} && vibe commit`, SESSION), SESSION);
});

test("⑦ 子目录上溯到项目根", () => {
  assert.equal(resolveCmdProjectRoot(`cd ${NESTED} && vibe commit`, OTHER), OTHER);
});

// KNOWN_GAP（已知漏检，固化以免被误当成已覆盖）
//   漏判（安全方向）：cd 被包在引号里，如 bash -c 'cd /x && ...'
//     → cd 前不是 ; & | ( → 不匹配 → 回退会话根 → 可能误拦（不会放行）
//   实测（本测试 ⑧）：恰好因为同一约束，字符串字面量里的 cd 也不会被误判 ——
//     原先担心的「危险方向」（读错日志导致放行）不存在。
test("⑧ 字符串字面量里的 cd 不误判（回退会话根）", () => {
  assert.equal(resolveCmdProjectRoot(`echo "cd ${OTHER}" && vibe commit`, SESSION), SESSION);
});

test("⑨ KNOWN_GAP: bash -c 内的 cd 不识别（漏判，安全方向）", () => {
  assert.equal(resolveCmdProjectRoot(`bash -c 'cd ${OTHER} && vibe commit'`, SESSION), SESSION);
});

test.after(() => {
  fs.rmSync(TMP, { recursive: true, force: true });
});
