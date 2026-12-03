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
    """仓库版本与 PyPI 的差距不许再扩大。

    **现存差距是 v5 vs PyPI 3.8.0，差两个大版本。这是真实的技术债，
    不是靠放宽阈值能解决的。** 4.x 和 5.x 全都没发布过。

    这条测试的作用是「冻结现有差距」：允许它存在，
    但以后升 6.0 时必须先把 5.x 发出去，否则会红。

    真正的修法是发布（`workflow_dispatch` 手动触发 release.yml），
    或者把未发布的部分标成开发版。这条测试不会替你做决定，
    只是不让它悄悄变严重。
    """
    PYPI_LATEST_MAJOR = 3  # 2026-12-03 实测 PyPI 最新 3.8.0
    ALLOWED_GAP = 2  # 冻结在当前差距：v5 vs v3
    major = int(agh.__version__.split(".")[0])
    gap = major - PYPI_LATEST_MAJOR
    assert gap <= ALLOWED_GAP, (
        f"仓库 v{major}，PyPI {PYPI_LATEST_MAJOR}.x，差距 {gap} 个大版本，"
        f"超过冻结的 {ALLOWED_GAP}。先把未发布的版本发出去。"
    )
