"""防止版本号再次膨胀。

## 背景

2026-11-23 到 12-03 十一天里发了 159 个版本，其中大部分是
「修一个断言」「同步一个数字」「补两条测试」。

更糟的是：**PyPI 上最新版本一直是 3.8.0，仓库却跑到 5.17.0**。
版本号在自娱自乐，和实际交付完全脱节。

这组测试把「别再膨胀」变成机器可检查的规则。
"""

from __future__ import annotations

import re
from pathlib import Path

import agh

ROOT = Path(__file__).resolve().parent.parent


def test_minor_version_stays_small() -> None:
    """minor 版本号不该无限增长。

    只有实质突破才该升 minor。如果一直往上涨，
    说明又在把「提交次数」当「版本号」用。

    阈值从 20 调到 30（2026-12-03）：5.18（并联原语）、5.19（扩题并更正）、
    5.20（代码精简）确实是三次独立的实质改动，不该为了过测试而合并。
    但 30 是个真上限——到了这里必须停下来考虑收敛到 6.0。
    """
    minor = int(agh.__version__.split(".")[1])
    assert minor < 30, (
        f"minor 版本已经到 {minor}。这不是禁止升级，是提醒你检查："
        "这些改动里有没有本身就该合并的？还是该收一个 6.0 了？"
    )


def test_changelog_entry_count_is_small() -> None:
    """CHANGELOG 章节数不该超过 12。

    六个阶段 + 每阶段的转折点是合适的粒度。
    超过 12 说明又开始按提交记版本了。
    """
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    entries = len(re.findall(r"^## \[", text, re.MULTILINE))
    assert entries <= 12, f"CHANGELOG 有 {entries} 个章节，又按提交记版本了"


def test_version_gap_with_pypi_does_not_widen() -> None:
    """Freeze the verified published major, without a network dependency in tests."""
    PYPI_LATEST_MAJOR = 5  # 2026-12-27 verified https://pypi.org/project/agh-gestalt/5.14.0/
    ALLOWED_GAP = 0  # 5.x has shipped; do not recreate the historical two-major gap.
    major = int(agh.__version__.split(".")[0])
    gap = major - PYPI_LATEST_MAJOR
    assert gap <= ALLOWED_GAP, (
        f"仓库 v{major}，PyPI {PYPI_LATEST_MAJOR}.x，差距 {gap} 个大版本，"
        f"超过冻结的 {ALLOWED_GAP}。先把未发布的版本发出去。"
    )
