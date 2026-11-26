"""守卫：skill scripts 里用到的模块必须都有 import（R-D-137 机器化）。

## 为什么（2026-11-26 一天内 3 次同型事故）

1. `vibe-enforcer.ts` 用 `os.homedir()` 没 import os → **全部门禁崩**
   （`vibe commit` 只报 `os is not defined`，看起来像 vibe 自己坏了）
2. `generate_review.py` 用 `re.split()` 没 import re → A2 修复当场崩
3. `record_evidence.py` 用 `sys.exit()` 没 import sys → A1 修复会崩

三次都是「新加函数用了未 import 的模块」。Python 与 TS 都是**运行时**才报
（`--experimental-strip-types` 只剥类型不检查），静态读代码看不出来。

## 判据（两次收紧才准）

初版用「裸 Name 作为 Load」→ 报 8 处假阳性：`warnings = create_retro...`、
`for copy, d in ...`、`for sub, d in io.items()` 全是**局部变量**。

收紧为：
- 只认 `mod.attr` 形式的 `Attribute.value`
- 且该名在文件里**没有**被赋值 / for 目标 / with as / 函数参数（= 不是局部变量）

收紧后 78 个脚本只报 1 处真问题（正是 `record_evidence` 的 sys）。

## 为什么这条测试有牙

删掉 `generate_review.py` 的 `import re` → 本测试必须红。
"""
import ast
import pathlib
import sys

import pytest

_HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS_DIR = _HERE.parent / "scripts"

# Python 内建（无需 import）
BUILTINS = set(dir(__builtins__)) | {
    "__file__", "__name__", "__doc__", "__builtins__", "__spec__", "__package__",
}

# 常见标准库模块名（只查这些，避免把变量名误当模块）
STDLIB = {
    "os", "sys", "re", "json", "time", "datetime", "pathlib", "subprocess",
    "shutil", "tempfile", "hashlib", "argparse", "textwrap", "collections",
    "itertools", "functools", "typing", "dataclasses", "enum", "math",
    "random", "string", "csv", "io", "glob", "traceback", "warnings",
    "unittest", "contextlib", "copy", "difflib", "ast", "logging",
    "urllib", "http", "socket", "threading", "multiprocessing", "platform",
    "getpass", "base64", "uuid", "stat", "signal", "errno", "codecs", "shlex",
}


def _imported_names(tree: ast.AST) -> set[str]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                out.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                out.add(a.asname or a.name)
    return out


def _shadowed_names(tree: ast.AST) -> set[str]:
    """被赋值 / for 目标 / 函数参数 / 推导式目标的名字 = 局部变量，不是模块。"""
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = n.args
            for arg in (a.args + a.kwonlyargs + getattr(a, "posonlyargs", [])):
                out.add(arg.arg)
            if a.vararg:
                out.add(a.vararg.arg)
            if a.kwarg:
                out.add(a.kwarg.arg)
        elif isinstance(n, ast.comprehension):
            if isinstance(n.target, ast.Name):
                out.add(n.target.id)
    return out


def _used_modules(tree: ast.AST) -> set[str]:
    """`mod.attr` 形式里 mod 的名字。"""
    return {
        n.value.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
    }


def _missing_imports(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    missing = (
        _used_modules(tree) - _imported_names(tree) - BUILTINS - _shadowed_names(tree)
    ) & STDLIB
    return sorted(missing)


def _all_scripts() -> list[pathlib.Path]:
    return [p for p in sorted(SCRIPTS_DIR.glob("*.py")) if ".bak" not in p.name]


def test_scripts_dir_exists():
    """脚手架自检（fail-closed）：目录不在就红，不许空跑变绿。"""
    assert SCRIPTS_DIR.is_dir(), f"scripts 目录不存在: {SCRIPTS_DIR}"
    assert len(_all_scripts()) >= 50, f"只找到 {len(_all_scripts())} 个脚本，异常"


def test_no_missing_stdlib_imports():
    """全部 skill 脚本：用了 mod.attr 就必须 import 该 mod。"""
    fails = []
    for p in _all_scripts():
        missing = _missing_imports(p)
        if missing:
            fails.append(f"{p.name}: 用了 {missing} 但没 import")
    assert not fails, "缺 import：\n  " + "\n  ".join(fails)


def test_guard_catches_real_bug(tmp_path):
    """有牙证明：造一个「用了 re 但没 import」的文件，判据必须报出来。

    R-D-89e 第 4 道门：断言目标真的跑了。
    """
    f = tmp_path / "broken.py"
    f.write_text("def f():\n    return re.split('x', 'a')\n", encoding="utf-8")
    assert _missing_imports(f) == ["re"]


def test_guard_ignores_local_variables(tmp_path):
    """不误报：局部变量名与模块同名时不算缺 import。"""
    f = tmp_path / "ok.py"
    f.write_text(
        "def f():\n"
        "    warnings = []\n"
        "    warnings.append('x')\n"
        "    for copy, d in {}.items():\n"
        "        pass\n"
        "    return warnings\n",
        encoding="utf-8",
    )
    assert _missing_imports(f) == []


def test_guard_catches_imported_but_shadowed(tmp_path):
    """边界：import 了但被局部赋值遮蔽 → 仍算有 import（不误报）。"""
    f = tmp_path / "ok2.py"
    f.write_text(
        "import re\n"
        "def f():\n"
        "    re = 1\n"
        "    return re\n",
        encoding="utf-8",
    )
    assert _missing_imports(f) == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
