---
name: markdown-ledger-diagrams
description: 只给「Markdown 决策台账 + mermaid 图源写在台账里」的项目用 —— 政策行用 ✅/⏳/❓ 自报状态（无标记 = 未定 ✗，不看修改时间 ✗）；图必须从台账抽取且与磁盘 .mmd 逐字一致；改代码必须声明政策影响（或同批改台账）；✅ 行绑可执行判据防「假绿灯」。**明确不支持** ADR 一文件一决策 / YAML / Confluence / Word / 非 git 项目 ✗。不管 spec/plan/review/commit 流程（那是 vibe-coding）。
---

# markdown-ledger-diagrams

> 2026-10-19 从真实项目抽出 ✓ 已在生产用 ✓ · **刻意收窄**：只支持两种载体 ✓（用户所有项目都用这两种 ✓）

## 0.0.0 安装（源码只有一份 ✓ 各宿主用符号链接 ✓）

**2026-12-03 起：本 skill 已迁入 gate-kit**（`gate-kit/pi-packages/ledger-diagrams/`）——
台账治理统一由 gate-kit 管理（业主决定：vibe-coding 管流程，gate-kit 管通用门禁）。

源码位置（gate-kit 仓内 ✓ 受版本控制 ✓ 不再是会话目录 ✓）：

```
<gate-kit 仓根>/pi-packages/ledger-diagrams/skills/markdown-ledger-diagrams
```

```bash
GK="<gate-kit 仓根>/pi-packages/ledger-diagrams/skills/markdown-ledger-diagrams"
for d in "$HOME/.codex/skills" "$HOME/.pi/agent/skills" "$HOME/.trae-cn/skills"; do
  mkdir -p "$d"
  ln -sfn "$GK" "$d/markdown-ledger-diagrams"
done
```

> **别用 `cp -R` 装** ✗ —— 复制出来的那份会跟源码**漂移** ✗（本项目踩过：项目内一份 + `~/.trae-cn` 一份 ✗）。
> 符号链接 = 改一次源码，所有宿主立刻生效 ✓；卸载 = 删链接（不动源码 ✓）。
> 本 skill **故意不叫** `vibe-coding-*` ✗ —— 它不依赖 vibe 的任何 gate ✓。

### 🔴 装到项目里（不是装成宿主 skill）

**两件事是两回事**：
- 上面是「让 Agent **能加载这个 skill**」（宿主级 symlink ✓）
- 下面是「让**项目**受台账门禁管」（项目级 ✓）

```bash
bash <gate-kit 仓根>/pi-packages/ledger-diagrams/install.sh <你的项目根> [--with-pi]
```

它会：
1. 把 CLI 装到 `<项目>/scripts/markdown_ledger_diagrams.py`；
2. **commit-msg 侧**：写**子钩子** `<hooks>/commit-msg.ledger`
   —— 🔴 **不碰** `commit-msg` 本体（gate-kit 的 dispatcher **独占**它；
   抢同一个文件 → 后跑的覆盖先跑的 → 两边的门禁**静默失效**）；
   dispatcher 已经预留了 `commit-msg.ledger` 这个子钩子位 → 各管各的文件；
3. **pre-commit 侧**：**追加到 `pre-commit` 本体**（不是子钩子！）
   —— 因为 dispatcher **只管 commit-msg 一侧**（实测全仓零消费者）→
   若也写 `pre-commit.ledger`，那两条判据**永远不会被执行**（空接线 ✗）；
   追加位置是**可执行体的开头**（shebang 之后、任何早退守卫之前）——
   插到末尾会被守卫（如「没有 gk 就 exit 0」）挡住，同样是空接线；
4. `--with-pi` 时把扩展装到 `<项目>/.pi/extensions/`（**仅项目级** ✓）。

> 子钩子由 dispatcher 调用；若项目没有 dispatcher，`commit-msg.ledger` 不会自动跑
> （可用 `bash <项目>/.git/hooks/commit-msg.ledger <msgfile>` 手工跑）。
> `pre-commit` 本体段则是**每次 pre-commit 都会执行**的 ✓。

### `init` 装钩子安全吗？（2026-12-03 起 ✓ 安全）

`init` **只写 `commit-msg.ledger`**（子钩子位，dispatcher 已预留）——
**不碰** `commit-msg` 本体 ✓，也不再往钩子里写绝对路径（改运行时解析 ✓）。
所以 `init` 与 `install.sh` **两种装法可以混用**，不会互相顶掉。

> ⚠️ 只有一点要注意：`init` **不会**自动装 dispatcher。
> 若项目还没有 gate-kit dispatcher，`init` 会提示「`commit-msg.ledger` 不会自动被调用」——
> 那一步走 gate-kit 的 `install.sh`。

## 0.0 新项目第一步（别人装这个 skill 时 ✓）

```bash
cd <你的项目根>
SK="<本 skill 的安装目录>/scripts/markdown_ledger_diagrams.py"   # 见下方「怎么找 SK」
python3 "$SK" init --dry-run   # 只看它要做什么 ✓ 不写任何文件
# init 只写 commit-msg.ledger（不碰 commit-msg ✓ 不写绝对路径 ✓）→ 与 install.sh 可混用 ✓
python3 "$SK" doctor           # 体检 5 项 ✓ 只读 ✗
```

**怎么找 SK**（skill 目录按宿主不同，装成符号链接时都指向同一份源码 ✓）：

| 宿主 | 典型路径 |
|---|---|
| Codex | `$HOME/.codex/skills/markdown-ledger-diagrams` |
| Pi | `$HOME/.pi/agent/skills/markdown-ledger-diagrams` |
| Trae / 其它 | `$HOME/.trae-cn/skills/markdown-ledger-diagrams` |

`init` 写进钩子的是**运行时解析**（`$(git rev-parse --show-toplevel)/scripts/markdown_ledger_diagrams.py`）——
**不是绝对路径** ✓，所以项目改名 / 包搬目录 / 换机器都**不会断链** ✓。
`init` 会顺手把 CLI 复制一份到 `<项目>/scripts/`（钩子靠它定位 ✓）。

> **卸载**：`python3 <SK> uninstall` 只删 `BEGIN`..`END` 之间的那一段（区间外的行一行不碰）。
> 例外：若整个文件只剩「init 写的 shebang + 本段」，则**整个文件被删**（它本来就是 init 建的）。
> 若你手改过钩子导致标记残缺/重复（只剩半个标记、标记重复），它会**不动文件 + 报错**并要求人工处理
> —— 这是刻意的：宁可让你手工收尾，也不猜边界去删你的代码。

装完就只能做两件事 ✓：**写台账**（§L ✓）和 **标标记**（§M ✓）。

> ⚠️ **台账里 0 条政策行 = 永远绿** ✗ —— 门禁只保护你**写下**的政策 ✓，不替你想政策 ✗。
> ⚠️ `init` **不会**替你写台账 ✗、**猜不出**图源映射 ✗（`diagrams` 留空 ✓ 你手填 ✓）。

### 🔴 安装位置铁律：**项目级 ✓ 不装全局 ✗**

| 东西 | 装哪 | 为什么 |
|---|---|---|
| 配置文件 / 基线 / 钩子 | 本仓库 ✓（`.agents/` `.git/hooks/` ✓）| 跟项目一起版本化 ✓ |
| `pi-extension/`（可选的早提醒 ✗）| **仅本项目** `.pi/extensions/` ✓ | 它约束的是**这个项目的文档一致性** ✗ —— 装全局会不分项目乱提醒 ✗ ✗ |

> `init` **只在项目有 `.pi/` 时**装扩展 ✓（需 reload pi 才生效 ✗），**永远不写** `~/.pi/agent/extensions/` ✗。
> 对比：那种「约束 **Agent 自己**」的守卫（如禁止绕过评审 ✓ 禁止碰生产 ✓）才适合全局 ✓ —— 因为对所有项目都成立 ✓。

## 0. 适用范围（先看这个 ✗ 别指望它懂别的）

| ✅ 支持 | ❌ 明确不支持（要另开变体 ✗）|
|---|---|
| 政策台账 = **Markdown 文件**（`.agents/notes/*-DECISIONS.md` 等 ✓）| ADR「一文件一决策」✗ |
| 政策 = **首列是数字的表格行** ✓（`\| 3 \| … \|` ✓，可用 `row_re` 微调 ✓）| YAML / JSON 政策清单 ✗ |
| 流程图 = **mermaid 代码块写在台账里** ✓（块序 = 产物映射 ✓）| Confluence / Notion / Wiki ✗ |
| 产物 = `.mmd` 快照 ✓（由渲染脚本生成 ✓）| Word / PDF / 图直接写在 `docs/` 而不在台账 ✗ |
| git 项目 ✓（声明制用 `git diff --cached` ✓）| 非 git / 其它 VCS ✗ |

## 1. 三个标记（只有三个 ✓ 不造新词 ✗）

| 标记 | 含义 | 必须附带 |
|---|---|---|
| `✅` | **已实现** | 代码位（`file:line` / 符号 ✓）**或**判据清单里的 `row` ✓ |
| `⏳` | **政策已定 · 代码未实现** | **欠账编号**（欠账表行 ✓）|
| `❓` | **待定**（未拍板）| 待定项编号 ✓ |

**铁律**：
1. **无标记 = 未定** ✗（fail-closed ✓）
2. 判定链：查标记 → `⏳` 去看欠账表 → 都没有 → **问人** ✓；**永不用修改时间判定** ✗（文档会因别的事被改 ✓ 代码会因重构被改 ✓ 合并还会静默取一侧 ✗）
3. 两边都是**事实性**陈述且都成立 → 取**更新侧** ✓；**政策不适用** ✗
4. **豁免必须显式登记** ✓（命名表 / 文案清单 / 审计日志 / 图的纯判定菱形 ✓）

## 2. 三道门禁（挂到**宿主项目**钩子上 ✓ 本 skill **不接管**钩子 ✗）

> 不想手抄 → 跑 gate-kit 的 `install.sh` ✓（它把台账判据接到**可执行体开头** ——
> shebang 之后、任何早退守卫之前 → 既可达 ✓ 又不破坏宿主的守卫语义 ✓；
> 段**自带前提检查**：没有 python3 / 脚本缺失 → 跳过并放行 ✓ 不阻断提交）。
> `init` 也可以装钩子（只写 `commit-msg.ledger` ✓ 不碰 `commit-msg` ✓ 不写绝对路径 ✓）。

```bash
SK="<本 skill 的安装目录>/scripts/markdown_ledger_diagrams.py"   # 见 §0.0「怎么找 SK」
# ① 声明制 → commit-msg.ledger（子钩子，由 gate-kit dispatcher 调用）
python3 "$SK" sync "$1" || exit 1
# ② 标记覆盖率（ratchet 只许降 ✗）→ pre-commit 本体（插在可执行体开头）
python3 "$SK" markers --coverage || exit 1
# ③ 图源 ↔ .mmd 逐字（改图必改源 ✗）→ 改台账/图 的提交前跑一次
python3 "$SK" diagrams || exit 1
# ④ 真跑判据（慢 ✓ CI / 手工 ✓）
python3 "$SK" markers
```

自带 `--selftest`（**15 例**反向探针 ✓ 含「不存在的块 → None ✓」「空理由不算 ✓」「普通段落不算政策行 ✓」）与 `--help`。

## 3. 配置（5 个旋钮 ✓ 默认值 = `.agents/notes/*-DECISIONS.md + docs/diagrams/**` 约定 ✓）

`.agents/markdown-ledger.json`（**新项目零配置也能跑** ✓）：

```jsonc
{
  "ledger":   [".agents/notes/*-DECISIONS.md"],   // 政策台账（可多个 ✓）
  "diagrams": [                                   // 图源块 ↔ 产物（照抄渲染脚本的 MAP ✓）
    { "source": ".agents/notes/bookmark-lifecycle-DECISIONS.md", "block": 2,
      "file": "docs/diagrams/bookmark-lifecycle/01-lifecycle-v2.mmd" }
  ],
  "code_paths":  ["src/", "backend/app/", "frontend/"],   // 「改代码」的范围 ✓
  //   ⚠️ **必须换成你自己项目的源码目录** ✓
  //     默认候选集只是**启发式起点** ✓ → 猜错时 doctor ⑥ 会报 ✗ + sync 会警告 ✓
  //     （目录都不存在 → 声明制会永远放行 ✗ → 门禁静默失效 ✗）
  "checks_file": ".agents/policy-checks.json",    // ✅ 的判据清单（row=该行唯一子串 ✓）
  "baseline":    ".agents/baseline/markdown_ledger_baseline.txt"
}
```

判据清单格式 ✓：

```jsonc
{ "checks": [
  { "row": "① **免费**（`bad`/`NULL`/**仅链接**", "desc": "仅链接+有额 → 免费",
    "cmd": "cd backend && pytest tests/test_x.py::test_ac1 -q" },
  { "row": "§1.17 行5 载体", "desc": "载体裁定（纯文案）", "mode": "manual" }
] }
```

## 4. 新项目 5 步（按成本 ✓）

| 步 | 做什么 | 成本 | 备注 |
|---|---|---|---|
| 1 | 建 Markdown 台账 + 3 个标记 ✓ | 极低 | 第一天就用 ✓ |
| 2 | 建**欠账表**（`⏳` 的唯一去处 ✓，表头含「现状」✓）| 低 | 否则 `⏳` 是孤零零符号 ✗ |
| 3 | **声明制**（`sync` ✓）| 低 | **性价比最高** ✓ |
| 4 | 挂三条门禁 + ratchet 基线 ✓ | 中 | 有点规模再上 ✓ |
| 5 | 给 `✅` 配可执行判据 ✓ | 中高 | 政策行 ≥20 条再上 ✓ **唯一能治「✅ 假绿灯」✗** |

## 4.5 §L — 怎么写台账（`@skill 帮我写台账` 时照这个做 ✓）

**模板**：`templates/LEDGER-TEMPLATE.md` ✓（复制到 `.agents/notes/<域>-DECISIONS.md` ✓）

四条硬规则 ✓：
1. 政策 = **首列数字的表格行** ✓（`| 3 | 触发 | 政策 | 代码位 | 状态 |` ✓）
2. 每行**必须**带 `✅` / `⏳` / `❓` ✓（无标记 = 未定 ✗ 会被 ratchet 拦 ✓）
3. `⏳` 行**必须**写 `§4-#N` ✓（指向欠账表 ✓）；`❓` 指向待定表 ✓
4. 台账里**不要**写「谁记得当时怎么想」✗ —— 只写**政策**（用户可见结果 ✓）与**代码位** ✓

验收（写完必须跑 ✓）：
```bash
python3 "$SK" markers --coverage   # 新增无标记行 → unmarked 上涨 → ❌ 拦
```

## 4.6 §M — 怎么标标记（`@skill 帮我标台账` 时照这个做 ✓）

1. 读代码定事实（`grep`/读函数 ✓）→ 已实现 `✅` / 政策定了但没做 `⏳` / 没拍板 `❓`
2. `✅` 后面写**代码位**（`file:line` ✓）或「—（见判据）」✓
3. `⏳` 后面写 `§4-#N` ✓；`❓` 后面写待定表编号 ✓
4. 推荐：给 `✅` 在 `.agents/policy-checks.json` 加判据 ✓（没判据的 ✅ ≈ 绿灯泡 ✗）
5. 跑 `markers --coverage` ✓ → 绿了就把基线数字**手动调低**到新值 ✓（不调 = 留了余量 ✗）

⚠️ **别为了变绿而标 ✅** ✗ ✗ —— 本 skill **抓不到**「标的和做的不符」✗（已知边界 ✓），靠人抽查 + 独立评审 ✓。

## 5. 与 vibe-coding 的分工（同装时必读 ✓）

| | vibe-coding | 本 skill |
|---|---|---|
| 管 | **过程**（spec→plan→commit→evidence→review→retro ✓）| **一致性**（政策状态 / 台账↔图 ✓）|
| 状态词 | `draft/in-progress/done` ✓ | `✅/⏳/❓` ✓ |
| 钩子 | 自己拥有 `commit-msg`/`pre-commit` ✓ | **只追加** ✗ 不接管 ✓ |

> 两套状态词**正交** ✓：spec 可以 `done` ✓ 而它写的政策仍是 `⏳` ✗ ✓

## 6. 已知未覆盖（别当万能 ✗）

1. **不自动同步文档** ✗（只拦不写 ✓）
2. **判不了语义** ✗ —— 把 bug 写成政策 → 照样绿 ✗ ✗
3. **`Policy-No-Change` 是自声明** ✗ —— 查不了真假 ✓ 靠评审/审计 ✓
4. **范围外**：`scripts/` / CI 配置改动 ✗
5. **小项目可能过重** ✗ —— 政策 <10 条 / <3 人 → 只做 1+2+3 步 ✓
6. **渲染不在本 skill** ✗ —— 只**比对**，生成 `.mmd` 仍是宿主项目的渲染脚本 ✓（避免依赖 mermaid-cli ✗）
7. **pi 扩展只覆盖 pi** ✗ —— 且**装项目级** ✓；其它 Agent 只有 L0 钩子 + L1 `status` ✓
