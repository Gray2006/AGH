"""格式塔读法的小题库：材料 + 人工标注的关键项。

为什么用这种题，而不是继续找「模型会做错的 bug」：

上一轮 AGI 线卡在没有真模型会做错的题——`deepseek-v4.1-flash` 对 20 道题全对，
基线 9/10 也是上界。继续换更难的同型题只会重复同一个结论。

这里换的是**任务类型**：不问「这段代码哪里错了」，问「这段材料里，哪些项是图形，
哪些是背景，哪一块没闭合」。人一眼能看出来，但它不是检索——材料里所有词都在，
判断的是**关系形状**。这类题的错误模式是「抓住了显眼但次要的项」，
正好是格式塔视角该管的地方，也正好能用人工标注客观判分。

标注原则：key_items 只写「少了它整体就塌」的项，不写所有出现过的词；
open_gaps 写「材料明说要做、但没说怎么收尾」的地方。
"""

from __future__ import annotations

from .hive_experiment import HiveCase

CASES: tuple[HiveCase, ...] = (
    HiveCase(
        case_id="gc-01",
        material="\n".join(
            [
                "CLI 启动时调用 parse_args，parse_args 把 argv 交给 build_parser。",
                "build_parser 收集所有 Option 与 Argument，交给 Command.make_context。",
                "make_context 解析参数值，遇到缺参数走 UsageError 分支。",
                "UsageError 分支最后调用 echo 打印提示，然后 sys.exit(2)。",
                "Option 上有一个 envvar 字段，可以从环境变量取默认值。",
                "日志模块沿用了旧名字 _compat，全仓库只有两个地方 import 它。",
            ]
        ),
        key_items=("parse_args", "make_context", "UsageError", "echo"),
        open_gaps=("缺参数时提示文本由谁生成",),
        note="主干是 argv → parser → context → 错误出口；_compat 是显眼但次要的背景",
    ),
    HiveCase(
        case_id="gc-02",
        material="\n".join(
            [
                "调度器每 5 秒 tick 一次，tick 里先读 requests 目录。",
                "有请求就 spawn 一个子进程，子进程结束把结果写进 results 目录。",
                "写入 results 之后才把请求文件删掉。",
                "如果子进程超时，supervisor 直接 kill 掉它。",
                "被 kill 的子进程不会写 results，请求文件也不会被删。",
                "文档里提到 daemon 模式，但要下个版本才实现。",
            ]
        ),
        key_items=("tick", "spawn", "kill", "results"),
        open_gaps=("被 kill 之后请求文件由谁清理",),
        note="时序链：读请求 → spawn → 写结果 → 删请求；kill 分支把链截断在写结果之前",
    ),
    HiveCase(
        case_id="gc-03",
        material="\n".join(
            [
                "审计日志每条记录形如 {seq, ts, type, payload, prev_hash, hash}。",
                "hash 由前六项按固定字段序做 sha256 得到。",
                "追加新记录前先读最后一条的 hash，写进新记录的 prev_hash。",
                "verify 从 GENESIS 开始逐条重算，任一不符即报 LogTampered。",
                "导入旧日志时允许字段序不同，但重算哈希前会重新排序。",
                "anchoring 模块把链头写到外部文件，用来发现整链替换。",
            ]
        ),
        key_items=("prev_hash", "hash", "verify", "GENESIS"),
        open_gaps=("外部锚点被一起替换时靠什么发现",),
        note="图形是链的四个支点；anchoring 是背景，但它引出的那个缺口是真的",
    ),
    HiveCase(
        case_id="gc-04",
        material="\n".join(
            [
                "母体下发 Contract，里面有 Skeleton：节点、边、必需项、垂直移动。",
                "子级按骨架回传 GestaltReconstruction，带上自己的 parts 与签名。",
                "写入门先验签，再按风险打分，超过阈值的进隔离区。",
                "竞技场先过硬过滤，再算置信、结构距离、覆盖率。",
                "自报的 self_confidence 只作为校准矩阵的输入，不进总分。",
                "仲裁是纯函数，同输入同种子必然同结果。",
                "README 里有一张很长的架构图。",
            ]
        ),
        key_items=("Contract", "GestaltReconstruction", "硬过滤", "仲裁"),
        open_gaps=("子级自报的签名特征由谁核对",),
        note="四个环节的流水线；架构图与 README 是背景，看着重要但不参与判定",
    ),
    HiveCase(
        case_id="gc-05",
        material="\n".join(
            [
                "测试跑完后 collect 阶段把失败用例按 traceback 顶层帧分组。",
                "每组只保留最早出现的三条，其余折叠成计数。",
                "分组键是 文件:行号，不含异常类型。",
                "折叠后的报告里，同一行号下不同异常会被合并成一条。",
                "report.py 负责把分组结果渲染成文本。",
                "CI 里另有 coverage 门禁，与本流程无关。",
            ]
        ),
        key_items=("traceback", "分组键", "折叠", "report.py"),
        open_gaps=("同一行号下不同异常被合并，是否该拆开",),
        note="图形是「分组 → 折叠 → 渲染」三步；coverage 门禁是背景",
    ),
    HiveCase(
        case_id="gc-06",
        material="\n".join(
            [
                "网关把每次模型调用记成一条事件，字段含 model、prompt 哈希、tokens。",
                "store_payload=False 时只存哈希，不存原文。",
                "事后 replay 需要原文才能重放，只存哈希的记录会被跳过。",
                "audit export 支持 redact，把原文替换成哈希后外发。",
                "quickstart 用三条模拟调用演示整条链路。",
            ]
        ),
        key_items=("store_payload", "replay", "redact"),
        open_gaps=("只存哈希的记录在 replay 里被跳过，结论还算不算可复现",),
        note="图形是「存什么 ↔ 能重放什么」的取舍；quickstart 是背景",
    ),
    HiveCase(
        case_id="gc-07",
        material="\n".join(
            [
                "进化循环每代先变异参数，再用竞技场打分。",
                "打分需要一个验证器；没有验证器时垂直一致性直接记 0。",
                "档案保留所有变体，按分数加新颖度做锦标赛。",
                "接受新个体要求分数不倒退，然后过治理机。",
                "治理机在连续两轮下降时回滚到上一个版本。",
                "文档说搜索空间已经触顶，但没有给出上界。",
            ]
        ),
        key_items=("变异", "验证器", "锦标赛", "回滚"),
        open_gaps=("上界是多少、由谁给出",),
        note="闭环：变异 → 打分 → 选择 → 回滚；「上界」是个真空缺",
    ),
    HiveCase(
        case_id="gc-08",
        material="\n".join(
            [
                "子级输出先被 extract_json 抽出 JSON 对象。",
                "再用 reconstruction_schema 生成的 draft-07 schema 校验。",
                "校验失败抛 ChildOutputError，带上具体错误路径。",
                "调用方可以选择重试，但重试次数由调用方决定。",
                "契约里没有重试策略字段。",
                "LLM 子级与规则子级共用同一个 reconstruct 接口。",
            ]
        ),
        key_items=("extract_json", "reconstruction_schema", "ChildOutputError"),
        open_gaps=("重试策略没有契约字段，谁保证不无限重试",),
        note="图形是校验链的三个环节；重试策略的空位是缺口",
    ),
)


def by_id(case_id: str) -> HiveCase:
    for case in CASES:
        if case.case_id == case_id:
            return case
    raise KeyError(case_id)


def all_key_items() -> list[str]:
    seen: list[str] = []
    for case in CASES:
        for item in case.key_items:
            if item not in seen:
                seen.append(item)
    return seen


__all__ = ["CASES", "all_key_items", "by_id"]
