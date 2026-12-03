"""代码规模与整洁度门槛。

## 为什么需要

项目长到 2.1 万行、85 个模块之后，没有任何机制阻止它继续变乱。
每次加功能都是「新开一个文件」，半年后没人说得清哪套题库能用、
哪个模块是死的。这组测试把「别再乱」变成可检查的规则。

**注意：这些是防止退化的下限，不是追求指标。**
超了先问「是不是该合并/该删」，而不是调高阈值。
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "agh"


def _modules() -> list[pathlib.Path]:
    return sorted(SRC.glob("*.py"))


def test_no_module_too_large() -> None:
    """单个模块不超过 1200 行。

    `hive_cases.py` 有 1010 行，其中 540 行是写死的数据——
    那是题库，不是逻辑，可以接受。
    超过 1200 行说明这个模块在做两件不相关的事。
    """
    big = []
    for p in _modules():
        n = len(p.read_text(encoding="utf-8").splitlines())
        if n > 1200:
            big.append((p.name, n))
    assert not big, f"模块过大，考虑拆分：{big}"


def test_no_dead_modules() -> None:
    """没有被任何地方 import 的模块应当删掉。

    历史上 `hive_credibility.py`（102 行）就是这样的死代码：
    docstring 自己写着「无标签时不能证明自己有效」，也没测试，一直留着。

    检测用 AST 找 import 语句，不用字符串匹配——
    字符串匹配会把文档里提到的模块名也算成引用，还会把
    「模块名和里面的类名相同」的情况漏掉。

    例外：`__init__` / `__main__` / `ui`（入口），以及明确留作负面证据的模块。
    """
    skip = {"__init__", "__main__", "cli", "ui"}
    # 这些模块在 README / docs 里被明确标记为「保留为负面证据」，不删
    negative_evidence = {"hive_layers", "hive_structure"}

    names = [p.stem for p in _modules() if p.stem not in skip and p.stem not in negative_evidence]

    used: set[str] = set()
    for p in list(_modules()) + list((ROOT / "tests").glob("*.py")):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module:
                    used.add(node.module.split(".")[-1])
                for a in node.names:
                    used.add(a.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    used.add(a.name.split(".")[-1])

    dead = [n for n in names if n not in used]
    assert not dead, f"疑似死模块（没有任何地方 import）：{dead}"


def test_negative_evidence_modules_are_documented() -> None:
    """留作负面证据的模块必须在 README 里说明，否则它们就是死代码。"""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in ("hive_layers", "hive_structure"):
        assert name in readme, f"{name} 保留为负面证据，但 README 里没提，等于死代码"


def test_no_bom_in_sources() -> None:
    """源文件不能带 BOM。

    BOM 会让 `ast.parse` 直接抛 SyntaxError，也会让 diff/grep 出现不可见差异。
    `hive_compose.py` 曾经带过，扫描工具一读就崩。
    """
    bad = []
    for p in _modules() + list((ROOT / "tests").glob("*.py")):
        if p.read_bytes().startswith(b"\xef\xbb\xbf"):
            bad.append(p.name)
    assert not bad, f"这些文件带 BOM：{bad}"


def test_all_modules_parse() -> None:
    """每个源文件都要能被 ast 解析（防止编码或语法问题悄悄混进来）。"""
    for p in _modules():
        try:
            ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError as e:
            raise AssertionError(f"{p.name} 无法解析：{e}") from e


def test_corpus_modules_are_consistent() -> None:
    """题库模块结构要一致：都有 build()、都暴露 CASES_Vx。

    以前不一致：v4/v5/v6 有 `__main__` 自检，v8 没有；
    v4 检查关键项个数，v5 不检查。同一件事四种做法。
    """
    for stem, var in (
        ("cases_v3", "CASES_V3"),
        ("cases_v4", "CASES_V4"),
        ("cases_v5", "CASES_V5"),
        ("cases_v6", "CASES_V6"),
        ("cases_v8", "CASES_V8"),
    ):
        src = (SRC / f"{stem}.py").read_text(encoding="utf-8")
        assert f"{var}" in src, f"{stem} 没有暴露 {var}"
        assert "def build" in src or "= build()" in src or "tuple[" in src, (
            f"{stem} 既没有 build() 也没有直接定义元组，结构不一致"
        )


def test_public_modules_have_docstrings() -> None:
    """模块要有 docstring 说明它干什么。空的等于三个月后没人知道。"""
    missing = []
    for p in _modules():
        if p.stem in ("__init__", "__main__"):
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        if not ast.get_docstring(tree):
            missing.append(p.name)
    assert not missing, f"这些模块没有 docstring：{missing}"
