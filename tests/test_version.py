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

import tomllib
from pathlib import Path

import agh

ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_version_matches_package() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == agh.__version__


def test_changelog_has_section_for_major_version() -> None:
    """CHANGELOG 按大阶段记录，只要求当前 major 有章节。"""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    major = agh.__version__.split(".")[0]
    assert f"## [{major}]" in text, f"CHANGELOG 缺少 v{major} 阶段章节"


def test_changelog_is_concise() -> None:
    """合并后 CHANGELOG 不该再回到几千行。

    阈值定在 400 行：足够写清每个阶段的转折点和数字，但不该是提交日志的副本。
    如果这条红了，先问「这些细节是不是该留在 git log 里」。
    """
    lines = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) < 400, f"CHANGELOG 有 {len(lines)} 行，又膨胀了"


def test_readme_status_shows_current_version() -> None:
    for name in ("README.md", "README.en.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert f"v{agh.__version__}" in text, f"{name} 未更新版本号"
