#!/usr/bin/env python3
from __future__ import annotations
"""G-14：`$var` 紧跟非 ASCII 字符会吃掉多字节首字节。

2026-12-04 实测（bash 3.2.57，macOS 自带）：

    x=OK; printf '%s\n' "$x（说明）"
    → 变量名被解析成 `x\\xEF`（全角括号 U+FF08 的首字节），
      无 set -u 时输出非法 UTF-8（`274 210 说`），有 set -u 时报
      `bash: x?: unbound variable`。

    x=OK; printf '%s\n' "${x}（说明）"      ← 正确

真实代价（第 4 组复盘）：脚本 echo 写成 `$var（…）` 产生非法 UTF-8 →
`vibe evidence` 解码抛 UnicodeDecodeError → verify 被录成 failed →
评审 r2 判证据假绿 → 多花一轮。

判据：`$<name>` 后紧跟一个非 ASCII 字符。
安全形态（不报）：
  · 位置参数/特殊变量 `$1` `$?` `$$` `$@` —— 单字符即结束，不会吃掉
  · 单引号串内（不展开）
  · `\\$x`（转义）
  · 整行注释
"""

import re
import sys
from pathlib import Path

_NAME_THEN_NON_ASCII = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)([^\x00-\x7f])")

# 只看 shell 脚本；.py 里的同形串是别的语言语义
_SHELL_SUFFIXES = {".sh", ".bash", ".zsh", ".ksh"}


def _mask_single_quoted(line: str) -> str:
    """把单引号串替换成等长空白，保持列号不变以便报行内位置。"""
    out: list[str] = []
    in_single = False
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and not in_single and i + 1 < len(line):
            # 转义的 `\$` 是字面美元符，不展开 —— 把两字符一起抹成空白，
            # 保持列号不变，同时让正则看不到那个 `$`。
            if line[i + 1] == "$":
                out.append("  ")
            else:
                out.append(line[i : i + 2])
            i += 2
            continue
        if ch == "'":
            in_single = not in_single
            out.append(" ")
            i += 1
            continue
        out.append(" " if in_single else ch)
        i += 1
    return "".join(out)


def scan_text(text: str) -> list[tuple[int, str, str]]:
    """返回 [(行号, 变量名, 原文行)]。"""
    findings: list[tuple[int, str, str]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        if raw.lstrip().startswith("#"):
            continue
        masked = _mask_single_quoted(raw)
        for match in _NAME_THEN_NON_ASCII.finditer(masked):
            findings.append((lineno, match.group(1), raw))
    return findings


def scan_files(
    paths: list[str], only_lines: dict[str, set[int]] | None = None
) -> list[tuple[str, int, str, str]]:
    """扫描给定脚本；给了 `only_lines` 就只看这些行（棘轮模式）。

    棘轮的必要性：实测一个真实项目（gate-kit，138 个 .sh）已有 **72 处**
    这种写法、散在 32 个文件里。全量阻塞会让「顺手改一行注释」也被迫先重写
    一整个文件的历史写法 —— 那正是这套流程要避免的大规模返工。
    只拦本次新增/修改的行，就既不放过新引入的 bug，也不逼人清旧账。
    """
    findings: list[tuple[str, int, str, str]] = []
    for path in paths:
        if Path(path).suffix.lower() not in _SHELL_SUFFIXES:
            continue
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        allowed = None if only_lines is None else only_lines.get(path)
        if only_lines is not None and not allowed:
            continue
        for lineno, name, line in scan_text(text):
            if allowed is not None and lineno not in allowed:
                continue
            findings.append((path, lineno, name, line))
    return findings


def added_lines_in_diff(root: str) -> dict[str, set[int]]:
    """本次改动里**新增/修改**的行号（按文件）。

    逐个 hunk 取 `+c,d`：d 是新增行数，c..c+d-1 就是新行。
    纯删除的 hunk（d=0）不产生新行，跳过。
    """
    import subprocess

    added: dict[str, set[int]] = {}
    for args in (["diff", "-U0", "--cached"], ["diff", "-U0", "HEAD"]):
        proc = subprocess.run(
            ["git", "-C", root, *args], capture_output=True, text=True, timeout=20
        )
        if proc.returncode != 0 or not proc.stdout:
            continue
        current = ""
        for line in proc.stdout.splitlines():
            if line.startswith("+++ b/"):
                current = line[6:].strip()
                if current == "/dev/null":
                    current = ""
                continue
            match = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
            if match and current:
                start = int(match.group(1))
                count = int(match.group(2)) if match.group(2) is not None else 1
                if count:
                    added.setdefault(current, set()).update(
                        range(start, start + count)
                    )
    return added


def format_findings(findings: list[tuple[str, int, str, str]]) -> str:
    lines = [
        "🔒 G-14：`$var` 紧跟非 ASCII 字符会吃掉多字节首字节，输出非法 UTF-8",
        "   （bash 3.2 实测：`$x（` 把变量名解析成 `x\\xEF`；`${x}（` 才对）",
    ]
    for path, lineno, name, line in findings:
        lines.append(f"   · {path}:{lineno}  `${name}` → 改成 `${{{name}}}`")
        lines.append(f"       {line.strip()[:100]}")
    lines.append("   为什么必须修：非法 UTF-8 会让下游解码抛异常（例如 evidence 录制")
    lines.append("   失败被记成 failed，进而被判证据假绿）——错误信息离现场很远。")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: check_shell_var_brace.py <file.sh> [...]", file=sys.stderr)
        return 2
    findings = scan_files(argv)
    if not findings:
        return 0
    print(format_findings(findings))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
