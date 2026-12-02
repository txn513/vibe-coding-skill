import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

interface EnforceRule {
  id: string;
  hook: string;
  action: string;
  tool?: string;
  match?: string;
  message?: string;
  _compiledRegex?: RegExp;
}

// Serious consequence warning - appended to every block reason.
// Design intent: make the agent understand that bypassing rules = wasted work.
const BLOCK_CONSEQUENCE =
  "\n\n⚠️ 铁律: 不按规范走 = 用户打回重写。绕过门禁写出来的代码白写，" +
  "因为用户验收时会拒绝。不要试图绕过，按规范来才是最短路径。";

function blockWithWarning(reason: string): { block: true; reason: string } {
  return { block: true, reason: reason + BLOCK_CONSEQUENCE };
}

function findSkillPath(cwd: string): string | null {
  const candidates: string[] = [];
  candidates.push(path.join(process.env.HOME || "", ".pi", "agent", "skills", "vibe-coding", "SKILL.md"));
  candidates.push(path.join(process.env.HOME || "", ".agents", "skills", "vibe-coding", "SKILL.md"));
  candidates.push(path.join(cwd, ".pi", "skills", "vibe-coding", "SKILL.md"));
  candidates.push(path.join(cwd, ".agents", "skills", "vibe-coding", "SKILL.md"));
  const extDir = __dirname;
  candidates.push(path.join(extDir, "..", "SKILL.md"));

  for (const c of candidates) {
    try { if (fs.existsSync(c)) return c; } catch {}
  }
  return null;
}

function findProjectRoot(cwd: string): string {
  let current = path.resolve(cwd);
  for (let i = 0; i < 10; i++) {
    if (fs.existsSync(path.join(current, ".agents"))) return current;
    const parent = path.dirname(current);
    if (parent === current) break;
    current = parent;
  }
  return cwd;
}

function getInProgressBugFixSpecNames(projectRoot: string): string[] {
  const names: string[] = [];
  const specsDir = path.join(projectRoot, ".agents", "specs");
  try {
    if (!fs.existsSync(specsDir)) return names;
    for (const entry of fs.readdirSync(specsDir)) {
      if (!entry.endsWith(".md") || entry.endsWith("-amendments.md")) continue;
      const content = fs.readFileSync(path.join(specsDir, entry), "utf-8");
      if (/^>\s*状态:\s*in-progress/m.test(content) &&
          /^>\s*类型:\s*(bug-fix|bug)\b/mi.test(content)) {
        names.push(entry.slice(0, -3));
      }
    }
  } catch {}
  return names;
}

function parseEnforceComments(content: string, projectRoot: string): EnforceRule[] {
  const rules: EnforceRule[] = [];
  const regex = /<!--\s*ENFORCE:\s*([^>]+)\s*-->/g;
  let m: RegExpExecArray | null;
  while ((m = regex.exec(content)) !== null) {
    const raw = m[1].trim();
    const pairs = raw.split(",").map((p) => p.trim());
    const rule: Partial<EnforceRule> = {};
    for (const pair of pairs) {
      const eq = pair.indexOf("=");
      if (eq < 0) continue;
      const key = pair.slice(0, eq).trim();
      const val = pair.slice(eq + 1).trim();
      (rule as Record<string, string>)[key] = val;
    }
    if (rule.id && rule.hook && rule.action) {
      rules.push(rule as EnforceRule);
      // R6.10: regex compile 检测，防静默 skip
      if (rule.match) {
        try {
          new RegExp(rule.match);
        } catch (e) {
          const msg = `[FATAL] ENFORCE rule ${rule.id} match regex invalid: ${e instanceof Error ? e.message : String(e)}`;
          console.error(msg);
          appendEnforcerLog(projectRoot, rule.id, "error", "", msg);
        }
      }
    } else {
      console.warn("[vibe-enforcer] Skipped malformed ENFORCE rule:", raw);
    }
  }
  return rules;
}

// ── Real enforcement helpers ─────────────────────────────

function checkReviewerIdentity(projectRoot: string, _specName: string): { ok: boolean; detail: string } {
  try {
    const activityFile = path.join(projectRoot, ".agents", "activity.md");
    if (!fs.existsSync(activityFile)) return { ok: true, detail: "No activity.md" };
    const content = fs.readFileSync(activityFile, "utf-8");
    const lines = content.split("\n");
    let lastBuilder = "", lastReviewer = "";
    for (const line of lines) {
      if (line.includes("Actor:")) {
        const actorMatch = line.match(/Actor:\s*(\S+)/);
        const roleMatch = line.match(/Role:\s*(\S+)/);
        if (actorMatch && roleMatch) {
          if (roleMatch[1] === "builder") lastBuilder = actorMatch[1];
          if (roleMatch[1] === "reviewer") lastReviewer = actorMatch[1];
        }
      }
    }
    if (!lastBuilder || !lastReviewer) return { ok: true, detail: "Missing records" };
    if (lastBuilder === lastReviewer) {
      return { ok: false, detail: `Builder (${lastBuilder}) = Reviewer (${lastReviewer})` };
    }
    return { ok: true, detail: `${lastBuilder} != ${lastReviewer}` };
  } catch (e) {
    return { ok: true, detail: `Error: ${e}` };
  }
}

function checkVerifyCommands(projectRoot: string): { ok: boolean; detail: string } {
  try {
    const workflowPath = path.join(projectRoot, ".agents", "workflow.json");
    if (!fs.existsSync(workflowPath)) return { ok: true, detail: "No workflow.json" };
    const workflow = JSON.parse(fs.readFileSync(workflowPath, "utf-8"));
    const commands = workflow?.commands?.verify || [];
    if (commands.length === 0) return { ok: false, detail: "No verify commands" };
    return { ok: true, detail: `${commands.length} commands` };
  } catch (e) {
    return { ok: true, detail: `Error: ${e}` };
  }
}

function checkPerACMapping(projectRoot: string, _specName: string): { ok: boolean; detail: string } {
  try {
    const evidenceDir = path.join(projectRoot, ".agents", "evidence");
    if (!fs.existsSync(evidenceDir)) return { ok: true, detail: "No evidence dir" };
    const files = fs.readdirSync(evidenceDir);
    let missingAC = 0;
    for (const f of files) {
      if (!f.endsWith(".md")) continue;
      const content = fs.readFileSync(path.join(evidenceDir, f), "utf-8");
      if (!content.includes("AC") && !content.includes("Acceptance Criteria")) {
        missingAC++;
      }
    }
    if (missingAC > 0) return { ok: false, detail: `${missingAC} evidence files lack AC mapping` };
    return { ok: true, detail: "All evidence has AC mapping" };
  } catch (e) {
    return { ok: true, detail: `Error: ${e}` };
  }
}

function checkPromptVersion(projectRoot: string, _specName: string): { ok: boolean; detail: string } {
  try {
    const specsDir = path.join(projectRoot, ".agents", "specs");
    if (!fs.existsSync(specsDir)) return { ok: true, detail: "No specs dir" };
    const files = fs.readdirSync(specsDir).filter(f => f.endsWith(".md"));
    let outdated = 0;
    for (const f of files) {
      const content = fs.readFileSync(path.join(specsDir, f), "utf-8");
      if (content.includes("Prompt version") && !content.includes("Prompt version: ")) {
        outdated++;
      }
    }
    if (outdated > 0) return { ok: false, detail: `${outdated} specs lack Prompt version` };
    return { ok: true, detail: "All specs have Prompt version" };
  } catch (e) {
    return { ok: true, detail: `Error: ${e}` };
  }
}

function checkRetroItems(projectRoot: string): { ok: boolean; detail: string } {
  try {
    const retrosDir = path.join(projectRoot, ".agents", "retros");
    if (!fs.existsSync(retrosDir)) return { ok: true, detail: "No retros dir" };
    const files = fs.readdirSync(retrosDir).filter(f => f.endsWith(".md"));
    let openItems = 0;
    for (const f of files) {
      const content = fs.readFileSync(path.join(retrosDir, f), "utf-8");
      const matches = content.match(/- \[ \].*action item/gi);
      if (matches) openItems += matches.length;
    }
    if (openItems > 0) return { ok: false, detail: `${openItems} open action items` };
    return { ok: true, detail: "All action items terminal" };
  } catch (e) {
    return { ok: true, detail: `Error: ${e}` };
  }
}

function checkCallSites(projectRoot: string): { ok: boolean; detail: string } {
  try {
    const workflowPath = path.join(projectRoot, ".agents", "workflow.json");
    if (!fs.existsSync(workflowPath)) return { ok: true, detail: "No workflow.json" };
    const workflow = JSON.parse(fs.readFileSync(workflowPath, "utf-8"));
    const checks = workflow?.commands?.call_site_check || [];
    if (checks.length === 0) return { ok: true, detail: "call_site_check not configured (optional)" };
    return { ok: true, detail: `${checks.length} call-site checks configured` };
  } catch (e) {
    return { ok: true, detail: `Error: ${e}` };
  }
}

// ── Handlers ─────────────────────────────────────────────


function checkOverrideSession(projectRoot: string): { ok: boolean; detail: string } {
  try {
    const sessionFile = process.env.PI_SESSION_FILE || "";
    const sessionId = process.env.PI_SESSION_ID || "";
    let currentSession = "";
    if (sessionFile) {
      const basename = path.basename(sessionFile);
      const parts = basename.split("_");
      if (parts.length >= 2) currentSession = parts[parts.length - 1].replace(".jsonl", "");
    }
    if (!currentSession && sessionId) currentSession = sessionId;
    if (!currentSession) return { ok: true, detail: "No session context, gate skipped" };
    const activityFile = path.join(projectRoot, ".agents", "activity.md");
    if (!fs.existsSync(activityFile)) return { ok: true, detail: "No activity.md" };
    const actContent = fs.readFileSync(activityFile, "utf-8");
    const lines = actContent.split("\n");
    let lastOverrideActor = "";
    for (const line of lines) {
      if (line.includes("override_approver")) {
        const actorMatch = line.match(/Actor:\s*(\S+)/);
        if (actorMatch) lastOverrideActor = actorMatch[1];
      }
    }
    if (!lastOverrideActor) return { ok: true, detail: "No override_approver found" };
    if (lastOverrideActor === currentSession) {
      return { ok: false, detail: "Self-override: actor " + lastOverrideActor + " = current session" };
    }
    return { ok: true, detail: "Override actor " + lastOverrideActor + " != session " + currentSession };
  } catch (e) {
    return { ok: true, detail: "Error: " + e };
  }
}


/** 从命令文本解析出「这条命令实际在哪个项目里跑」。
 *
 * 问题（2026-11-26 实测）：R53b 的 step-1 检查读的是 `session_start` 时固定的
 * `projectRoot`（= 会话 cwd）。但当命令是 `cd /其他仓库 && vibe commit ...` 时：
 *   - step 1 的 pass 记录由 vibe.py 写进**那个仓库**的 .agents/enforcer-log.md（正确）
 *   - 而 R53b 仍读会话根的日志 → 找不到 → **误拦**
 * 实测：在 gate-kit 里改代码提交时，被「必须先跑 step 1」拦住，而 step 1 明明跑过。
 *
 * 修法：从命令里解析 `cd <path>`（支持引号/半引号/括号），取**最后一个**生效的 cd，
 * 用它定位项目根；解析不到则用会话根（保持原有行为）。
 */
export function resolveCmdProjectRoot(cmd: string, sessionProjectRoot: string): string {
  // 只认「命令级」的 cd：行首、或在 ; & | ( 之后
  const re = /(?:^|[;&|(]\s*)cd\s+(?:"([^"]+)"|'([^']+)'|([^\s;&|)]+))/g;
  let target = "";
  let m: RegExpExecArray | null;
  while ((m = re.exec(cmd)) !== null) {
    const t = m[1] || m[2] || m[3] || "";
    if (t) target = t; // 取最后一个生效的
  }
  if (!target) return sessionProjectRoot;

  let expanded = target;
  if (target === "~" || target.startsWith("~/")) {
    expanded = path.join(os.homedir(), target.slice(1));
  } else if (!path.isAbsolute(target)) {
    expanded = path.resolve(sessionProjectRoot, target);
  }
  try {
    if (!fs.existsSync(expanded)) return sessionProjectRoot;
    const resolved = findProjectRoot(expanded);
    return fs.existsSync(path.join(resolved, ".agents")) ? resolved : sessionProjectRoot;
  } catch {
    return sessionProjectRoot;
  }
}

/**
 * R70 是否应「让位给 Python 层」。
 *
 * 起因（2026-12-01 实测）：R70 的判据读 `cmd`（bash 命令文本），而 review-summary 的
 * 推荐载体是 `--review-summary-file <path>` —— 证据在**文件里**，命令里只剩路径。
 * 结果「按规范写证据」反而被拦（单日实测 4 次），只有把关键词塞进 `-m` 才通过。
 *
 * Python 侧 `commit.py:2068-2101` 是**同一检查、正确对象**（对 `summary` 内容做 re.search，
 * 由 `--review-summary-file` 读入），且只在 step 2 执行。所以文件型 summary 这一形态上，
 * 判定应交给它 —— 同一语义只保留一个正确判定点，扩展层不再重复误判。
 *
 * 只对「step 2 + 文件型 summary」让位：
 *   - 裸 `git commit`           → Python 不参与，扩展层必须继续拦
 *   - inline `--review-summary` → cmd 里就有正文，扩展层的对象本来就是对的
 *   - step 1（无 `--reviewed`）  → 原本就放行，不进判定
 *
 * 让位是安全的：`--review-summary-file` 读不到时 Python 侧 fatal 退出
 * （commit.py:3314-3336），不会因为「交给它」而变成静默通过。
 */
export type R70FileVerdict = "pass" | "block" | "no-file-form";

/**
 * 文件型 review-summary 的证据判定 —— 与 Python 侧同源，**不做 shell 解析**。
 *
 * 演进（四轮评审，全部实测）：
 *   r1 子串匹配 cmd → 被「flag 在 `#` 注释里」「`文件型 || 裸提交`」骗过
 *   r2 加裸提交守卫 → 漏 `git -C . commit` / `bash -c` 内层 / 大小写 `GIT commit`
 *   r3 改结构判据（切段 + 唯一动作 + 首锚定）→ 漏单个 `&` 后台符、`$( )` 替换
 *   r4 加派生字符白名单 + 抹引号 → 漏 `"$(raw-commit …)"`（**双引号内仍会执行替换**）
 *
 * 结论：**任何「解析命令文本 → 决定放行」的方案都不成立** —— shell 的分隔符、替换、
 * 引号嵌套是无界集合，枚举永远漏一项，而每次漏掉都等于新增一条静默通过。
 *
 * 所以这里取消「放行」这个概念，改成和 Python 一样的**读文件判证据**：
 *   - 命令里找不到 `--review-summary-file <path>` → `no-file-form`（交回原有 cmd 判据）
 *   - 文件里有证据 → `pass`
 *   - 文件里没证据 / 读不到 / 路径解析不了 → `block`（fail-closed）
 *
 * 关键性质：**本函数从不因为「命令里没有别的命令」而放行**。哪怕命令里藏着
 * `$(raw-commit …)`、`&`、`bash -c`，只要 summary 文件没有证据就是 block；
 * 有证据时 Python 侧同样会判它通过 —— 两层判定对象一致，不再有「两层都不判」的窗口。
 *
 * 已知代价（spec §已知漏检）：路径按 `projectRoot` 解析，若命令用 `cd` 切到别处再用相对
 * 路径，可能读不到 → block（fail-closed，可能误拦）。
 */
export function r70SummaryFileVerdict(
  cmd: string,
  projectRoot: string,
  readFile: (p: string) => string = (p) => fs.readFileSync(p, "utf-8"),
): R70FileVerdict {
  const m = cmd.match(/--review-summary-file[ \t]+(?:"([^"]+)"|'([^']+)'|(\S+))/);
  if (!m) return "no-file-form";
  const rel = m[1] || m[2] || m[3];
  if (!rel) return "block";
  const abs = path.isAbsolute(rel) ? rel : path.resolve(projectRoot, rel);
  let content: string;
  try {
    content = readFile(abs);
  } catch {
    return "block"; // 读不到 → fail-closed（Python 侧同样 fatal，见 commit.py:3314-3336）
  }
  return /Sibling-Bug-Scan|同类问题|同根因|同类位置|sibling/i.test(content)
    ? "pass"
    : "block";
}

function appendEnforcerLog(projectRoot: string, ruleId: string, action: string, cmd: string, message: string) {
  const logPath = path.join(projectRoot, ".agents", "enforcer-log.md");
  const ts = new Date().toISOString();
  const cmdShort = cmd.slice(0, 100).replace(/\n/g, " ");
  const line = `- \`${ts}\` \`${ruleId}\` \`action=${action}\` cmd=\`${cmdShort}\` message=\`${message.slice(0, 120)}\`\n`;
  try {
    if (!fs.existsSync(logPath)) {
      fs.writeFileSync(logPath, "# Vibe Coding Enforcer Audit Log\n\n> Auto-generated. Do not edit.\n\n");
    }
    fs.appendFileSync(logPath, line);
  } catch (e) {
    console.warn("[vibe-enforcer] Failed to write audit log:", e);
  }
}


function checkWriteSpecState(projectRoot: string, filePath: string): { ok: boolean; detail: string } {
  try {
    // Skip non-vibe projects
    if (!fs.existsSync(path.join(projectRoot, ".agents"))) return { ok: true, detail: "Non-vibe project" };

    // Only check business code paths
    const codePrefixes = ["src/", "backend/", "frontend/", "lib/", "app/"];
    // Check workflow.json code_paths if available
    const workflowPath = path.join(projectRoot, ".agents", "workflow.json");
    if (fs.existsSync(workflowPath)) {
      try {
        const workflow = JSON.parse(fs.readFileSync(workflowPath, "utf-8"));
        if (Array.isArray(workflow.code_paths)) {
          for (const cp of workflow.code_paths) codePrefixes.push(cp);
        }
      } catch {}
    }

    const isBusinessCode = codePrefixes.some(p => filePath.startsWith(p));
    if (!isBusinessCode) return { ok: true, detail: "Non-business code: " + filePath };

    // Check for in-progress spec
    const specsDir = path.join(projectRoot, ".agents", "specs");
    if (!fs.existsSync(specsDir)) return { ok: true, detail: "No specs dir" };

    const specFiles = fs.readdirSync(specsDir).filter(f => f.endsWith(".md") && !f.endsWith("-amendments.md"));
    for (const sf of specFiles) {
      const content = fs.readFileSync(path.join(specsDir, sf), "utf-8");
      const statusMatch = content.match(/>\s*(?:Status|状态):\s*(\S+)/);
      if (statusMatch && (statusMatch[1] === "in-progress" || statusMatch[1] === "review")) {
        return { ok: true, detail: "Has in-progress spec: " + sf.replace(".md", "") };
      }
    }

    return { ok: false, detail: "No spec in in-progress. Create one first: vibe spec <name>" };
  } catch (e) {
    return { ok: true, detail: "Error: " + e };
  }
}

function registerHandlers(pi: ExtensionAPI, rules: EnforceRule[], projectRoot: string) {
  for (const rule of rules) {
    const id = rule.id;
    const message = rule.message || `${id}: 违反规则`;

    if (rule.match) {
      try { rule._compiledRegex = new RegExp(rule.match, "i"); }
      catch (e) { console.warn(`[vibe-enforcer] Invalid regex for ${id}: ${rule.match}`); }
    }

    switch (rule.hook) {
      case "tool_call": {
        pi.on("tool_call", async (event, ctx) => {
          // 支持 `tool=write|edit` 这种"多工具"写法。
          // 修：原先是精确比较 `event.toolName !== rule.tool` → 写 `write|edit` 永远不匹配，
          // 导致 R68 这类 `tool=write|edit` 的多工具规则**静默失效**（2026-09-26 发现并修复）。
          if (rule.tool) {
            const tools = String(rule.tool).split("|").map((t) => t.trim()).filter(Boolean);
            if (tools.length && !tools.includes(event.toolName)) return;
          }
          const cmd = event.input?.command ?? "";
          if (!rule._compiledRegex || !rule._compiledRegex.test(cmd)) return;

          // R53: block raw git commit
          // VIBE_INTERNAL_COMMIT=1 signals that the git commit was
          // spawned internally by vibe commit / commit.py, not by the
          // agent directly. Pi extension must allow these through to
          // avoid deadlocking the vibe commit two-step flow.
          if (id === "R53" && rule.action === "block") {
            if (process.env.VIBE_INTERNAL_COMMIT === "1" || cmd.includes("VIBE_INTERNAL_COMMIT=1")) {
              appendEnforcerLog(projectRoot, "R53", "pass", cmd, "Internal vibe commit (VIBE_INTERNAL_COMMIT=1)");
              return;
            }
            // 2026-07-31: only block commands whose primary intent is a
            // git commit. Pure queries/compound commands containing the
            // literal string "git commit" (grep, echo, git log, etc.)
            // are not bypass attempts and must pass.
            const isRealCommit =
              /(?:^|;|&&|\|\|)\s*git\s+commit\b/.test(cmd) &&
              !/(?:grep|rg|echo|find|sed|awk|cat|less|head|tail|git\s+log|git\s+show|git\s+diff)/.test(cmd);
            if (!isRealCommit) {
              appendEnforcerLog(projectRoot, "R53", "pass", cmd, "Query/compound command containing git commit text");
              return;
            }
            ctx.ui.notify(`⚠️ ${id}: ${message}`, "warning");
            return blockWithWarning(`${id}: ${message}`);
          }

          // R53b: block --quick / --no-verify on runtime code
          if (id === "R53b" && rule.action === "block_runtime_bypass") {
            const isBypass = /--quick|--no-verify/.test(cmd);
            if (!isBypass) {
              appendEnforcerLog(projectRoot, id, "pass", cmd, "No bypass flag");
            } else {
              // Check if staged files contain runtime code
              try {
                const staged = require("child_process").execSync(
                  "git diff --cached --name-only", { cwd: projectRoot, encoding: "utf-8" }
                ).trim().split("\n").filter((l: string) => l.trim());
                const runtimeExts = [".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java", ".rb", ".php", ".c", ".cpp", ".swift", ".kt", ".sql"];
                const testDirs = ["tests/", "test/", "__tests__/", "spec/"];
                const runtimeFiles = staged.filter((f: string) => {
                  const ext = f.substring(f.lastIndexOf("."));
                  const isTest = testDirs.some((d: string) => f.includes(d));
                  return !isTest && runtimeExts.includes(ext);
                });
                if (runtimeFiles.length > 0) {
                  const msg = `Rule 53b: --quick/--no-verify on runtime code forbidden (${runtimeFiles.length} runtime files). Use full vibe commit two-step flow.`;
                  ctx.ui.notify(`🚫 ${id}: ${msg}`, "warning");
                  appendEnforcerLog(projectRoot, id, "block", cmd, msg);
                  return blockWithWarning(msg);
                }
                appendEnforcerLog(projectRoot, id, "pass", cmd, "Docs-only bypass");
              } catch (e) {
                appendEnforcerLog(projectRoot, id, "error", cmd, String(e));
              }
            }
          }

          // R53b (2nd): block --reviewed without step 1 review
          if (id === "R53b" && rule.action === "block_without_review") {
            // Check if enforcer-log has a step 1 (vibe commit without --reviewed) entry
            // 修（2026-11-26）：读**命令实际所在项目**的日志，不是会话根 ——
            // `cd /其他仓库 && vibe commit ...` 时 step 1 记录写在那个仓库（vibe.py 写），
            // 读会话根会永远找不到 → 误拦。详见 resolveCmdProjectRoot 的注释。
            const cmdRoot = resolveCmdProjectRoot(cmd, projectRoot);
            const logPath = path.join(cmdRoot, ".agents", "enforcer-log.md");
            let hasStep1 = false;
            try {
              if (fs.existsSync(logPath)) {
                const logContent = fs.readFileSync(logPath, "utf-8");
                const lines = logContent.split("\n").reverse().slice(0, 50);
                for (const line of lines) {
                  if (line.includes("vibe commit") && !line.includes("--reviewed") && !line.includes("--quick")) {
                    hasStep1 = true;
                    break;
                  }
                }
              }
            } catch {}
            if (!hasStep1) {
              const msg = "必须先跑 vibe commit (step 1) 看 diff 并审查，才能加 --reviewed。不能跳过 step 1 直接 step 2。";
              ctx.ui.notify(`🚫 R53b: ${msg}`, "warning");
              appendEnforcerLog(cmdRoot, "R53b", "block", cmd, msg);
              return blockWithWarning(msg);
            }
            appendEnforcerLog(cmdRoot, "R53b", "pass", cmd, "Step 1 review found in log");
          }

          // R53c: governance batch review gate
          //
          // spec: fix-merge-gov-batch-exemption —— **真合并**（MERGE_HEAD 存在）豁免 gov/biz 分离：
          //   合并天然把对方分支的代码 + 治理文件一起搬来，物理上拆不开；拆出的 merge commit
          //   会缺对方的治理文件 → CI 的合并静默吞检测按 merge commit 树判 → 报“丢失”变红
          //   （2026-11-09 实测：0d4006e90 报 37 处 deleted-one-side，全为 .agents/**）。
          //   防滥用三件：
          //   ① 豁免也记日志，且写明 MERGE_HEAD 的 sha（不静默放；可事后回查）；
          //   ② 只豁免本条判据，R53b（--quick 对 runtime 代码）/ R53d / R8.43 均不动；
          //   ③ 真合并必定双亲（`git rev-list --parents -1 <sha>` 出 3 列），拿 log 里的 sha
          //      可查是否单亲伪造。
          if (id === "R53c" && rule.action === "block_governance_batch") {
            try {
              let mergeHead = "";
              try {
                mergeHead = require("child_process").execSync(
                  "git rev-parse -q --verify MERGE_HEAD", { cwd: projectRoot, encoding: "utf-8" }
                ).trim();
              } catch { mergeHead = ""; }
              if (mergeHead) {
                appendEnforcerLog(projectRoot, "R53c", "pass", cmd,
                  `merge commit (MERGE_HEAD=${mergeHead.slice(0, 12)}): gov/biz split 不适用`);
              } else {
                const staged = require("child_process").execSync(
                  "git diff --cached --name-only", { cwd: projectRoot, encoding: "utf-8" }
                ).trim().split("\n").filter((l: string) => l.trim());
                const govFiles = staged.filter((l: string) => l.startsWith(".agents/"));
                const bizFiles = staged.filter((l: string) => {
                  return !l.startsWith(".agents/") && (l.startsWith("src/") || l.startsWith("backend/") || l.startsWith("frontend/"));
                });
                if (govFiles.length > 5 && bizFiles.length > 0) {
                  const msg = `Governance batch: ${govFiles.length} gov files + ${bizFiles.length} biz files. Use --quick or split commits.`;
                  ctx.ui.notify(`🚫 R53c: ${msg}`, "warning");
                  appendEnforcerLog(projectRoot, "R53c", "block", cmd, msg);
                  return blockWithWarning(msg);
                }
                appendEnforcerLog(projectRoot, "R53c", "pass", cmd, "OK");
              }
            } catch (e) {
              appendEnforcerLog(projectRoot, "R53c", "error", cmd, String(e));
            }
          }

          // R53d: block /tmp script bypass of vibe commit
          if (id === "R53d" && rule.action === "block_tmp_bypass") {
            const msg = "禁止用 /tmp 脚本绕过 vibe commit。必须用 vibe commit 两步流程 (step 1: 看 diff → step 2: --reviewed)。";
            ctx.ui.notify(`🚫 R53d: ${msg}`, "warning");
            appendEnforcerLog(projectRoot, "R53d", "block", cmd, msg);
            return blockWithWarning(msg);
          }

          // R8.43: block VIBE_SKIP_COMMIT_MSG_HOOK
          if (id === "R8.43" && rule.action === "block_skip_hook") {
            const msg = "禁止跳过 commit-msg hook (VIBE_SKIP_COMMIT_MSG_HOOK=1)。Hook 是门禁不是可选步骤。";
            ctx.ui.notify(`🚫 R8.43: ${msg}`, "warning");
            appendEnforcerLog(projectRoot, "R8.43", "block", cmd, msg);
            return blockWithWarning(msg);
          }

          // R70: bug fix requires sibling-bug scan.
          // Only step 2 (`--reviewed`) and raw `git commit` block. Step 1
          // (`vibe commit` without --reviewed) must pass so the agent can
          // see the diff and receive the R70 hint; the Python gate enforces
          // at step 2. --quick/--no-verify are documented escape hatches.
          if (id === "R70" && rule.action === "block_missing_sibling_scan") {
            const isRawGitCommit = /(?:^|;|&&|\|\|)\s*git\s+commit\b/i.test(cmd);
            const isReviewedStep2 = /vibe(?:\.py)?\s+commit[^;|]*--reviewed/.test(cmd);
            const isBypass = /--quick|--no-verify/.test(cmd);
            if (!isRawGitCommit && !isReviewedStep2) {
              appendEnforcerLog(projectRoot, "R70", "pass", cmd, "Step 1 / non-commit");
              return;
            }
            if (isBypass) {
              appendEnforcerLog(projectRoot, "R70", "pass", cmd, "Documented bypass");
              return;
            }
            // 文件型 summary：证据在文件里，cmd 里只有路径 → cmd 判据结构上不可达。
            // 改为**读文件**判证据（与 Python 同源，不做 shell 解析，见函数注释）。
            const fileVerdict = r70SummaryFileVerdict(cmd, projectRoot);
            if (fileVerdict === "pass") {
              appendEnforcerLog(projectRoot, "R70", "pass", cmd, "Summary file contains Sibling-Bug-Scan");
              return;
            }
            if (fileVerdict === "block") {
              const fileMsg = "Bug fix 的 review-summary 文件里没有同类问题排查证据 (Sibling-Bug-Scan)。" +
                "在 --review-summary-file 指向的文件里加入 `Sibling-Bug-Scan: <grep命令> → 结果`。";
              ctx.ui.notify(`🚫 R70: ${fileMsg}`, "warning");
              appendEnforcerLog(projectRoot, "R70", "block", cmd, fileMsg);
              return blockWithWarning(fileMsg);
            }
            // no-file-form → 落回原有的 cmd 判据（inline summary / 裸提交）
            // Extract the -m message only; scanning the whole command
            // string false-matches paths/cwd (e.g. --paths fix-parse-bug.md).
            const subjectMatch = cmd.match(/-m\s+["']?([^"';&|]+)/i);
            const subject = subjectMatch ? subjectMatch[1].trim() : cmd;
            const msgIsBugFix = /^(?:fix|bug)[:(]/i.test(subject) ||
                                /^(?:fix|bug)-[a-z0-9]/i.test(subject);
            const bugSpecNames = getInProgressBugFixSpecNames(projectRoot);
            const specIsBugFix = bugSpecNames.some((name) => {
              const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
              const tokenRe = new RegExp("(?<![a-zA-Z0-9-])" + escaped + "(?![a-zA-Z0-9-])");
              return tokenRe.test(subject) || subject.includes("spec: " + name);
            });
            if (!msgIsBugFix && !specIsBugFix) {
              appendEnforcerLog(projectRoot, "R70", "pass", cmd, "Not a bug-fix commit");
              return;
            }
            const hasScan = /Sibling-Bug-Scan|同类问题|同根因|同类位置|sibling/i.test(cmd);
            if (hasScan) {
              appendEnforcerLog(projectRoot, "R70", "pass", cmd, "Sibling scan evidence present");
              return;
            }
            const msg = "Bug fix 必须包含同类问题排查证据 (Sibling-Bug-Scan)。" +
              "修复一个 bug 时，必须 grep 排查同根因/同类模式的其他位置；" +
              "新功能/文档不需要此检查。用 vibe commit --reviewed 并在 " +
              "--review-summary 中加入 `Sibling-Bug-Scan: <grep命令> → 结果`。";
            ctx.ui.notify(`🚫 R70: ${msg}`, "warning");
            appendEnforcerLog(projectRoot, "R70", "block", cmd, msg);
            return blockWithWarning(msg);
          }

          // R59: block --force non-emergency
          if (id === "R59" && rule.action === "block_force_non_emergency") {
            // --force requires an explicit, TRUE justification. The vocabulary
            // deliberately includes REVIEW-CAP close-outs: "review rounds
            // exhausted, last finding fixed" is a legitimate NON-emergency
            // reason, and demanding the word "emergency" coerced agents into
            // writing a false audit record just to get through (measured
            // 2026-11-21: one advance landed "emergency 收尾" and needed a
            // corrective spec; another spec was abandoned rather than lie).
            // 2026-11-22.
            // Known limit (do not oversell this as a control): it is a KEYWORD
            // check over the whole command line — any command containing one of
            // these tokens passes, including a negated sentence. It exists to
            // make the bypass AUDITABLE, not to make it hard.
            const hasJustification =
              /emergency|urgent|hotfix|critical|cap-exhausted|rounds?\s*(?:cap|exhaust(?:ed)?)|轮次.{0,6}(?:用尽|到顶|耗尽)/i.test(cmd);
            if (!hasJustification) {
              const msg = "--force 需要真实理由：emergency / urgent / hotfix / critical，或评审轮次用尽（cap-exhausted）。理由必须写在 --reason 里，不要为了过门禁编一个不存在的紧急情况。";
              ctx.ui.notify(`🚫 R59: ${msg}`, "warning");
              appendEnforcerLog(projectRoot, "R59", "block", cmd, msg);
              return blockWithWarning(msg);
            }
            appendEnforcerLog(projectRoot, "R59", "pass", cmd, "Justification declared");
          }

          // R30c: block observe evidence without --configured
          if (id === "R30c" && rule.action === "block_observe_no_configured") {
            const msg = "observe evidence 必须带 --configured，否则 Command-Digests 为 N/A，advance gate 会拒绝。";
            ctx.ui.notify(`🚫 R30c: ${msg}`, "warning");
            appendEnforcerLog(projectRoot, "R30c", "block", cmd, msg);
            return blockWithWarning(msg);
          }

          // R4: verify commands check
          if (id === "R4" && rule.action === "verify_commands") {
            const result = checkVerifyCommands(projectRoot);
            if (!result.ok) ctx.ui.notify(`⚠️ ${id}: ${result.detail}`, "warning");
          }

          // R5: reviewer identity
          if (id === "R5" && rule.action === "check_identity") {
            const result = checkReviewerIdentity(projectRoot, "*");
            if (!result.ok) ctx.ui.notify(`⚠️ ${id}: ${result.detail}`, "warning");
          }

          // R10: bug evidence
          if (id === "R10" && rule.action === "check_bug_evidence") {
            ctx.ui.notify(`⚠️ ${id}: ${message}`, "warning");
          }

          // R22: stage transition
          if (id === "R22" && rule.action === "check_stage_transition") {
            ctx.ui.notify(`🔒 ${id}: ${message}`, "info");
          }

          // R25: retro failure labels
          if (id === "R25" && rule.action === "check_failure_labels") {
            ctx.ui.notify(`📝 ${id}: ${message}`, "info");
          }

          // R30: per-AC mapping
          if (id === "R30" && rule.action === "check_per_ac") {
            const result = checkPerACMapping(projectRoot, "*");
            if (!result.ok) ctx.ui.notify(`⚠️ ${id}: ${result.detail}`, "warning");
          }

          // R47: Prompt version
          if (id === "R47" && rule.action === "check_prompt_version") {
            const result = checkPromptVersion(projectRoot, "*");
            if (!result.ok) ctx.ui.notify(`⚠️ ${id}: ${result.detail}`, "warning");
          }

          // R62: call sites
          if (id === "R62" && rule.action === "check_call_sites") {
            const result = checkCallSites(projectRoot);
            if (!result.ok) ctx.ui.notify(`⚠️ ${id}: ${result.detail}`, "warning");
          }

          // R28b: block network code changes with only mock tests
          if (id === "R28b" && rule.action === "block_mock_only_network") {
            // Advisory only in extension - just warn, don't block
            // (mock detection requires reading test files, too heavy for a pre-tool block)
            ctx.ui.notify(`📝 ${id}: If modifying network code, ensure at least 1 non-mock test`, "info");
            appendEnforcerLog(projectRoot, id, "advisory", cmd, "Network code mock test reminder");
          }

          // R67: override session separation
          if (id === "R67" && rule.action === "check_override_session") {
            const result = checkOverrideSession(projectRoot);
            if (!result.ok) ctx.ui.notify(`⚠️ ${id}: ${result.detail}`, "warning");
          }
        });
        break;
      }

      case "before_agent_start": {
        pi.on("before_agent_start", async (event, _ctx) => {
          if (rule.action === "inject_prompt") {
            const injected = `\n\n## AGENT-MANDATORY (${id})\n${message}`;
            // Pi >=0.86 makes event.systemPrompt a readonly getter; assigning
            // to it throws "Cannot set property systemPrompt of #<Object>
            // which has only a getter". The supported way to add prompt text
            // is to mutate systemPromptOptions.appendSystemPrompt, which is
            // re-rendered into the prompt by the runner. Append (not assign)
            // so multiple inject_prompt rules accumulate instead of the last
            // handler clobbering the earlier ones.
            event.systemPromptOptions.appendSystemPrompt =
              (event.systemPromptOptions.appendSystemPrompt || "") + injected;
            appendEnforcerLog(projectRoot, id, "inject_prompt", "", message);
          }
        });
        break;
      }

      case "agent_end": {
        pi.on("agent_end", async (_event, ctx) => {
          // R1: check gates
          if (id === "R1" && rule.action === "check_gates") {
            ctx.ui.notify(`🔒 ${message}`, "info");
          }
          // R60: retro items
          if (id === "R60" && rule.action === "check_retro_items") {
            const result = checkRetroItems(projectRoot);
            if (!result.ok) ctx.ui.notify(`📝 ${id}: ${result.detail}`, "warning");
          }
        });
        break;
      }

      default: {
        console.warn(`[vibe-enforcer] Unknown hook "${rule.hook}" for rule ${id}`);
      }
    }
  }
}

// ── Main ─────────────────────────────────────────────────


export default function vibeEnforcerExtension(pi: ExtensionAPI) {
  let rules: EnforceRule[] = [];
  let projectRoot = "";

  pi.on("session_start", async (event, ctx) => {
    const cwd = ctx.cwd || process.cwd();
    projectRoot = findProjectRoot(cwd);

    const skillPath = findSkillPath(cwd);
    if (!skillPath) {
      console.warn("[vibe-enforcer] SKILL.md not found.");
      return;
    }

    console.log(`[vibe-enforcer] Skill: ${skillPath}`);

    try {
      const content = fs.readFileSync(skillPath, "utf-8");
      rules = parseEnforceComments(content, projectRoot);
      console.log(`[vibe-enforcer] Loaded ${rules.length} rules:`);
      for (const r of rules) {
        console.log(`  - ${r.id}: ${r.hook}/${r.action}`);
      }
    } catch (e) {
      console.warn("[vibe-enforcer] Parse error:", e);
      return;
    }

    registerHandlers(pi, rules, projectRoot);
  });


          // R53c: governance batch block
          if (id === "R53c" && rule.action === "block_governance_batch") {
            try {
              const gitStatus = require("child_process").execSync("git status --porcelain", { cwd: projectRoot, encoding: "utf-8" });
              const lines = gitStatus.split("\n").filter(l => l.trim());
              const govFiles = lines.filter(l => {
                const path = l.slice(3).trim();
                return path.startsWith(".agents/");
              });
              const bizFiles = lines.filter(l => {
                const path = l.slice(3).trim();
                return !path.startsWith(".agents/") && (path.startsWith("src/") || path.startsWith("backend/") || path.startsWith("frontend/"));
              });
              if (govFiles.length > 5 && bizFiles.length > 0) {
                const msg = `Governance batch: ${govFiles.length} gov files + ${bizFiles.length} biz files. Use --quick or split commits.`;
                ctx.ui.notify(`🚫 ${id}: ${msg}`, "warning");
                appendEnforcerLog(projectRoot, id, "block", cmd, msg);
                return blockWithWarning(msg);
              }
              appendEnforcerLog(projectRoot, id, "pass", cmd, "OK");
            } catch (e) {
              appendEnforcerLog(projectRoot, id, "error", cmd, String(e));
            }
          }

          // R10p: sandbox async DB block
          if (id === "R10p" && rule.action === "block_sandbox_async_db") {
            const isSandbox = process.env.PI_SESSION_FILE || process.env.CODEX_SANDBOX;
            const isAsyncDb = /asyncio\.run\s*\(\s*ensure_default_admin|async\s+db|asyncio\.run/.test(cmd);
            if (isSandbox && isAsyncDb) {
              const msg = "Sandbox async DB detected. Downgrade: grep static → MagicMock → temp fixture. Never real async DB writes.";
              ctx.ui.notify(`🚫 ${id}: ${msg}`, "warning");
              appendEnforcerLog(projectRoot, id, "block", cmd, msg);
              return blockWithWarning(msg);
            }
            appendEnforcerLog(projectRoot, id, "pass", cmd, "OK");
          }

          // R5c: solo session review block
          if (id === "R5c" && rule.action === "block_solo_review") {
            const sessionFile = process.env.PI_SESSION_FILE || "";
            const sessionId = process.env.PI_SESSION_ID || "";
            let currentSession = "";
            if (sessionFile) {
              const basename = path.basename(sessionFile);
              const parts = basename.split("_");
              if (parts.length >= 2) currentSession = parts[parts.length - 1].replace(".jsonl", "");
            }
            if (!currentSession && sessionId) currentSession = sessionId;
            if (!currentSession) {
              appendEnforcerLog(projectRoot, id, "skip", cmd, "No session context");
            } else {
              const reviewDir = path.join(projectRoot, ".agents", "reviews");
              if (fs.existsSync(reviewDir)) {
                const reviewFiles = fs.readdirSync(reviewDir).filter(f => f.endsWith(".md"));
                for (const rf of reviewFiles) {
                  const content = fs.readFileSync(path.join(reviewDir, rf), "utf-8");
                  if (!content.includes("Solo Session Limitation") && !content.includes("独立 reviewer")) {
                    const msg = `Review ${rf} lacks Solo Session Limitation Disclosure. Add: (1) reviewer session ID placeholder, (2) independent review pending note, (3) follow-up action.`;
                    ctx.ui.notify(`🚫 ${id}: ${msg}`, "warning");
                    appendEnforcerLog(projectRoot, id, "block", cmd, msg);
                    return blockWithWarning(msg);
                  }
                }
              }
              appendEnforcerLog(projectRoot, id, "pass", cmd, "OK");
            }
          }

          // R5d: block same-session review — must use independent session (Pi reviewer subagent via `用 reviewer 评审 …` / codex exec)
          if (id === "R5d" && rule.action === "block_same_session_review") {
            // Core logic: the session that built the code cannot review it.
            // If PI_SESSION_FILE/ID is available, check if this session also
            // appears as the builder in activity.md. If so, block.
            const sessionFile = process.env.PI_SESSION_FILE || "";
            const sessionId = process.env.PI_SESSION_ID || "";
            let currentSession = "";
            if (sessionFile) {
              const basename = path.basename(sessionFile);
              const parts = basename.split("_");
              if (parts.length >= 2) currentSession = parts[parts.length - 1].replace(".jsonl", "");
            }
            if (!currentSession && sessionId) currentSession = sessionId;

            // Check if workflow.json has review.independent_session: false (advisory mode)
            const workflowPath = path.join(projectRoot, ".agents", "workflow.json");
            let advisoryOnly = false;
            try {
              if (fs.existsSync(workflowPath)) {
                const wf = JSON.parse(fs.readFileSync(workflowPath, "utf-8"));
                if (wf?.review?.independent_session === false) advisoryOnly = true;
              }
            } catch {}

            const reviewTip = "Review 必须用独立 session。当前是 Pi：用 `用 reviewer 评审 …`；非 Pi 主 Agent：用自身 subagent，或用 codex exec / spawn_reviewer.sh。";

            if (!currentSession) {
              // No session context (non-Pi agent) — advisory only, cannot enforce
              ctx.ui.notify(`⚠️ R5d: ${reviewTip}`, "warning");
              appendEnforcerLog(projectRoot, id, "advisory", cmd, "No session context");
            } else {
              // Check activity.md: find last builder actor session
              // If the builder's Actor value matches currentSession → same session self-review
              const result = checkReviewerIdentity(projectRoot, "*");
              if (!result.ok) {
                // Builder = Reviewer identity → block (or advisory if configured)
                if (advisoryOnly) {
                  ctx.ui.notify(`⚠️ R5d (advisory): ${result.detail}. ${reviewTip}`, "warning");
                  appendEnforcerLog(projectRoot, id, "advisory", cmd, result.detail);
                } else {
                  const msg = `🚫 R5d: ${result.detail}. ${reviewTip}`;
                  ctx.ui.notify(msg, "warning");
                  appendEnforcerLog(projectRoot, id, "block", cmd, msg);
                  return blockWithWarning(msg);
                }
              } else {
                appendEnforcerLog(projectRoot, id, "pass", cmd, "OK");
              }
            }
          }

          // R60f: retro follow-up block
          if (id === "R60f" && rule.action === "block_unresolved_followup") {
            const retrosDir = path.join(projectRoot, ".agents", "retros");
            if (fs.existsSync(retrosDir)) {
              const retroFiles = fs.readdirSync(retrosDir).filter(f => f.endsWith(".md"));
              for (const rf of retroFiles) {
                const content = fs.readFileSync(path.join(retrosDir, rf), "utf-8");
                const followUps = content.match(/\[follow-up:\s*([^\]]+)\]/g) || [];
                for (const fu of followUps) {
                  const idMatch = fu.match(/\[follow-up:\s*([^\]]+)\]/);
                  if (idMatch) {
                    const specId = idMatch[1].trim();
                    const specPath = path.join(projectRoot, ".agents", "specs", `${specId}.md`);
                    if (!fs.existsSync(specPath)) {
                      const msg = `Follow-up spec ${specId} not found. Create: vibe intent . ${specId}`;
                      ctx.ui.notify(`🚫 ${id}: ${msg}`, "warning");
                      appendEnforcerLog(projectRoot, id, "block", cmd, msg);
                      return blockWithWarning(msg);
                    }
                  }
                }
              }
              appendEnforcerLog(projectRoot, id, "pass", cmd, "OK");
            }
          }

          // R-D-68: block direct spec status edit (bypass vibe advance)
          if (id === "R-D-68" && rule.action === "block_direct_spec_status_edit") {
            const filePath = event.input?.path ?? event.input?.file_path ?? "";
            const edits = event.input?.edits ?? event.input?.diff ?? "";
            const editsStr = typeof edits === "string" ? edits : JSON.stringify(edits);

            // Detection 1: bash command writing spec file with status change
            const writesSpec = /\.agents\/specs\/.*\.md/.test(cmd) &&
              /(write_text|\.write\(|echo.*>|sed.*-i|>\s*状态:)/.test(cmd);
            const changesStatus = /状态:/.test(cmd) || />\s*状态:/.test(cmd);

            // Detection 2: edit/write tool directly modifying spec file
            const isSpecFile = /\.agents\/specs\/.*\.md/.test(filePath) ||
                               /\.agents\/specs\/.*\.md/.test(cmd);
            const editChangesStatus = />\s*状态:/.test(editsStr) || /状态:/.test(editsStr);

            if ((writesSpec && changesStatus) || (isSpecFile && editChangesStatus)) {
              const msg = "禁止直接改 spec 状态行。必须用 `vibe advance <project> <spec> <new_status>`，让门禁检查 evidence/review。";
              ctx.ui.notify(`🚫 R-D-68: ${msg}`, "warning");
              appendEnforcerLog(projectRoot, id, "block", cmd || filePath, msg);
              return blockWithWarning(msg);
            }
          }

  // R-D-79: stall breaker — only active during bug/fix diagnosis
  pi.on("tool_call", async (event, ctx) => {
    // Reading/searching is always evidence collection, regardless of tool.
    if (["read", "grep", "find", "ls", "glob"].includes(event.toolName)) {
      r_d_79_stall_counter = 0;
      return;
    }
    if (event.toolName !== "bash") return;
    // Only activate when there's an active fix-/bug spec in-progress
    if (!hasActiveBugSpec(projectRoot)) return;
    const cmd = event.input?.command ?? "";
    // Default is evidence: only edit-intent commands advance the stall counter.
    if (!isEditIntent(cmd)) {
      r_d_79_stall_counter = 0;
      return;
    }
    r_d_79_stall_counter++;
    if (r_d_79_stall_counter >= R_D_79_STALL_THRESHOLD) {
      ctx.ui.notify(
        `⚠️ R-D-79 卡顿提示: 已连续 ${r_d_79_stall_counter} 次改动/提交类命令，期间没有读取或搜索证据。` +
        `如果证据已收齐，忽略此提示；否则先 grep/read 定位二分点再继续改。`,
        "warning"
      );
      r_d_79_stall_counter = 0; // reset after warning to avoid spam
    }
  });

  // R-D-59: block fake independent review — claims independent but no pi session record
  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName !== "bash") return;
    const cmd = event.input?.command ?? "";

    // Detect record_review.py claiming independent reviewer
    if (cmd.includes("record_review") && /--reviewer\s+\S*independent/.test(cmd)) {
      const logPath = path.join(projectRoot, ".agents", "enforcer-log.md");
      let hasIndependentSession = false;
      try {
        if (fs.existsSync(logPath)) {
          const log = fs.readFileSync(logPath, "utf-8");
          hasIndependentSession = /pi(?:\s+agent|\s+run)?\s+--print\b/.test(log) ||
                                  /codex\s+exec/.test(log) ||
                                  /spawn_reviewer/.test(log) ||
                                  /pi_review\b/.test(log) ||
                                  /subagent/.test(log) ||
                                  /用\s*reviewer/.test(log);
        }
      } catch {}

      if (!hasIndependentSession) {
        const msg = "R-D-59: 声称独立 review (--reviewer independent) 但 enforcer-log 无独立 session 调用记录。" +
                    "请先跑独立 subagent/session（Pi：`用 reviewer 评审 …`；非 Pi：自身 subagent / `codex exec`）。";
        ctx.ui.notify(`🚫 ${msg}`, "warning");
        appendEnforcerLog(projectRoot, "R-D-59", "block", cmd, msg);
        return blockWithWarning(msg);
      }
    }
  });

  let r66ToolCallCount = 0;
  let r66StatusSeen = false;
  let r66Warned = false;

  // Strip single/double-quoted segments before matching command intent.
  // Without this, text *inside* a quoted argument masquerades as a command:
  // `grep -rn "vibe commit" SKILL.md` (pure read) looks mutating, and
  // `git commit -m "x; vibe status"` self-certifies recovery. Quoted
  // content never invokes anything, so it must not participate in matching.
  const stripQuotedSegments = (cmd: string): string =>
    cmd.replace(/'[^']*'|"[^"]*"/g, " ");

  pi.on("tool_call", async (event, ctx) => {
    // recovery state can also be established by reading the state files
    // directly (the extension cannot see the agent's intent, so a Read of
    // .agents/activity.md or AGENTS.md counts as recovery too).
    if (["read", "grep", "find", "ls"].includes(event.toolName)) {
      const target = String(event.input?.path ?? event.input?.file_path ?? event.input?.pattern ?? "");
      if (/\.agents\/|AGENTS\.md/.test(target)) {
        r66StatusSeen = true;
      }
      return;
    }
    // Only count bash tool calls — vibe status can only run via bash
    if (event.toolName !== "bash") return;
    const cmd = event.input?.command ?? "";
    const probe = stripQuotedSegments(cmd);
    // Check if this is a vibe recovery command — counts as compliance, not business operation
    // (vibe resume is the read-only recovery brief; status/next cover authoritative gate verdicts)
    // Anchor to a command position so a commit message that merely
    // mentions the phrase (e.g. `git commit -m "vibe status"`) cannot
    // self-certify recovery.
    if (/(?:^|;|&&|\|\|)\s*(?:python3?\s+\S*vibe\.py|vibe)\s+(resume|status|next)\b/.test(probe)) {
      r66StatusSeen = true;
      return; // recovery command itself doesn't count as a "business" bash call
    }
    r66ToolCallCount++;
    // Block only when the agent tries a *mutating* governance action without
    // ever recovering. Pure exploration (git status / grep / pytest / ls)
    // must never block — that is legitimate work, not a skipped recovery.
    const isMutating = /(?:^|;|&&|\|\|)\s*(?:python3?\s+\S*vibe\.py|vibe)\s+(commit|advance|amend|evidence|review-decision)\b/.test(probe)
      || /(?:^|;|&&|\|\|)\s*git\s+commit\b(?!.*(?:--dry-run))/.test(probe);
    if (!r66StatusSeen && isMutating) {
      const msg = `R66: 修改性操作前必须先恢复上下文：跑 \`vibe resume .\`（只读恢复简报；需要权威门禁结论时再跑 \`vibe status .\` + \`vibe next .\`）。`;
      ctx.ui.notify(`🚫 ${msg}`, "warning");
      appendEnforcerLog(projectRoot, "R66", "block", cmd, msg);
      return blockWithWarning(msg);
    }
    if (!r66StatusSeen && !r66Warned && r66ToolCallCount >= 5) {
      r66Warned = true; // warn once per session, never spam
      ctx.ui.notify(
        `⚠️ R66: 还没跑 \`vibe resume\`。如果这是新 session / compact 之后，请先恢复上下文。`,
        "warning"
      );
      appendEnforcerLog(projectRoot, "R66", "warning", cmd, "vibe resume/status not yet called");
    }
  });

}


// R-D-79: bug-diagnosis stall breaker.
//
// Design (2026-09-21 rework): the old version used a *whitelist* of
// "evidence commands" and counted everything else as a stall. That
// false-fired constantly because agents legitimately gather evidence
// with tools the whitelist did not know about (Read/Grep tool calls,
// git diff/log/show, sed -n, cat, awk, plain grep without -n,
// npm test / vitest / go test, running a repro script, ...).
//
// The revised rule flips the direction: only *edit-intent* commands
// count as a stall. Everything else — including any read-only shell
// command and the read/grep/find/ls tools — counts as evidence
// collection. A stall warning requires N consecutive edit-intent
// bash calls with no evidence collection in between.
//
// Per-session state — resets on session_start.
let r_d_79_stall_counter = 0;
const R_D_79_STALL_THRESHOLD = 8;

// Commands that represent "changing code/state" rather than "learning
// something". Deliberately narrow: when in doubt, treat as evidence.
const R_D_79_EDIT_PATTERNS = [
  /(?:^|;|&&|\|\|)\s*git\s+add\b/,
  /(?:^|;|&&|\|\|)\s*git\s+commit\b(?!.*(?:--dry-run))/,
  /(?:^|;|&&|\|\|)\s*git\s+stash\b/,
  /(?:^|;|&&|\|\|)\s*vibe(?:\.py)?\s+(commit|advance|evidence|review-decision)\b/,
  /(?:^|;|&&|\|\|)\s*(?:npm|pnpm|yarn)\s+(?:run\s+)?(?:build|format|fix)\b/,
];

// R-D-79: check if project has an active bug/fix spec (in-progress or review)
function hasActiveBugSpec(projectRoot: string): boolean {
  try {
    const specsDir = path.join(projectRoot, ".agents", "specs");
    if (!fs.existsSync(specsDir)) return false;
    const files = fs.readdirSync(specsDir).filter(f => f.endsWith(".md"));
    for (const f of files) {
      if (!f.startsWith("fix-") && !f.startsWith("bug-")) continue;
      const content = fs.readFileSync(path.join(specsDir, f), "utf-8");
      if (/\u72b6\u6001:\s*(in-progress|review)\b/.test(content)) return true;
    }
  } catch {}
  return false;
}

function isEditIntent(cmd: string): boolean {
  return R_D_79_EDIT_PATTERNS.some((p) => p.test(cmd));
}

// R66: session recovery — enforce vibe status within first 3 bash tool calls.
// Per-session counter — resets on extension reload (session start / compact recovery).
// This is intentional: every session should start with vibe status.
// Only bash tool calls are counted (read/edit/write don't count — Agent needs
// to read files before it can decide to run vibe status, and vibe status
// itself is only executable via bash).

// Pi Extension loader requires id export
export const id = "vibe-enforcer";
