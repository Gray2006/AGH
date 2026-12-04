"""版本号一致性。

## 2026-12-03 起的规则

**只在有实质突破时升版本号。** 调参、补测试、改文档、修 CI 不动版本。

之前不是这样：十一天发了 159 个版本，大部分是「修一个断言」「同步一个数字」，
密度不像工程版本，像自动生成的。CHANGELOG 已从 159 条合并为 6 条阶段记录。

## 因此本测试的断言也变了

- `pyproject.toml` 与 `agh.__version__` 必须一致（不变）
- **CHANGELOG 按大阶段记录**，只要求当前大版本有对应章节，
  不再要求每个小版本都有条目
- README 的状态行必须出现当前版本号
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import agh

ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_version_matches_package() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == agh.__version__


def test_changelog_has_section_for_current_version() -> None:
    """CHANGELOG 里要有当前版本号的条目。

    当前阶段用小版本条目（`## [5.0.0]`），老阶段用大版本（`## [4]`），
    所以两种写法都接受。
    """
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    major = agh.__version__.split(".")[0]
    ok = (
        f"## [{agh.__version__}]" in text
        or f"### [{agh.__version__}]" in text
        or f"## [{major}]" in text
    )
    assert ok, f"CHANGELOG 缺少 v{agh.__version__} 的条目"


def test_changelog_is_concise() -> None:
    """CHANGELOG 不该回到几千行。

    合并前是 3664 行 / 159 条，全是提交日志的副本。
    现在保留 18 个小版本（5.x）+ 5 个阶段（0-4），约 500 行。

    **小版本要保留**：每个 5.x 都是一次独立的发现或推翻，
    压成一条会把「`短语` 规则是假的」「v8 无噪声」这些教训丢掉。

    阈值 800 行：够写清每次改动，但不该到 3664。
    """
    lines = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) < 800, f"CHANGELOG 有 {len(lines)} 行，又膨胀了"


def test_changelog_keeps_every_refuted_conclusion() -> None:
    """合并版本时，**被推翻的假结论一条都不许丢**。

    ## 这条测试换过一次判据

    原来叫 `test_changelog_records_each_minor_version`，判据是
    「5.x 至少 15 条小版本」，用来防止我把 5.0→5.17 压成一条时丢掉教训。

    但 2026-12-04 发现这个判据本身有问题：12-03 一天出了 15 个 minor，
    其中至少 6 个是「纠错」或「改 README」。`5.11 更正 5.10 的错`
    独立占一个版本号，那是把提交次数当版本号用。

    所以判据从「数条目」改成「查内容」：
    **版本可以合并，被推翻的结论不许丢。**

    理由：一个版本号丢了没关系，但「v5 题库退化时标准差 0.0000 是假的」
    这种教训一旦丢了，以后会有人重新把它当成稳健结果引用。
    """
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    # 五个必须留存的被推翻结论（含关键词即可，措辞可变）
    must_keep = {
        "v1 泄题": "v1 泄题",
        "v3 泄题": "v3 泄题",
        "v5 退化 + 0 方差不是稳健": "0 方差是退化",
        "短语规则假优势": "短语",
        "v8 初版无噪声": "v8 初版无噪声",
    }
    missing = [k for k, needle in must_keep.items() if needle not in text]
    assert not missing, f"合并时丢了这些被推翻的结论：{missing}"

    # 三类报警信号也要在
    for sig in ("方差为零", "结果太好", "样本太少"):
        assert sig in text, f"丢了报警信号「{sig}」"


def test_changelog_version_count_is_sane() -> None:
    """版本条目数要在合理区间。

    **下限放到 5**：允许合并，但至少要能把 5.x 讲清楚
    （多视角选择 / 题库三连 / 规则组合 / 并联 / 格式塔题库 / 名额会计）。
    **上限 12**：再多就不是「实质突破」而是「提交编号」了。
    """
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    minors = re.findall(r"^### \[5\.\d+\.\d+\]", text, re.MULTILINE)
    assert 5 <= len(minors) <= 12, (
        f"5.x 有 {len(minors)} 条。少于 5 说明讲不清楚，多于 12 说明又在给提交编号。"
    )


def test_readme_status_shows_current_version() -> None:
    for name in ("README.md", "README.en.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert f"v{agh.__version__}" in text, f"{name} 未更新版本号"
