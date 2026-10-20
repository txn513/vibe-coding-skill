/**
 * ledger-nudge.ts — 台账/图门禁的**早期提醒**（pi 专属 ✓ 别的 Agent 没这段也不影响 ✓）
 *
 * ## 为什么要有它（2026-10-19 用户提出）
 *
 * 「pre-commit 有点太晚了。有些时候我可能开发了很多代码，但是都没有提交，这个时候怎么办？」
 *
 * commit 那道门禁**最终**会拦 ✓，但代价是：改动已经很大 → 要么返工，要么草草写一句
 * `Policy-No-Change` 糊过去 ✗。本扩展把「你欠了台账」这件事**提前**告诉你 ✓。
 *
 * ## 机制（纯提醒 ✗ 永不拦截 ✗）
 *
 * `tool_call` 里看 `write` / `edit`：
 *   · 路径落在项目 `.agents/markdown-ledger.json` 的 `code_paths` 下 → 记一个「代码文件」
 *   · 路径落在 `.agents/notes/` 或 `docs/diagrams/` → 认为「台账已动」→ 从此本会话不再提醒
 *   · 改到第 3 / 6 / 9… 个代码文件、且冷却 ≥10min → `ctx.ui.notify(..., "warning")` **一次**
 *
 * ## 已知限制（R-D-190 ② 必须写出来 ✗）
 *
 *   ① **只覆盖 pi** —— Claude Code / Cursor / Codex 里没有本扩展 ✗（那边的下限是 skill 的钩子 ✓）
 *   ② **只认 `write` / `edit`** —— 用 `bash`（`sed -i` / `cat >`）改代码**不计入** ✗
 *   ③ **只按文件数** —— 不知道改动大小，也不知道「这次改动是否涉及政策」✗
 *   ④ 项目里没有 `.agents/markdown-ledger.json` → **完全静默** ✗（不影响没用本 skill 的项目 ✓）
 *   ⑤ 扩展要 **pi reload / 重启** 才加载 ✓（新写的当天不生效 ✗—— 2026-10-16 R-D-231 踩过）
 *
 * 逃生舱：`LEDGER_NUDGE=off`（读的是 **pi 进程**的 env ✓ 不是单条命令 ✓）
 */
import fs from "node:fs";
import path from "node:path";
import { shouldNudge, classifyPath } from "./ledger-nudge-logic.mjs";   // ✓ 纯逻辑单独一份 → 测试直接 import（零漂移 ✓）

/** 向上找带 .agents/ 的项目根（全局扩展必须自己找 ✓） */
function projectRootOf(start: string): string | null {
  let dir = path.resolve(start);
  for (let i = 0; i < 40; i++) {
    if (fs.existsSync(path.join(dir, ".agents"))) return dir;
    const up = path.dirname(dir);
    if (up === dir) return null;
    dir = up;
  }
  return null;
}

/** 本项目的 code_paths；没配置（= 没用这个 skill）→ null */
function codePathsOf(root: string): string[] | null {
  const p = path.join(root, ".agents", "markdown-ledger.json");
  if (!fs.existsSync(p)) return null;
  try {
    const cfg = JSON.parse(fs.readFileSync(p, "utf8"));
    return Array.isArray(cfg?.code_paths) ? cfg.code_paths.map(String) : [];
  } catch {
    return null;
  }
}

export default function activate(pi: any) {
  let touched = new Set<string>();
  let ledgerTouched = false;
  let lastNudge = 0;
  const cfgCache = new Map<string, string[] | null>();
  const disabled = () => String(process.env.LEDGER_NUDGE || "").toLowerCase() === "off";

  pi.on("session_start", async () => {
    touched = new Set<string>();
    ledgerTouched = false;
    lastNudge = 0;
    cfgCache.clear();
  });

  pi.on("tool_call", async (event: any, ctx: any) => {
    if (disabled()) return;
    const tool = String(event?.toolName ?? "");
    if (tool !== "write" && tool !== "edit") return;
    const raw = String(event?.input?.path ?? event?.input?.file_path ?? "");
    if (!raw) return;

    const base = String(ctx?.cwd || process.cwd());
    const root = projectRootOf(base);
    if (!root) return;
    if (!cfgCache.has(root)) cfgCache.set(root, codePathsOf(root));
    const cps = cfgCache.get(root);
    if (!cps || cps.length === 0) return; // 没配置 / code_paths 空 → 静默 ✗

    const abs = path.isAbsolute(raw) ? raw : path.join(base, raw);
    const rel = path.relative(root, abs).split(path.sep).join("/");

    const kind = classifyPath(rel, cps);
    if (kind === "ledger") {
      ledgerTouched = true;
      return;
    }
    if (kind !== "code") return;

    touched.add(rel);
    if (shouldNudge(touched.size, ledgerTouched, lastNudge, Date.now())) {
      lastNudge = Date.now();
      try {
        ctx?.ui?.notify?.(
          `⚠️ 已改 ${touched.size} 个代码文件、台账/图未动 → 记得同批改台账，或提交写 Policy-No-Change: <理由>（别等 commit 才发现）`,
          "warning",
        );
      } catch {
        /* notify 不可用时静默 ✓ 不影响主流程 */
      }
    }
  });
}
