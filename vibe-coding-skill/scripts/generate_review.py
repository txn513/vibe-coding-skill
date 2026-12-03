#!/usr/bin/env python3
from __future__ import annotations
"""Generate an independent code review context file."""

import argparse
import os
import re
import subprocess
from datetime import datetime, timezone

from common import (
    atomic_write,
    git_snapshot,
    inline_or_index,
    project_context_digest,
    spec_digest,
    validate_artifact_name,
)


def generate_review(
    project_root: str,
    spec_name: str | None = None,
    reviewer: str = "",
    session_file: str = "",
    token_summary: str = "",
) -> str | None:
    if spec_name:
        spec_name = validate_artifact_name(spec_name, "规格名称")
    reviews_dir = os.path.join(project_root, ".agents", "reviews")
    os.makedirs(reviews_dir, exist_ok=True)

    now = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    review_file = os.path.join(reviews_dir, f"review-{now}.md")

    # B4 provenance (audit G1-3): machine facts about the generation
    # process, stamped into the context file header. session/token come
    # from args or the host environment; anything not provided is
    # recorded as "none" — never fabricated.
    session_file = session_file or os.environ.get("VIBE_REVIEW_SESSION_FILE", "")
    token_summary = token_summary or os.environ.get("VIBE_REVIEW_TOKEN_SUMMARY", "")

    diff = _git_diff(project_root)
    branch = _git_branch(project_root)
    agents_md = _read(os.path.join(project_root, "AGENTS.md"))
    # 2026-12-03: AGENTS.md used to be embedded verbatim here. Measured on a
    # real project: 175,558 chars — 90% of it unrelated to the current diff,
    # re-charged on every review round. Long files now render as a line-numbered
    # index + review-relevant excerpts + an explicit "not inlined" list, so the
    # material never silently omits a section the reviewer needed.
    agents_block = (
        inline_or_index(agents_md, path="AGENTS.md")
        if agents_md
        else "(AGENTS.md 未找到 — 请先运行 init_project.py)"
    )
    spec_content = ""
    if spec_name:
        spec_file = os.path.join(project_root, ".agents", "specs", f"{spec_name}.md")
        spec_content = _read(spec_file) or ""
        if not spec_content:
            print(f"❌ 规格不存在: {spec_name}")
            return None
    spec_version = spec_digest(spec_content) if spec_content else "N/A"
    context_digest = project_context_digest(project_root)
    git = git_snapshot(project_root)

    gen_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    content = f"""# Code Review — {now}

> 规格: {spec_name or 'N/A'} | 规格摘要: {spec_version} | 上下文摘要: {context_digest} | 结论: pending | 分支: {branch}
> Commit: {git['commit']} | Snapshot: {git.get('snapshot', 'N/A')} | Created-At: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} | 工作区: {git['worktree']} | Reviewer: {reviewer or '未记录'} | Role: reviewer
> Decision-Record: pending
> Gen-Provenance: pid={os.getpid()} utc={gen_utc} session={session_file or 'none'} tokens={token_summary or 'none'}

将 `pending` 改为 `approved` 或 `changes-requested`，并在下方记录依据。

## 项目上下文

{agents_block}

## 功能规格

{spec_content if spec_content else '(未指定规格文件)'}

## 变更内容 (git diff)

```diff
{diff if diff else '(无变更)'}
```

## 审查要点

请独立审查以下方面（不要受实现 Agent 的上下文影响）:

### 安全
- 是否符合项目定义的安全规则与风险边界？
- 输入、权限、数据与依赖边界是否经过验证？
- 是否引入项目未接受的安全风险？

### 逻辑
- 边界情况是否处理？
- 并发场景是否安全？
- 错误处理是否完整？

### 质量
- 命名是否清晰、符合项目规范？
- 是否有不必要的复杂度？
- 是否有遗漏的测试覆盖？

### 影响
- 对现有功能是否有破坏性变更？
- 性能是否有明显退化？
- 依赖是否合理？

## 审查结论与依据

> Rule 55: 审查必须检查内容，不能只确认存在。"看起来没问题"不是有效审查。
> 结论依据必须引用至少一个具体的 diff 观察、spec 条款或验收标准。

- 结论依据 (必须引用具体 diff hunk / spec 条款 / AC 编号):
- 必须修复的问题 (引用具体文件和行号):
- 已核对的验证证据 (引用 AC 编号和对应的测试/截图/交互记录):
"""
    atomic_write(review_file, content)

    print(f"✅ 审查上下文已生成: {review_file}")
    print(f"📤 将该文件路径粘贴到一个新的 Codex 会话中。")
    print(f"   新的会话会加载 \"Vibe Coding Reviewer\" Skill（与本核心 Skill 同一套件），")
    print(f"   独立审查本工作并通过 scripts/review_decision.py 记录结论。")
    print(f"   如尚未安装该辅助 Skill，请运行：")
    print(f"     python3 <vibe-coding-skill>/scripts/vibe.py install-auxiliary --all")
    return review_file


_PER_FILE_LIMIT = 4000
_TOTAL_LIMIT = 60000


def _truncate_diff_by_file(out: str) -> str:
    """按文件分块截断 diff，保留每块的轮廓而不是砍掉整个尾部。

    2026-11-26: 旧实现是 `out[:15000] + "(truncated)"`，实测 56000 字符的
    diff 只留 15016 —— reviewer 看不到后面 73% 的变更，而材料包头部的
    Snapshot 仍是完整的，看起来"材料齐全"。漏审由此发生且无任何信号。

    现在：
      - 每块（一个文件）超过 _PER_FILE_LIMIT 时保留头 60% + 尾 40%，
        中间插一行说明省略了多少字符；
      - 总量超过 _TOTAL_LIMIT 时才裁掉**后面整个文件**，并显式列出
        被裁掉的文件名（reviewer 知道还要去看哪些文件）；
      - 末尾永远附一份「文件清单 + 是否被裁剪」的索引。
    """
    if len(out) <= _PER_FILE_LIMIT:
        return out

    # 按 `diff --git` 切块；没有 diff 头（如未跟踪文件清单）就整体算一块
    chunks = re.split(r"(?m)^(?=diff --git )", out)
    chunks = [c for c in chunks if c.strip()]

    rendered: list[str] = []
    cut_files: list[str] = []
    total = 0

    for chunk in chunks:
        m = re.search(r"(?m)^diff --git a/(\S+) b/(\S+)", chunk)
        name = m.group(2) if m else "(非 diff 段)"

        if len(chunk) > _PER_FILE_LIMIT:
            head_len = int(_PER_FILE_LIMIT * 0.6)
            tail_len = _PER_FILE_LIMIT - head_len
            omitted = len(chunk) - head_len - tail_len
            chunk = (
                chunk[:head_len]
                + f"\n... (本文件省略 {omitted} 字符，共 {len(chunk)}；"
                  f"看全文: git diff HEAD -- {name}) ...\n"
                + chunk[-tail_len:]
            )

        if total + len(chunk) > _TOTAL_LIMIT:
            cut_files.append(name)
            continue

        rendered.append(chunk)
        total += len(chunk)

    index = ["", "---", "## diff 索引（本材料包覆盖范围）", ""]
    index.append(f"共 {len(chunks)} 个文件块；完整渲染 {len(rendered)} 个"
                 f"{f'，**裁剪 {len(cut_files)} 个**' if cut_files else ''}。")
    if cut_files:
        index.append("")
        index.append("🔴 以下文件**未包含**在本材料包里（reviewer 必须单独看）：")
        for n in cut_files:
            index.append(f"  - {n}  （`git diff HEAD -- {n}`）")
    index.append("")
    index.append("（单块超过 4000 字符的文件会保留头尾、省略中间，已标注省略字符数。）")

    return "\n\n".join(rendered) + "\n".join(index)


def _git_diff(root: str) -> str:
    try:
        inside = subprocess.run(
            ["git", "-C", root, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if inside.returncode != 0:
            return "(当前目录不是 Git 工作区)"

        has_head = subprocess.run(
            ["git", "-C", root, "rev-parse", "--verify", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        ).returncode == 0
        if has_head:
            tracked = subprocess.run(
                ["git", "-C", root, "diff", "--binary", "HEAD", "--"],
                capture_output=True,
                text=True,
                timeout=15,
            ).stdout.strip()
        else:
            staged = subprocess.run(
                ["git", "-C", root, "diff", "--binary", "--cached", "--"],
                capture_output=True,
                text=True,
                timeout=15,
            ).stdout.strip()
            unstaged = subprocess.run(
                ["git", "-C", root, "diff", "--binary", "--"],
                capture_output=True,
                text=True,
                timeout=15,
            ).stdout.strip()
            tracked = "\n\n".join(part for part in (staged, unstaged) if part)

        untracked_result = subprocess.run(
            ["git", "-C", root, "ls-files", "--others", "--exclude-standard"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        untracked = [line for line in untracked_result.stdout.splitlines() if line]

        parts = []
        if tracked:
            parts.append(tracked)
        if untracked:
            parts.append(
                "未跟踪文件（内容未自动嵌入，请在审查时逐一检查）:\n"
                + "\n".join(f"- {name}" for name in untracked)
            )
        out = "\n\n".join(parts) or "(无未提交的变更)"
        return _truncate_diff_by_file(out)
    except Exception as e:
        return f"(git diff 失败: {e})"


def _git_branch(root: str) -> str:
    try:
        r = subprocess.run(["git", "-C", root, "branch", "--show-current"],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _read(path: str) -> str | None:
    if os.path.exists(path):
        with open(path) as f:
            return f.read()
    return None


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Generate review context")
    p.add_argument("project_root", help="Project root directory")
    p.add_argument("spec_name", nargs="?", default=None, help="Associated spec name")
    p.add_argument("--reviewer", default="", help="Reviewer identity")
    p.add_argument("--session-file", default="",
                   help="Reviewer session transcript path (B4 provenance; "
                        "fallback env VIBE_REVIEW_SESSION_FILE)")
    p.add_argument("--token-summary", default="",
                   help="Token usage summary string (B4 provenance; "
                        "fallback env VIBE_REVIEW_TOKEN_SUMMARY)")
    args = p.parse_args()
    generate_review(
        os.path.abspath(args.project_root), args.spec_name, args.reviewer,
        session_file=args.session_file, token_summary=args.token_summary,
    )
