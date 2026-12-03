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


def test_changelog_records_each_minor_version() -> None:
    """5.x 的每个小版本都要有独立条目。

    **小版本是实质性突破的载体。** 之前我把 5.0→5.17 压成一条，
    结果「`短语` 规则是假的」「v8 初版无噪声」这些教训全丢了——
    那些不是调参，是结论被推翻。

    这条只检查 5.x 的条目数，不检查其他阶段（0-4 按大阶段记）。
    """
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    minors = re.findall(r"^### \[5\.\d+\.\d+\]", text, re.MULTILINE)
    assert len(minors) >= 15, f"5.x 只剩 {len(minors)} 条小版本，被压平了"


def test_readme_status_shows_current_version() -> None:
    for name in ("README.md", "README.en.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert f"v{agh.__version__}" in text, f"{name} 未更新版本号"
