#!/usr/bin/env python3
"""AGENTS.md 瘦身：把模板原文搬出去，把项目改过的内容留在原处。

## 为什么需要它

2026-12-03 实测：某项目 AGENTS.md 3,105 行 / 175,558 字符，`.agents/rules/` 又 467,747 字符。
模板第 3 行写着「每轮对话开始前必须重读本文件」，于是每次动手前的固定成本 ≈ 40 万 token，
而其中绝大部分是**每个项目都一样的治理样板**——同一批规则在 `SKILL.md` 和门禁里已各有一份。

模板已改成「入口 + 索引」（见 `templates/agents-phase-gates.md`），但**已存在的项目不会自动变**：
`vibe upgrade-agents` 只补缺失章节，从不删除。这个脚本负责存量迁移。

## 判定规则（唯一一条）

章节标题属于「曾经内联的治理章节」**且**它每一行都能在
`references/agents-governance.md` 里找到 → 判定为模板原文，可删。
任何一行找不到 → 判定为你改过 → **保留**，只在报告里列出，不自动处理。

这条规则的作用是让「删除」只发生在确定无信息损失的地方：模板原文已经在
`vibe governance` 里，删掉不损失任何内容；项目自己的补充一个字都不动。

## 用法

    vibe agents-diet <project_root>            # 只报告（默认）
    vibe agents-diet <project_root> --apply    # 备份后删除「可删」章节
    vibe governance                            # 打印治理正文全文
    vibe governance 测试有效性                  # 只打印匹配章节
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
GOVERNANCE_PATH = os.path.join(SKILL_DIR, "references", "agents-governance.md")

# 曾经内联进 AGENTS.md、2026-12-03 搬到 references/agents-governance.md 的章节。
# 只用于「能否安全删除」的判定，不是白名单意义上的许可——见判定规则。
MOVED_HEADINGS = {
    "Review 必须独立",
    "🔴🔴🔴 Review 必须独立",
    "不可跳过的环节（全部，无一例外）",
    "不可使用的逃逸路径",
    "三道防线",
    "事前 spec vs 事后 spec 判断标准",
    "流程顺序（不可逆，不可跳过）",
    "阶段级约束",
    "全局约束",
    "测试有效性（写测试 / 写探针前必读）",
    "项目级治理建议（参考 — 不强制，按需采纳）",
    "候选提案规范",
    "Bug 治理",
    "代码质量",
    "Retro 质量",
    "流程纪律",
    "Session 启动 SOP",
    "`--quick` 使用边界",
    "批量 Commit 边界",
    "Override Approver 身份（单 Actor 项目参考）",
    "Session 恢复与断点续传",
}

_HEADING_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$")


def governance_text() -> str:
    with open(GOVERNANCE_PATH, encoding="utf-8") as handle:
        return handle.read()


def _norm(line: str) -> str:
    return re.sub(r"\s+", " ", line.strip())


def _governance_lines() -> set[str]:
    """治理正文里出现过的所有非空行（规范化后）。"""
    return {
        _norm(line)
        for line in governance_text().splitlines()
        if _norm(line)
    }


def _section_spans(text: str) -> tuple[list[str], list[tuple[str, int, int]]]:
    """返回 (lines, [(heading, start_idx, end_idx_exclusive)])，仅 H2/H3。"""
    lines = text.splitlines(keepends=True)
    heads: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        match = _HEADING_RE.match(line.rstrip("\n"))
        if match:
            heads.append((index, match.group(2)))
    spans: list[tuple[str, int, int]] = []
    for position, (index, heading) in enumerate(heads):
        end = heads[position + 1][0] if position + 1 < len(heads) else len(lines)
        spans.append((heading, index, end))
    return lines, spans


def scan(project_root: str) -> dict:
    """把 AGENTS.md 的每个章节分成 removable / customized / keep。"""
    agents_path = os.path.join(project_root, "AGENTS.md")
    if not os.path.isfile(agents_path):
        raise FileNotFoundError(f"未找到 {agents_path}")
    text = open(agents_path, encoding="utf-8").read()
    known = _governance_lines()
    lines, spans = _section_spans(text)

    removable: list[dict] = []
    customized: list[dict] = []
    kept: list[str] = []

    # 2026-12-03: never diet a skill-managed section. Today the iron-law block is
    # safe only because its heading happens to be absent from MOVED_HEADINGS —
    # accidental, not designed. If it were added there (or its prose copied into
    # the governance reference), diet would delete it, `doctor` would report the
    # block missing, and `upgrade-agents` would put it back: a churn loop with no
    # owner. The marker is the contract; check it, don't infer it from headings.
    managed_idx = {i for i, line in enumerate(lines) if "vibe:managed:" in line}

    for heading, start, end in spans:
        body = [line for line in lines[start + 1 : end]]
        size = sum(len(line) for line in body)
        # range start-1: the start marker sits on the line before the heading.
        if any(i in managed_idx for i in range(max(start - 1, 0), end)):
            kept.append(heading)
            continue
        if heading not in MOVED_HEADINGS:
            kept.append(heading)
            continue
        unmatched = [
            _norm(line) for line in body
            if _norm(line) and _norm(line) not in known
        ]
        entry = {
            "heading": heading,
            "line": start + 1,
            "chars": size,
            "unmatched": unmatched,
        }
        if unmatched:
            customized.append(entry)
        else:
            removable.append(entry)

    return {
        "path": agents_path,
        "total_chars": len(text),
        "total_lines": text.count("\n") + 1,
        "removable": removable,
        "customized": customized,
        "kept": kept,
    }


def apply(project_root: str, result: dict) -> dict:
    """删除 removable 章节；先备份，保留其余内容。"""
    agents_path = result["path"]
    text = open(agents_path, encoding="utf-8").read()
    lines, spans = _section_spans(text)
    drop: set[int] = set()
    targets = {entry["heading"] for entry in result["removable"]}
    for heading, start, end in spans:
        if heading in targets:
            drop.update(range(start, end))

    kept_lines = [line for index, line in enumerate(lines) if index not in drop]
    new_text = "".join(kept_lines)
    # 删段之后可能出现连续空行；只做空白归一，不动任何正文。
    new_text = re.sub(r"\n{3,}", "\n\n", new_text)

    backup_dir = os.path.join(project_root, ".agents", "backups")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = os.path.join(backup_dir, f"agents-diet-{stamp}.md")
    with open(backup_path, "w", encoding="utf-8") as handle:
        handle.write(text)

    with open(agents_path, "w", encoding="utf-8") as handle:
        handle.write(new_text)

    return {
        "backup": backup_path,
        "before_chars": len(text),
        "after_chars": len(new_text),
        "before_lines": text.count("\n") + 1,
        "after_lines": new_text.count("\n") + 1,
    }


def _print_report(result: dict) -> None:
    print(f"AGENTS.md: {result['path']}")
    print(
        f"  当前 {result['total_lines']} 行 / {result['total_chars']:,} 字符"
    )
    saved = sum(entry["chars"] for entry in result["removable"])
    pct = (100.0 * saved / result["total_chars"]) if result["total_chars"] else 0.0
    print(
        f"  可删 {len(result['removable'])} 节 / {saved:,} 字符（{pct:.1f}%）"
        f" —— 这些是模板原文，删掉不损失内容，全文在 `vibe governance`"
    )
    for entry in result["removable"]:
        print(f"    - L{entry['line']:<5} {entry['heading']}（{entry['chars']:,} 字符）")

    if result["customized"]:
        print(
            f"  保留 {len(result['customized'])} 节 —— 你改过，含 {len(result['customized'])} 处不在模板里的行："
        )
        for entry in result["customized"]:
            extra = entry["unmatched"][0][:60]
            print(f"    - L{entry['line']:<5} {entry['heading']}（{len(entry['unmatched'])} 行自定义）例: {extra}")

    print(f"  不动 {len(result['kept'])} 节（项目自己的内容）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vibe agents-diet",
        description="把 AGENTS.md 里可安全删除的模板原文找出来（默认只报告）",
    )
    parser.add_argument("project_root", nargs="?", default=os.getcwd())
    parser.add_argument("--apply", action="store_true", help="备份后删除可删章节")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    args = parser.parse_args(argv)

    try:
        result = scan(os.path.abspath(args.project_root))
    except FileNotFoundError as exc:
        print(f"❌ {exc}")
        return 2

    if args.json:
        import json

        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_report(result)

    if not args.apply:
        if result["removable"]:
            print("\nℹ️  这是 dry-run。确认后运行: vibe agents-diet <root> --apply")
        return 0

    if not result["removable"]:
        print("\n无需改动。")
        return 0

    outcome = apply(os.path.abspath(args.project_root), result)
    print(
        f"\n✅ 已删除 {len(result['removable'])} 节："
        f"{outcome['before_lines']} 行 → {outcome['after_lines']} 行，"
        f"{outcome['before_chars']:,} → {outcome['after_chars']:,} 字符"
    )
    print(f"   备份: {outcome['backup']}")
    print("   提醒: 跑一次 `vibe doctor`，确认没有硬门禁依赖被删章节的标题")
    return 0


def print_governance(argv: list[str] | None = None) -> int:
    """`vibe governance [keyword]`：按需打印治理正文。"""
    parser = argparse.ArgumentParser(
        prog="vibe governance",
        description="打印 Skill 自带的治理正文（AGENTS.md 里只留索引）",
    )
    parser.add_argument("keyword", nargs="?", default="")
    args = parser.parse_args(argv)

    text = governance_text()
    if not args.keyword:
        print(text, end="" if text.endswith("\n") else "\n")
        return 0

    lines, spans = _section_spans(text)
    needle = args.keyword.lower()
    hits = [span for span in spans if needle in span[0].lower()]
    if not hits:
        print(f"未找到匹配 `{args.keyword}` 的章节。全部章节：")
        for heading, _, _ in spans:
            print(f"  - {heading}")
        return 1

    for heading, start, end in hits:
        print("".join(lines[start:end]).rstrip())
        print()
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "__governance__":
        raise SystemExit(print_governance(sys.argv[2:]))
    raise SystemExit(main())
