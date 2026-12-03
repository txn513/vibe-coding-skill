#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""markdown-ledger-diagrams —— 只支持「**Markdown 台账 + mermaid 图源写在台账里**」✗

作用（4 件 ✓）：① 政策行标记覆盖率 ratchet ② `⏳` 必须指到欠账表 ③ 图源(台账里第 N 个
mermaid 块) ↔ 磁盘 `.mmd` **逐字一致** ✓ ④ 改代码必须声明政策影响（`Policy-No-Change:` ✓）

子命令：
  sync <commit-msg-file>    声明制（挂 commit-msg ✓）
  markers --coverage        标记覆盖率（挂 pre-commit ✓ ratchet 只许降 ✗）
  markers                   真跑 `checks_file` 里的 auto 判据（CI/手工 ✓）
  diagrams                  图源 ↔ .mmd 逐字比对（改图必改源 ✗）
  --selftest                反向探针（证明「故意违规会红」✗ R-D-119 ✓）
  --config <path>           显式配置（默认读 <root>/.agents/markdown-ledger.json ✓）

配置 5 个旋钮（默认值 = 「.agents/notes/*-DECISIONS.md + docs/diagrams/**」约定 ✓）：
  ledger           政策台账文件 glob（可多个 ✓）
  diagrams         [{source, block, file}] —— source 的第 block 个 mermaid 块应等于 file ✓
  code_paths       「改代码」的路径前缀 ✓
  checks_file      ✅ 行的判据清单（JSON ✓ row=台账该行唯一子串 ✓）
  baseline         覆盖率 ratchet 基线 ✓

⚠️ 不支持（明说 ✗）：ADR / YAML / Confluence / Word / 非 git 项目 —— 本项目用户不用 ✓
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import pathlib
import re
import subprocess
import sys

CFG_REL = ".agents/markdown-ledger.json"
DEFAULTS = {
    "ledger": [".agents/notes/*-DECISIONS.md"],
    "diagrams": [],
    # 🔴 2026-12-03 评审 r6 blocking#1：默认值原是**某个项目专属**的目录
    #   （["backend/app/", "frontend/"]）→ 装到别的项目后，这些目录不存在
    #   → sync 判定「任何文件都不算改代码」→ **声明制门禁静默失效** ✗（且无提示 ✗）
    #   → 改成**通用候选集**（覆盖绝大多数项目的源码目录形态）✓
    #   → 并且 doctor 会校验「至少一个前缀在磁盘上真的存在」（否则报 ✗ 并提示手填）✓
    "code_paths": ["src/", "lib/", "app/", "backend/", "frontend/", "server/", "packages/"],
    "checks_file": ".agents/policy-checks.json",
    "baseline": ".agents/baseline/markdown_ledger_baseline.txt",
    "row_re": r"^\|\s*\d+\s*\|",
    "exempt": ["命名表", "文案", "§6"],   # ⚠️ 用「文案」不用「文案清单」✗ —— 实际标题是「toast 文案覆盖清单」✗（2026-10-19 冒烟踩到 ✓）
    "gap_table_marker": "现状",
    "markers": ["✅", "⏳", "❓"],
}


def project_root() -> pathlib.Path:
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return pathlib.Path(r.stdout.strip())
    except Exception:  # noqa: BLE001
        pass
    return pathlib.Path.cwd()


def load_cfg(root: pathlib.Path, explicit: str | None) -> dict:
    cfg = dict(DEFAULTS)
    p = pathlib.Path(explicit) if explicit else root / CFG_REL
    if p.is_file():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
        print(f"[cfg] {p.name} ✓")
    else:
        print(f"[cfg] 无配置 → 用默认约定 ✓（台账 {DEFAULTS['ledger']} · 图 {len(cfg['diagrams'])} 条映射）")
    return cfg


def ledger_files(root: pathlib.Path, cfg: dict) -> list[pathlib.Path]:
    out: list[pathlib.Path] = []
    for pat in cfg["ledger"]:
        out.extend(sorted(f for f in root.glob(pat) if f.is_file()))
    return out


def policy_rows(root: pathlib.Path, cfg: dict) -> list[tuple[str, int, str]]:
    rows: list[tuple[str, int, str]] = []
    rr = re.compile(cfg["row_re"])
    for f in ledger_files(root, cfg):
        head = ""
        for i, ln in enumerate(f.read_text(encoding="utf-8").split("\n"), 1):
            if ln.startswith("#"):
                head = ln
                continue
            if rr.match(ln) and not any(k in head for k in cfg["exempt"]):
                rows.append((str(f.relative_to(root)), i, ln))
    return rows


def mermaid_block(src: pathlib.Path, want: int) -> str | None:
    """与项目 render_diagrams.sh 的 extract() 逐字同义 ✓（`$0 == \"```mermaid\"` 计数，到 ``` 结束）"""
    if not src.is_file():
        return None
    n, on, buf = 0, False, []
    for ln in src.read_text(encoding="utf-8").split("\n"):
        if ln == "```mermaid":
            n += 1
            if n == want:
                on = True
            continue
        if on and re.fullmatch(r"```\s*", ln):
            break
        if on:
            buf.append(ln)
    return "\n".join(buf) if buf else None


# ── ① sync 声明制 ──
def cmd_sync(root: pathlib.Path, cfg: dict, msg_file: str | None) -> int:
    changed = [x for x in subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=root,
                                         capture_output=True, text=True).stdout.split("\n") if x.strip()]
    # 🔴 评审 r6 blocking#1：**无论拦截还是放行**都打印实际生效的 code_paths
    #   → 用户能看出「它认的源码目录是哪些」→ 配置错了能立刻发现（不再静默 ✓）
    _existing = [p_ for p_ in cfg["code_paths"] if (root / p_).exists()]
    print(f"[cfg] 生效的 code_paths: {cfg['code_paths']}（本仓存在: {_existing or '一个都没有 ✗'}）")
    if cfg["code_paths"] and not _existing:
        print("⚠️  警告：生效的 code_paths 在本仓**一个都不存在** → 声明制会永远放行 ✗"
              "（请手填你的源码目录，如 src/）", file=sys.stderr)
    if not any(any(f.startswith(p) or fnmatch.fnmatch(f, p) for p in cfg["code_paths"]) for f in changed):
        print("OK ledger-sync: 本次无代码目录改动 → 放行 ✓")
        return 0
    if any(f.startswith(".agents/notes/") or f.startswith("docs/diagrams/") for f in changed):
        print("OK ledger-sync: 同批带了台账/图变化 ✓ → 放行")
        return 0
    msg = pathlib.Path(msg_file).read_text(encoding="utf-8", errors="ignore") if msg_file and pathlib.Path(msg_file).is_file() else ""
    if re.search(r"(?im)^\s*Policy-No-Change:\s*\S", msg):
        print("OK ledger-sync: 声明 Policy-No-Change（自声明 ✓ 评审会复核 ✗）→ 放行")
        return 0
    print("🚫 ledger-sync 拦截：改了代码 ✗ 但没动台账/图 ✗ 也没写 Policy-No-Change ✗", file=sys.stderr)
    print("   出路：① 同批改台账/图 ✓ ② message 加 `Policy-No-Change: <一句话理由>` ✓", file=sys.stderr)
    return 1


# ── ② markers：覆盖率 + 判据 ──
def load_checks(root: pathlib.Path, cfg: dict) -> list[dict]:
    p = root / cfg["checks_file"]
    if not p.is_file():
        return []
    d = json.loads(p.read_text(encoding="utf-8"))
    return d.get("checks", d if isinstance(d, list) else [])


def _baseline(root: pathlib.Path, cfg: dict) -> tuple[pathlib.Path, dict]:
    """基线文件 = `k=v` 多行 ✓（missing / unmarked / unlinked_todo ✓ 只许降 ✗）"""
    bp = root / cfg["baseline"]
    bl: dict[str, int] = {}
    if bp.is_file():
        for ln in bp.read_text(encoding="utf-8").split("\n"):
            kv = ln.split("=", 1)
            if len(kv) == 2 and kv[1].strip().isdigit():
                bl[kv[0].strip()] = int(kv[1].strip())
    return bp, bl


def cmd_markers(root: pathlib.Path, cfg: dict, coverage_only: bool) -> int:
    rows = policy_rows(root, cfg)
    checks = load_checks(root, cfg)
    if coverage_only:
        mk = cfg["markers"]
        # ① ✅ 行必须有判据（否则「假绿灯」✗）
        okr = [r for r in rows if "✅" in r[2]]
        missing = [r for r in okr if not any(c.get("row", "\0") in r[2] for c in checks)]
        # ② 无标记的政策行 = 未定 ✗（fail-closed ✓）+ 当前图里的政策节点
        unmarked = [r for r in rows if not any(m in r[2] for m in mk)]
        if cfg["diagrams"]:                       # 约定：diagrams[0] = **当前版**图 ✓（冻结历史快照不参与 ✗）
            cur = cfg["diagrams"][0]
            blk = mermaid_block(root / cur["source"], int(cur["block"])) or ""
            unmarked += [(cur["file"], 0, ln) for ln in blk.split("\n")
                         if any(k in ln for k in ("政策", "未实现", "待改")) and not any(m in ln for m in mk)]
        # ③ `⏳` 必须指到待改点（§4 / #N ✓）否则只是个孤零零的符号 ✗
        unlinked: list[tuple[str, int, str]] = []
        for f in ledger_files(root, cfg):
            for i, ln in enumerate(f.read_text(encoding="utf-8").split("\n"), 1):
                if "⏳" in ln and not ln.startswith("|") and not re.search(r"§4|待改点|#\d+", ln):
                    unlinked.append((str(f.relative_to(root)), i, ln))
        cur_v = {"missing": len(missing), "unmarked": len(unmarked), "unlinked_todo": len(unlinked)}
        bp, base = _baseline(root, cfg)
        if not base:                              # bootstrap：首跑写当前值 ✓（之后只许降 ✗）
            bp.parent.mkdir(parents=True, exist_ok=True)
            bp.write_text("# markdown-ledger ratchet 基线（只许降 ✗ 禁止调高 ✗）\n"
                          + "".join(f"{k}={v}\n" for k, v in cur_v.items()), encoding="utf-8")
            print(f"[cov] 首跑已写基线 ✓ missing={cur_v['missing']} unmarked={cur_v['unmarked']} unlinked_todo={cur_v['unlinked_todo']}")
            return 0
        bad: list[str] = []
        for k, v in cur_v.items():
            b = base.get(k, 0)                    # 基线缺键 = 0 ✓（严格 ✗）
            print(f"[cov] {k}: {v} ≤ {b} {'✓' if v <= b else '❌ 新增'}")
            if v > b:
                bad.append(k)
        offenders = {"missing": missing, "unmarked": unmarked, "unlinked_todo": unlinked}
        for k in bad:
            for f, i, ln in offenders[k][:5]:
                print(f"      · {f}{':' + str(i) if i else ''}: {ln.strip()[:60]}")
        if "missing" in bad:
            print(f"      → 给该 ✅ 行在 {cfg['checks_file']} 加判据（row=该行唯一子串 ✓）或 mode=manual ✓")
        if "unmarked" in bad:
            print("      → 补 ✅/⏳/❓（无标记 = 视为未定 ✗）")
        if "unlinked_todo" in bad:
            print("      → 补 `§4-#N` 指向待改点 ✓")
        return 0 if not bad else 1
    auto = [c for c in checks if c.get("mode", "auto") == "auto"]
    fails = 0
    for c in auto:
        r = subprocess.run(c["cmd"], shell=True, cwd=str(root), capture_output=True, text=True, timeout=900)
        if r.returncode == 0:
            print(f"  ✓ {c['desc']}")
        else:
            fails += 1
            print(f"  ✗ {c['desc']} —— {' | '.join((r.stdout or r.stderr).strip().split(chr(10))[-3:])[:140]}")
    print(f"── 判据 {len(auto) - fails}/{len(auto)} 通过" + (f" · 人工项 {len(checks) - len(auto)}（未自动验证 ✗）" if len(checks) > len(auto) else ""))
    return 0 if fails == 0 else 1


# ── ③ diagrams：图源 ↔ .mmd 逐字 ──
def cmd_diagrams(root: pathlib.Path, cfg: dict) -> int:
    maps = cfg["diagrams"]
    if not maps:
        print("· 未配置 diagrams 映射 → 跳过 ✗（配置格式见 SKILL.md §3）")
        return 0
    bad = 0
    for m in maps:
        src = root / m["source"]
        tgt = root / m["file"]
        want = mermaid_block(src, int(m["block"]))
        if want is None:
            print(f"  ✗ {m['source']} 第 {m['block']} 个 mermaid 块不存在 ✗")
            bad += 1
            continue
        if not tgt.is_file():
            print(f"  ✗ 产物缺失: {m['file']} ✗（跑渲染脚本 ✓）")
            bad += 1
            continue
        same = want.rstrip("\n") == tgt.read_text(encoding="utf-8").rstrip("\n")
        print(f"  {'✓' if same else '✗'} {m['file']} ↔ {m['source']}#{m['block']}" + ("" if same else "  ← 漂移 ✗ 改图必改源 ✓"))
        bad += 0 if same else 1
    print(f"── 图源比对：{len(maps) - bad}/{len(maps)} 一致")
    return 0 if bad == 0 else 1


# ── ⑨ init / doctor / uninstall（分享给别人时的一键安装 ✓）──
BEGIN = "# >>> markdown-ledger-diagrams（由 init 生成 ✓ 删掉本段即卸载 ✓）"
END = "# <<< markdown-ledger-diagrams"


def hook_dir(root: pathlib.Path) -> pathlib.Path:
    """装到**生效**的那个钩子目录 ✓（core.hooksPath 设了就不能写 .git/hooks ✗ 那里根本不会跑 ✗）"""
    try:
        r = subprocess.run(["git", "config", "core.hooksPath"], cwd=root, capture_output=True, text=True, timeout=10)
        p = r.stdout.strip()
    except Exception:  # noqa: BLE001
        p = ""
    if p:
        hp = pathlib.Path(p)
        return hp if hp.is_absolute() else root / hp
    return root / ".git" / "hooks"


# 🔴 段的**前提守卫**（2026-12-03，`feat-ledger-diagrams-package` 评审 r3/r4 的结论）：
#   段插在**可执行体开头**（宿主自己的早退守卫之前）→ 必须**自带前提检查** ✗
#   否则会绕过宿主「没有 python3 就放行」的守卫语义 → 没装 python3 的机器上每次提交被挡死 ✗
_GUARD_HEAD = [
    "if command -v python3 >/dev/null 2>&1; then",
    # **运行时解析**（绝不烘绝对路径）：改目录 / 换机器 / 换 symlink 都不断链 ✓
    '  _MDL_SK="$(git rev-parse --show-toplevel 2>/dev/null)/scripts/markdown_ledger_diagrams.py"',
    '  if [ -f "$_MDL_SK" ]; then',
]
_GUARD_TAIL = [
    "  else",
    '    echo "⚠️  台账门禁脚本缺失 → 跳过（不阻断提交）" >&2',
    "  fi",
    "else",
    '  echo "⚠️  没有 python3 → 台账门禁跳过（不阻断提交）" >&2',
    "fi",
    "unset _MDL_SK",   # 不污染宿主的全局命名空间
]
# 非 shell 钩子（`#!/usr/bin/env python3` 等）→ 注入 bash 段会让它**直接语法错** → 装完再也提交不了 ✗
_SHELLS = ("sh", "bash", "dash", "ksh", "zsh")
# 本 skill 生成过的**固定行**（用于 uninstall 识别「半标记残留」——
#   用户手删了 BEGIN 或 END 时，只靠标记行会判错极性 ✗ 2026-12-03 评审 r2 blocking#1）
_OWN_BODY = [
    'python3 "$_MDL_SK" sync "$1" || exit 1',
    'python3 "$_MDL_SK" diagrams || exit 1',
    'python3 "$_MDL_SK" markers --coverage || exit 1',
]


# 🔴 2026-12-03 评审 r3 blocking#1：**不能**把 `else` / `fi` / `if command -v python3 …` 当成
#   「本段固定行」—— 它们是**通用 shell 行**，用户自己的钩子里也有；全文件删除会删坏用户的钩子 ✗
#   → 只有「本段**独有**行」（含 `_MDL_SK` 或我们特有的文案）才允许在段外单独删
_GUARD_UNIQUE = [
    '  _MDL_SK="$(git rev-parse --show-toplevel 2>/dev/null)/scripts/markdown_ledger_diagrams.py"',
    '    echo "⚠️  台账门禁脚本缺失 → 跳过（不阻断提交）" >&2',
    '  echo "⚠️  没有 python3 → 台账门禁跳过（不阻断提交）" >&2',
    "unset _MDL_SK",
]


def _unique_own_lines() -> set:
    """本段**独有**行（段外出现也只可能是本 skill 的残留 → 可安全删除）"""
    return {ln.strip() for ln in [BEGIN, END] + _GUARD_UNIQUE
            + ["    " + b for b in _OWN_BODY]}
# install.sh 写的段用的是另一套标记 → 见过就**不重复接**（否则 diagrams/markers 会跑两遍）
_ALIEN_MARKER = "# >>> ledger-diagrams"


def _interp_of(shebang: str) -> str:
    """从 shebang 里取**解释器名**（`#!/usr/bin/env -S bash -e` → `bash`）"""
    rest = shebang.strip()
    if rest.startswith("#!"):
        rest = rest[2:]
    toks = rest.split()
    if not toks:
        return ""
    interp = toks[0]
    if interp.rsplit("/", 1)[-1] == "env":
        toks = toks[1:]
        while toks and toks[0].startswith("-"):   # env 的 -S / -i 等
            toks = toks[1:]
        interp = toks[0] if toks else ""
    return interp.rsplit("/", 1)[-1]


def _install_hook(path: pathlib.Path, body: list[str], dry: bool) -> str:
    """幂等 ✓ 备份 ✓ 段插在**可执行体开头**（shebang 之后、任何早退守卫之前 ✓）
    🔴 返回串以 `✗` 开头 = **拒绝注入**（调用方据此返回非 0）"""
    block = [BEGIN] + _GUARD_HEAD + ["    " + ln for ln in body] + _GUARD_TAIL + [END]
    if path.is_file():
        # 🔴 字节读 + surrogateescape 写回：不改用户的非 UTF-8 字节、不把 CRLF 归一化成 LF
        raw = path.read_bytes().decode("utf-8", errors="surrogateescape")
        nl = "\r\n" if "\r\n" in raw else "\n"
        txt = raw.replace("\r\n", "\n")
        # 幂等键 = 段标记**成对**存在（裸文件名会被「注释里提到」误判 ✗）
        if BEGIN in txt and END in txt:
            return f"· {path.name}: 已含本段 ✓ 跳过（幂等 ✓）"
        # install.sh 已经接过了 → 不重复接（子串判断：它的标记行后面还带说明文字 ✗ 整行相等会恒不命中）
        if _ALIEN_MARKER in txt:
            return f"· {path.name}: 已由 install.sh 接好（`{_ALIEN_MARKER}` 段）✓ 跳过（不重复接 ✓）"
        lines = txt.rstrip("\n").split("\n")
        # 非 shell 钩子 → 注入 bash 段会让它**直接语法错**（装完再也提交不了 ✗）→ 拒绝
        if lines and lines[0].startswith("#!"):
            _ip = _interp_of(lines[0])
            if _ip not in _SHELLS:
                return (f"✗ {path.name}: 不是 shell 钩子（shebang: {lines[0].strip()}）→ **拒绝注入**"
                        f"（该文件未改动 ✓ 请手工接线）")
        # 🔴 落点 = **可执行体开头**：shebang 之后、跳过注释与空行、任何早退守卫之前
        #   「末尾」/「最后一个 exit 之前」都会被宿主的早退守卫挡住 → 段永不执行 ✗
        at = 1 if lines and lines[0].startswith("#!") else 0
        while at < len(lines) and (not lines[at].strip() or lines[at].strip().startswith("#")):
            at += 1
        new = lines[:at] + block + [""] + lines[at:]
        how = f"插在第 {at + 1} 行（可执行体开头 ✓）"
        if not dry:
            path.with_suffix(path.suffix + ".bak").write_bytes(raw.encode("utf-8", errors="surrogateescape"))
            path.write_bytes(nl.join(new).encode("utf-8", errors="surrogateescape") + nl.encode())
            # 🔴 只保证可执行，**不放宽**用户故意设的权限（install.sh 同口径）
            path.chmod(path.stat().st_mode | 0o100)
        return f"✓ {path.name}: 追加 ✓ {how}（已备份 .bak ✓ 可执行位 ✓）"
    if not dry:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/usr/bin/env bash\n" + "\n".join(block) + "\n", encoding="utf-8")
        path.chmod(0o755)
    return f"✓ {path.name}: **新建** ✓（含 shebang + chmod +x ✓）"


def cmd_init(root: pathlib.Path, cfg: dict, dry: bool) -> int:
    if subprocess.run(["git", "rev-parse", "--git-dir"], cwd=root, capture_output=True).returncode != 0:
        print("✗ 不是 git 仓库 → 声明制用不了 ✗（其他检查仍可跑 ✓）", file=sys.stderr)
        return 1
    hd = hook_dir(root)
    sk = pathlib.Path(__file__).resolve()
    print(f"[init] 钩子目录 = {hd}{'（core.hooksPath ✓）' if hd != root / '.git' / 'hooks' else ''}")
    # 🔴 钩子体用的是**运行时解析** `$(git rev-parse --show-toplevel)/scripts/markdown_ledger_diagrams.py`
    #   → 项目里必须有这份脚本，否则钩子只会打「脚本缺失 → 跳过」= **门禁空转** ✗（与 install.sh 同口径：都装一份）
    _dst = root / "scripts" / "markdown_ledger_diagrams.py"
    if _dst.resolve() != sk:
        _sd = root / "scripts"
        if _sd.exists() and not _sd.is_dir():
            print(f"✗ {_sd} 是普通文件（不是目录）→ 无法放置 CLI ✗ 请先处理它", file=sys.stderr)
            return 1
        if not dry:
            _sd.mkdir(parents=True, exist_ok=True)
            if _dst.is_file() and _dst.read_bytes() != sk.read_bytes():
                # 🔴 目标已存在且内容不同 → **先备份**（与 install.sh 同口径，不静默覆盖用户改动）
                _bak = _dst.with_suffix(_dst.suffix + ".bak")
                _bak.write_bytes(_dst.read_bytes())
                print(f"   ⚠️  已备份原 scripts/markdown_ledger_diagrams.py → {_bak.name}")
            _dst.write_bytes(sk.read_bytes())
            _dst.chmod(0o755)
        print(f"✓ scripts/markdown_ledger_diagrams.py: 已复制一份到本项目 ✓（钩子靠它定位 ✓）")
    else:
        print("· scripts/markdown_ledger_diagrams.py: 就是本脚本 ✓ 跳过")
    # 🔴 **commit-msg 侧只写子钩子**（G-9）：`commit-msg` 本体归 gate-kit dispatcher 独占
    #   → 抢同一个文件 = 后跑的覆盖先跑的 = 三方门禁静默失效 ✗
    _bad = 0
    _out = _install_hook(hd / "commit-msg.ledger", ['python3 "$_MDL_SK" sync "$1" || exit 1'], dry)
    print(" " + _out)
    _bad += 1 if _out.startswith("✗") else 0
    _disp = hd / "commit-msg"
    _has_disp = _disp.is_file() and "gate-kit: dispatcher" in _disp.read_text(encoding="utf-8", errors="ignore")
    if not _has_disp:
        print("   ⚠️  本项目没有 gate-kit dispatcher → `commit-msg.ledger` 不会自动被调用")
        print("      （可手工跑 `bash .git/hooks/commit-msg.ledger <msgfile>`；或先跑 gate-kit 的 install.sh）")
    _out = _install_hook(hd / "pre-commit",
                         ['python3 "$_MDL_SK" diagrams || exit 1',
                          'python3 "$_MDL_SK" markers --coverage || exit 1'], dry)
    print(" " + _out)
    _bad += 1 if _out.startswith("✗") else 0
    # ── pi 扩展：**只装项目级** ✓ 绝不写 ~/.pi/agent/extensions/ ✗（2026-10-19 用户明确 ✗）──
    ext_src = sk.parent.parent / "pi-extension"
    ext_dir = root / ".pi" / "extensions"
    if (root / ".pi").is_dir() and ext_src.is_dir():
        for fn in ("ledger-nudge.ts", "ledger-nudge-logic.mjs", "ledger-nudge.test.mjs"):
            src_f, dst = ext_src / fn, ext_dir / fn
            if not src_f.is_file():
                continue
            if dst.is_file() and dst.read_bytes() == src_f.read_bytes():
                print(f"· .pi/extensions/{fn}: 已是最新 ✓ 跳过")
                continue
            if not dry:
                ext_dir.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src_f.read_bytes())
            print(f"✓ .pi/extensions/{fn}: 已安装 ✓（**项目级** ✓）")
        print("  ⚠️ 扩展**只装本项目** ✓ —— 绝不写 ~/.pi/agent/extensions/ ✗（全局化会波及所有项目 ✗）")
        print("  ⚠️ 装完需 **reload pi** 才生效 ✗（新扩展不重载不加载 ✓）")
    else:
        print("· 未装 pi 扩展 ✗（本项目没有 .pi/ → 不是 pi 项目 ✓ 不需要 ✓；其它 Agent 靠钩子+status ✓）")
    cfgp = root / CFG_REL
    if cfgp.is_file():
        print(f"· {CFG_REL}: 已存在 ✓ 未动 ✗")
    else:
        found = sorted(root.glob(".agents/notes/*-DECISIONS.md"))
        CODE_CANDIDATES = ["backend/app/", "frontend/", "src/", "app/", "lib/", "packages/", "server/", "client/"]
        detected = [c for c in CODE_CANDIDATES if (root / c).exists()]
        if found:
            if not dry:
                cfgp.parent.mkdir(parents=True, exist_ok=True)
                cfgp.write_text(json.dumps({
                    "_comment": "由 init 生成 ✓ 图源映射 diagrams 需手工填（机器猜不出你的图 ✗）；code_paths 只做了启发式探测 ✗ 请核一遍 ✓",
                    "ledger": [str(f.relative_to(root)) for f in found],
                    "diagrams": [],
                    "code_paths": detected,
                    "checks_file": DEFAULTS["checks_file"],
                    "baseline": DEFAULTS["baseline"],
                }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"✓ {CFG_REL}: 已根据检测到的 {len(found)} 份台账生成 ✓（diagrams 留空待填 ✗）")
            print(f"  code_paths 探测到 {len(detected)} 个: {detected if detected else '无 ✗'}")
        else:
            print(f"· {CFG_REL}: 未生成 ✗（没找到 .agents/notes/*-DECISIONS.md → 不瞎猜 ✓）")
        if found and not detected:
            print("  ⚠️ code_paths 为空 ✗ → 声明制会**永远放行** ✗（write 代码不会报 ✗）→ 必须手填你的源码目录 ✓")
    rows = policy_rows(root, cfg)
    if not rows:
        print("· 基线未建 ✗（台账里 0 条政策行 ✓ 写了台账后第一次跑 markers --coverage 会自动建 ✓）")
        print("  ⚠️ 不能在这里先写个 0/0/0 的基线 ✗ —— 那会让你写完台账后**首次提交就被打回** ✗（2026-10-19 实测踩到 ✓）")
    elif not dry:
        r = subprocess.run([sys.executable, str(sk), "markers", "--coverage"], cwd=str(root), capture_output=True, text=True, timeout=300)
        for ln in (r.stdout or "").strip().split("\n")[-3:]:
            print(" " + ln)
    print("\n── 下一步 ──")
    print("  ① 写台账（SKILL.md §L 有模板 ✓）② 每条政策行带 ✅/⏳/❓ ✓ ③ 跑 doctor 验 ✓")
    print("  ⚠️ 台账里 **0 条政策行** = 永远绿 ✗（门禁只保护你写下的政策 ✓ 不替你想政策 ✗）")
    if _bad:
        print(f"\n✗ {_bad} 个钩子**拒绝注入**（见上）→ 那些位置请手工接线 ✓", file=sys.stderr)
        return 1
    return 0


def cmd_doctor(root: pathlib.Path, cfg: dict) -> int:
    hd = hook_dir(root)
    fails: list[str] = []

    def chk(ok: bool, label: str, hint: str = "") -> None:
        print(f"  {'✓' if ok else '✗'} {label}" + ("" if ok else f"  → {hint}"))
        if not ok:
            fails.append(label)

    if subprocess.run(["git", "rev-parse", "--git-dir"], cwd=root, capture_output=True).returncode != 0:
        print("✗ 不是 git 仓库 → 声明制无法使用 ✗")
        return 1
    chk((root / CFG_REL).is_file(), f"① 配置 {CFG_REL} 存在", "跑 init ✓ 或手建（可零配置 ✓）")
    for name, needles in (("commit-msg.ledger", "sync"), ("pre-commit", "markers")):
        p = hd / name
        has = p.is_file() and "markdown_ledger_diagrams.py" in p.read_text(encoding="utf-8", errors="ignore") \
            and needles in p.read_text(encoding="utf-8", errors="ignore")
        _num = "②" if name == "commit-msg.ledger" else "③"
        chk(has, f"{_num} {name} 调本 skill", f"跑 init ✓（或手工追加到 {p}）")
        if p.is_file():
            chk(bool(p.stat().st_mode & 0o111), f"   {name} 可执行位", "chmod +x ✗（漏了=静默不跑 ✗）")
    chk((root / cfg["baseline"]).is_file(), "④ ratchet 基线存在", "跑一次 markers --coverage 自动建 ✓")
    maps = cfg["diagrams"]
    missing = [m["file"] for m in maps if not (root / m["file"]).is_file()] if maps else []
    chk(not missing, f"⑤ 图源映射（{len(maps)} 条 ✓）", f"缺产物: {missing[:2]}" if missing else "")
    _cp = cfg["code_paths"]
    _cp_exist = [p_ for p_ in _cp if (root / p_).exists()]
    chk(bool(_cp), "⑥ code_paths 非空（否则声明制永远放行 ✗）", "在配置里填你的源码目录 ✓ 如 src/ ✓")
    # 🔴 评审 r6 blocking#1：只查「非空」是**假绿** —— 默认值指向**别的项目**的目录时也非空，
    #   但在本仓一个都不存在 → sync 永远放行 → 声明制**静默失效** ✗
    chk(bool(_cp_exist),
        f"⑥ code_paths 至少一个前缀在本仓存在（生效: {_cp_exist or '一个都没有 ✗'}）",
        f"当前 code_paths={_cp} 在本仓都不存在 → 声明制会永远放行 ✗ → 请手填你的源码目录（如 src/）✓")
    print("\n" + ("✓ 全部就绪 ✓ → 现在跑 markers --coverage / diagrams 做真检查 ✓" if not fails
                  else f"✗ {len(fails)} 项待办 → 跑 init 可一键补齐 ✓（只读体检 ✓ 本命令不写文件 ✗）"))
    return 0 if not fails else 1


def cmd_uninstall(root: pathlib.Path) -> int:
    hd = hook_dir(root)
    bad = 0
    # 🔴 只删自己写的子钩子（G-9）—— `commit-msg` 本体是 dispatcher / vibe 的 ✗
    for name in ("commit-msg.ledger", "pre-commit"):
        p = hd / name
        if not p.is_file():
            continue
        raw = p.read_bytes().decode("utf-8", errors="surrogateescape")
        nl = "\r\n" if "\r\n" in raw else "\n"
        txt = raw.replace("\r\n", "\n")
        uniq = _unique_own_lines()
        stripped = {ln.strip() for ln in txt.split("\n")}
        lines = txt.split("\n")
        idx_b = [i for i, ln in enumerate(lines) if ln.strip() == BEGIN.strip()]
        idx_e = [i for i, ln in enumerate(lines) if ln.strip() == END.strip()]
        # 🔴 2026-12-03 评审 r4 blocking#1/#2：**只按标记区间精确删**，不对行内容做任何猜测。
        #   之前按「连续本段行块」判（行集合 + 阈值）在两种真实布局下都出过事故：
        #     · 分隔空行被删掉时，用户的 `if command -v python3 …` 被并进块里删掉 → 语法错
        #     · 段被删到只剩两个标记时，块只有 2 行 < 阈值 → 标记不删却打印「已移除」
        #   → 现在：**一个或多个完整段** = 逐个精确删区间（多个完整段是正常情况，照删 ✓）；
        #     残缺（半标记）/ 标记重复（B,B 或 E,E）/ 顺序异常 / 末尾未闭合 = **一律不动 + 明确报错**
        #     （r1 原始期望就允许「明确报错要求人工处理」，只是不许谎报成功）
        # 🔴 2026-12-03 评审 r5 blocking#1：必须**严格交替** B,E,B,E… 才配对。
        #   原来「每个 BEGIN 挑其后第一个 END」会让 B,B,E,E 得到**重叠对** [(1,3),(2,3)]，
        #   再按原下标逆序删 → 第二次删除越过 END → **吃掉区间外的用户行**，还报「其余部分未动 ✓」✗
        pairs, ok_pairs, cur_b, expect_b = [], True, None, True
        seq = sorted([(i, 0) for i in idx_b] + [(i, 1) for i in idx_e])
        for i, kind in seq:
            if kind == 0:                      # BEGIN
                if not expect_b:
                    ok_pairs = False
                    break
                cur_b, expect_b = i, False
            else:                              # END
                if expect_b or cur_b is None:
                    ok_pairs = False
                    break
                pairs.append((cur_b, i))
                cur_b, expect_b = None, True
        if expect_b is False:                  # 最后一个 BEGIN 没有闭合
            ok_pairs = False
        if not idx_b and not idx_e:
            if len(uniq & stripped) < 2:
                print(f"· {name}: 没有本 skill 段 ✓ 未动（不谎报「已移除」✗）")
                continue
            ok_pairs = False  # 有本段独有行但一个标记都没有 → 也是残缺，不猜
        if not ok_pairs:
            print(f"✗ {name}: 检测到**残缺/异常的段标记**（BEGIN×{len(idx_b)} / END×{len(idx_e)}）"
                  f"→ 为避免误删你自己的代码，**未改动该文件**", file=sys.stderr)
            print(f"   请手工删除包含 `_MDL_SK` 的那几行（或先恢复成完整的 BEGIN/END 段再跑 uninstall）",
                  file=sys.stderr)
            bad += 1
            continue
        for b, e in reversed(pairs):
            del lines[b:e + 1]
        rest = "\n".join(lines).strip()
        # 只剩 shebang / 空白 → 这个文件本来就是本 skill 建的 → 整个删掉 ✓
        if not rest or rest == "#!/usr/bin/env bash":
            p.unlink()
            print(f"✓ {name}: 只含本 skill 段 → 整个文件已删 ✓")
            continue
        p.write_bytes((rest + nl).encode("utf-8", errors="surrogateescape") if rest else b"")
        print(f"✓ {name}: 已移除本 skill 段落 ✓（其余部分未动 ✓）")
    print("· 若要彻底删除：再删 skill 目录 + " + CFG_REL + " ✓")
    if bad:
        print(f"\n✗ {bad} 个钩子有**残缺段**未清理（见上）→ 请手工处理 ✓", file=sys.stderr)
        return 1
    return 0


# ── ⑩ status：开发中途随时评估（不必等到 commit ✗）──
def cmd_status(root: pathlib.Path, cfg: dict, strict: bool) -> int:
    r = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True)
    files = [ln[3:].strip().split(" -> ")[-1] for ln in (r.stdout or "").split("\n") if ln.strip()]
    code, ledged, other = [], [], []
    for f in files:
        if any(f.startswith(p) or fnmatch.fnmatch(f, p) for p in cfg["code_paths"]):
            code.append(f)
        elif f.startswith(".agents/notes/") or f.startswith("docs/diagrams/") or f == CFG_REL:
            ledged.append(f)
        else:
            other.append(f)
    rows = policy_rows(root, cfg)
    cnt = {m: sum(m in x[2] for x in rows) for m in cfg["markers"]}
    _bp, base = _baseline(root, cfg)
    unmarked = sum(1 for x in rows if not any(m in x[2] for m in cfg["markers"]))
    todo = cnt.get("⏳", 0)
    print("自上次提交起（工作区 + 暂存区）：")
    print(f"  代码           {len(code)} 个文件" + (f"   {', '.join(code[:4])}{' …' if len(code) > 4 else ''}" if code else " ✓"))
    print(f"  台账/图        {'已动 ✓ ' + ', '.join(ledged[:3]) if ledged else '未动 ✗'}")
    if other:
        print(f"  其它（不计）   {len(other)} 个文件 ✓")
    print(f"台账政策行（不含命名表/文案清单等豁免节 ✓）  ✅{cnt.get('✅',0)} ⏳{cnt.get('⏳',0)} ❓{cnt.get('❓',0)} ｜ 无标记 {unmarked}（基线 {base.get('unmarked', 0)} ✓）｜ 其中 ⏳ {todo} 条")
    if not code:
        verdict = "✓ 不动代码 → 无需声明"
        bad = False
    elif ledged:
        verdict = "✓ 同批动了台账/图 → 放行路径"
        bad = False
    else:
        verdict = "✗ 动了代码但台账/图未动 → 要么同批改台账 ✓，要么提交写 Policy-No-Change: <理由> ✓"
        bad = True
    print("\n→ " + verdict)
    if bad:
        print("  （本命令只评估不拦 ✗；真正拦在 commit-msg ✓。提前知道可避免返工 ✓）")
    return 1 if (bad and strict) else 0


def selftest(root: pathlib.Path) -> int:
    import tempfile
    fails = 0

    def t(ok: bool, label: str):
        nonlocal fails
        print(("  ✓ " if ok else "  ✗ ") + label)
        fails += 0 if ok else 1

    # ① mermaid 抽取：与项目 render 脚本同义 ✓（含「不是 ```mermaid 开头不算 ✓」与「第二个块 ✓」）
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d) / "a.md"
        p.write_text("前言\n```mermaid\nA-->B\n```\n中间\n```mermaid\nC-->D\n```\n尾巴\n", encoding="utf-8")
        t(mermaid_block(p, 1) == "A-->B", "抽取第 1 个 mermaid 块 ✓")
        t(mermaid_block(p, 2) == "C-->D", "抽取第 2 个 mermaid 块 ✓")
        t(mermaid_block(p, 3) is None, "不存在的块 → None ✓")
        t(mermaid_block(p, 1) != "C-->D", "不会把第 2 块当第 1 块 ✓")
    # ② 政策行正则
    t(bool(re.match(DEFAULTS["row_re"], "| 3 | ✅ 已实现 |")), "识别政策表行 ✓")
    t(not re.match(DEFAULTS["row_re"], "普通段落 ✅"), "普通段落不算政策行 ✓")
    # ③ Policy-No-Change
    t(bool(re.search(r"(?im)^\s*Policy-No-Change:\s*\S", "x\n\nPolicy-No-Change: 纯样式")), "认声明 ✓")
    t(not re.search(r"(?im)^\s*Policy-No-Change:\s*\S", "Policy-No-Change:   "), "空理由不算 ✓")
    # ④ 代码/文档判定
    t(any("backend/app/x.py".startswith(p) for p in DEFAULTS["code_paths"]), "识别代码路径 ✓")
    t(not any(".agents/specs/x.md".startswith(p) for p in DEFAULTS["code_paths"]), "纯文档不算代码 ✓")
    # ⑤ 标记判定 / ⏳ 引用（内联正则 ✓ 与 cmd_markers 同源 ✓）
    t(not any(m in "| 3 | 政策甲 |" for m in DEFAULTS["markers"]), "无标记的政策行可识别 ✓")
    t(bool(re.search(r"§4|待改点|#\d+", "⏳ 见 §4-#7")), "⏳ 带待改点引用 ✓")
    t(not re.search(r"§4|待改点|#\d+", "⏳ 还没落地"), "⏳ 无引用 → 可识别为孤立 ✗")
    # ⑦ status 的判定（纯逻辑 ✓）
    t(len([f for f in ["backend/app/x.py", "frontend/a.js"] if any(f.startswith(p) for p in DEFAULTS["code_paths"])]) == 2, "status: 识别代码文件 ✓")
    t(not any(".agents/notes/x.md".startswith(p) for p in DEFAULTS["code_paths"]), "status: 台账不算代码 ✓")
    # ⑧ 本机台账可读（装了 skill 的项目 ✓）
    rows = policy_rows(root, DEFAULTS)
    t(isinstance(rows, list), f"policy_rows 可运行（读到 {len(rows)} 行 ✓）")
    print(f"── 自测：{15 - fails}/15 通过")
    return 0 if fails == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="markdown-ledger-diagrams（Markdown 台账 + mermaid 图源）")
    sub = ap.add_subparsers(dest="cmd")
    def _add_cfg(p):                      # ✓ 让 `--config` 子命令前/后都能用 ✓（argparse 默认只认前 ✓）
        p.add_argument("--config", default=None)
    s = sub.add_parser("sync")
    _add_cfg(s)
    s.add_argument("msg_file", nargs="?", default=None)
    m = sub.add_parser("markers")
    _add_cfg(m)
    m.add_argument("--coverage", action="store_true")
    _add_cfg(sub.add_parser("diagrams"))
    i = sub.add_parser("init")
    _add_cfg(i)
    i.add_argument("--dry-run", action="store_true")
    _add_cfg(sub.add_parser("doctor"))
    st = sub.add_parser("status")
    _add_cfg(st)
    st.add_argument("--strict", action="store_true")
    sub.add_parser("uninstall")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--config", default=None)
    a = ap.parse_args()
    root = project_root()
    if a.selftest:
        return selftest(root)
    cfg = load_cfg(root, a.config)
    if a.cmd == "sync":
        return cmd_sync(root, cfg, a.msg_file)
    if a.cmd == "markers":
        return cmd_markers(root, cfg, a.coverage)
    if a.cmd == "diagrams":
        return cmd_diagrams(root, cfg)
    if a.cmd == "init":
        return cmd_init(root, cfg, a.dry_run)
    if a.cmd == "doctor":
        return cmd_doctor(root, cfg)
    if a.cmd == "status":
        return cmd_status(root, cfg, a.strict)
    if a.cmd == "uninstall":
        return cmd_uninstall(root)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
