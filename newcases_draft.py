"""新题库：主线由关系编码，不由重复次数编码。

每道题的结构固定为两段：
- **噪声段**：同一个背景词重复 4–5 次（配色、告警文案、历史注释这类），
  它天然占据频次榜首
- **链路段**：3–4 个关键项，**每个只出现 1 次**，靠关系词串起来

于是「按频次排」会把噪声排到前面，压过频次才有分。
"""

from __future__ import annotations

NEW_CASES = [
    {
        "case_id": "gv-01",
        "material": (
            "告警面板的配色这两年改过四轮，配色文档有三个版本互相打架，"
            "每次上线都在讨论配色，配色最后总是不了了之。"
            "真正生效的链路只有一条：采集器先把指标写进本地缓冲，"
            "缓冲由刷盘线程交给远端队列，远端队列再按分区号投递给消费端。"
        ),
        "key_items": ("采集器", "刷盘线程", "分区号", "消费端"),
        "open_gaps": ("配色文档哪一份算数一直没人定",),
    },
    {
        "case_id": "gv-02",
        "material": (
            "命名规范的事吵了半年，命名分歧、命名冲突、命名历史包袱，"
            "评审会上还在说命名，命名最终没定下来。"
            "而数据实际是从订单表出发，订单表写入一条 outbox 记录，"
            "中继进程扫到这条记录后推给下游，下游确认收到才把它标成已投递。"
        ),
        "key_items": ("订单表", "outbox", "中继进程", "下游"),
        "open_gaps": ("已投递之后要不要保留原记录没有结论",),
    },
    {
        "case_id": "gv-03",
        "material": (
            "文档站的字体换过三次，字体加载、字体回退、字体授权全踩过，"
            "到现在还在挑字体，字体方案又拖了一期。"
            "回归测试真正的顺序是：测试脚手架先拉起临时目录，"
            "临时目录挂到沙箱上，沙箱再按清单灌入夹具，最后才跑断言。"
        ),
        "key_items": ("测试脚手架", "临时目录", "沙箱", "夹具"),
        "open_gaps": ("沙箱权限和线上差多少没量化过",),
    },
    {
        "case_id": "gv-04",
        "material": (
            "监控大盘的刷新率改过很多次，刷新率一会快一会慢，"
            "谁都觉得刷新率不对，刷新率的事就这样挂着。"
            "请求实际走的是：网关先做令牌校验，令牌校验通过后转发到业务网关，"
            "业务网关按租户维度选后端，选中的后端再查连接池。"
        ),
        "key_items": ("网关", "令牌校验", "业务网关", "连接池"),
        "open_gaps": ("租户维度选后端的权重谁在维护没人说清",),
    },
    {
        "case_id": "gv-05",
        "material": (
            "日志格式的规范反复推翻，格式模板、格式解析、格式迁移，"
            "格式的事开了四次会，格式标准还是草稿。"
            "构建实际是这么走的：依赖解析先算出一张版本图，"
            "版本图交给约束求解器挑出唯一解，唯一解再落到锁文件，锁文件驱动下载。"
        ),
        "key_items": ("依赖解析", "版本图", "约束求解器", "锁文件"),
        "open_gaps": ("锁文件和团队共享副本的同步策略没定",),
    },
]


def _backgrounds(material: str, keys: tuple[str, ...]) -> list[tuple[str, int]]:
    """粗粒度找背景候选：重复出现的非关键片段。"""
    from agh.hive_rule import _item_sentences

    _, items = _item_sentences(material)
    out = []
    for it in items:
        if it in keys:
            continue
        n = material.count(it)
        if n >= 2:
            out.append((it, n))
    return sorted(out, key=lambda x: -x[1])


def validate(cases) -> None:
    from agh.hive_rule import _item_sentences

    for c in cases:
        mat = c["material"]
        keys = tuple(c["key_items"])
        kc = [mat.count(k) for k in keys]
        missing = [k for k in keys if mat.count(k) == 0]
        _, items = _item_sentences(mat)
        not_in_pool = [k for k in keys if k not in items]
        bg = _backgrounds(mat, keys)
        max_key = max(kc)
        best_bg = bg[0][1] if bg else 0
        flag = "OK " if (not missing and not not_in_pool and best_bg > max_key) else "BAD"
        print(f"{flag} {c['case_id']} key={kc} best_bg={best_bg} miss={missing} pool缺={not_in_pool}")


if __name__ == "__main__":
    validate(NEW_CASES)
