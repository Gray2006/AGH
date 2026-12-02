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
    HiveCase(
        case_id="gc-09",
        material="\n".join(
            [
                "下单接口先开 BEGIN，再写 orders 表，最后写 order_items。",
                "两条写入在同一个事务里，提交前调用 append_outbox 写事件行。",
                "提交成功后 relay 进程读 outbox，把事件投递到消息队列。",
                "查询侧按 user_id 走 idx_user_created 这条复合索引。",
                "未提交的事务在 outbox 里没有行，relay 自然看不到它。",
                "outbox 的行要在投递成功后回收，回收时机还没有定。",
                "连接串里 pool_size=20、statement_timeout=3s，是运维统一配的。",
            ]
        ),
        key_items=("BEGIN", "append_outbox", "relay", "idx_user_created"),
        open_gaps=("outbox 行在投递后由谁回收",),
        note="主干是 开事务 → 写 outbox → relay 投递 → 索引查询；pool_size 是显眼但次要的背景",
    ),
    HiveCase(
        case_id="gc-10",
        material="\n".join(
            [
                "存储引擎的每次写入先追加到 wal，再改 memtable。",
                "memtable 超过阈值就冻结成 immutable，交给后台 compact 线程。",
                "compact 把 immutable 落成 sstable，落盘之后才允许回收 wal 段。",
                "崩溃恢复从最后一个 checkpoint 开始重放 wal。",
                "checkpoint 由后台线程每 60 秒推进一次。",
                "回收 wal 段依赖 checkpoint，checkpoint 落后时怎么截断没有写。",
                "rocksdb 的 block_cache 配成 512MB，是照官方建议抄的。",
            ]
        ),
        key_items=("wal", "memtable", "compact", "sstable"),
        open_gaps=("checkpoint 落后时 wal 段怎么截断",),
        note="主干是 wal → memtable → compact → sstable 的落盘顺序；block_cache 是显眼但次要的背景",
    ),
    HiveCase(
        case_id="gc-11",
        material="\n".join(
            [
                "连接池启动时建 8 条到主库的长连接。",
                "取连接走 borrow，等待超过 wait_timeout 就抛 PoolExhausted。",
                "borrow 之后必须 release，否则连接泄漏，池子越用越少。",
                "分片路由按 uid 取模选库，跨分片查询走 scatter。",
                "scatter 把同一查询发给全部 shard，再在应用内存里归并。",
                "borrow 抛 PoolExhausted 之后那条连接归谁，没有写。",
                "pgbouncer 摆在应用和主库之间，是 DBA 早就部署好的。",
            ]
        ),
        key_items=("borrow", "release", "scatter", "shard"),
        open_gaps=("borrow 抛错之后连接归谁释放",),
        note="主干是 borrow → release 的配额链 → 分片路由 → scatter 归并；pgbouncer 是背景",
    ),
    HiveCase(
        case_id="gc-12",
        material="\n".join(
            [
                "网关调下游用 retry 包装，最多 3 次，指数退避。",
                "只有 idempotent 标记为真的请求才允许重试。",
                "每次重试前先读 deadline，剩余不足 200ms 直接放弃。",
                "超时抛 DeadlineExceeded，由上层 fallback 返回缓存快照。",
                "重试与超时都记进 metrics，但没有上报 trace。",
                "fallback 用的快照新鲜度没有校验，多旧都照发。",
                "grpc 的 keepalive 参数一直用默认值，没人改过。",
            ]
        ),
        key_items=("retry", "idempotent", "deadline", "DeadlineExceeded"),
        open_gaps=("fallback 快照的新鲜度由谁校验",),
        note="主干是 retry → idempotent 门禁 → deadline 预算 → DeadlineExceeded 出口；keepalive 是背景",
    ),
    HiveCase(
        case_id="gc-13",
        material="\n".join(
            [
                "客户端连上先发 ClientHello，带 supported_versions 与 key_share。",
                "服务端回 ServerHello，选定版本并给出密钥材料。",
                "双方各自算 shared_secret，再派生握手密钥。",
                "之后所有记录都用会话密钥加解密，序列号单调递增。",
                "session_ticket 下发后，客户端下次可以走 0-RTT 恢复。",
                "0-RTT 数据没有前向保密，服务端默认仍然接受。",
                "nginx 的 ssl_buffer_size 设成 4k，是从旧配置继承来的。",
            ]
        ),
        key_items=("ClientHello", "ServerHello", "shared_secret", "session_ticket"),
        open_gaps=("0-RTT 的重放窗口由谁限制",),
        note="主干是 ClientHello → ServerHello → shared_secret → 记录加密；ssl_buffer_size 是背景",
    ),
    HiveCase(
        case_id="gc-14",
        material="\n".join(
            [
                "入口网关先过令牌桶，桶容量 100，每秒补 20 个。",
                "桶空就返回 429，并在响应头带 Retry-After。",
                "过了限流进幂等中间件，幂等键在 Redis 里查。",
                "键命中就回放上次的响应，不再进业务逻辑。",
                "未命中时先占位，再执行业务，最后写回结果。",
                "占位与写回之间进程崩溃，这条键会一直停在 pending。",
                "sentinel 集群三个月前上线，主从切换一直没演练过。",
            ]
        ),
        key_items=("令牌桶", "幂等键", "占位", "pending"),
        open_gaps=("停在 pending 的键由谁清理",),
        note="主干是 令牌桶 → 幂等键 → 占位 → 写回；sentinel 是显眼但次要的背景",
    ),
    HiveCase(
        case_id="gc-15",
        material="\n".join(
            [
                "转账服务先锁 from_account，再锁 to_account。",
                "两笔反向转账并发时，各自持一把锁等另一把，形成死锁。",
                "数据库侧的 detect 发现死锁后，回滚代价小的事务。",
                "应用层重试被回滚的事务，最多两次。",
                "锁顺序约定写在 wiki 上：按 account_id 升序加锁。",
                "但批量转账走 bulk_transfer，它按输入顺序加锁。",
                "pg_locks 视图能看到全部等待关系，DBA 经常盯着看。",
            ]
        ),
        key_items=("from_account", "to_account", "detect", "bulk_transfer"),
        open_gaps=("bulk_transfer 什么时候改成升序加锁",),
        note="主干是加锁顺序 → 死锁 → detect 回滚 → 重试；pg_locks 监控是背景",
    ),
    HiveCase(
        case_id="gc-16",
        material="\n".join(
            [
                "producer 把任务投进 bounded_queue，容量 1024。",
                "队列满时 producer 阻塞，而不是把任务丢掉。",
                "consumer 每次取 32 条，处理完再批量 ack。",
                "ack 之前进程退出，消息会被重新投递。",
                "重复投递要求 handler 幂等，但 handler 只记了一条去重日志。",
                "消费速率低于生产速率时，阻塞会沿着调用链传回上游。",
                "kafka 的 retention 设成 7 天，是集群统一策略。",
            ]
        ),
        key_items=("bounded_queue", "producer", "consumer", "ack"),
        open_gaps=("handler 只记去重日志，重复投递靠什么挡住",),
        note="主干是 producer 阻塞 → bounded_queue → consumer → ack → 重投；kafka retention 是背景",
    ),
    HiveCase(
        case_id="gc-17",
        material="\n".join(
            [
                "任务中心维护一个 worker_pool，固定 16 个进程。",
                "每个 worker 从共享队列取任务，取不到就 sleep 50ms。",
                "任务里的 CPU 密集段会占满一个核，进程数就是并发上限。",
                "长任务没有超时，一个卡住的 worker 会永久占着位。",
                "看护进程的检查只看进程存活，不看任务进度。",
                "扩容的方式是改配置再重启，重启会丢掉正在跑的任务。",
                "celery 的 broker 是 redis，早就配好了。",
            ]
        ),
        key_items=("worker_pool", "长任务", "看护进程", "扩容"),
        open_gaps=("重启时正在跑的任务由谁接手",),
        note="主干是 固定池 → 长任务占位 → 看护失效 → 扩容重启；celery broker 是背景",
    ),
    HiveCase(
        case_id="gc-18",
        material="\n".join(
            [
                "install 时先读 lockfile，依赖图按 lockfile 建出来。",
                "依赖图里同一个包出现两个版本时，解析器尝试提升到共同祖先。",
                "提升失败就保留多份副本，各自隔离。",
                "peer 依赖不满足时只警告，不中断安装。",
                "安装完成后写回 lockfile，条目按拓扑排序。",
                "peer 依赖在运行时缺包，只会在第一次 require 时报错。",
                "CI 里用的是 pnpm，本地还有人在用 npm。",
            ]
        ),
        key_items=("lockfile", "依赖图", "共同祖先", "拓扑排序"),
        open_gaps=("peer 依赖只警告，谁保证运行时不出错",),
        note="主干是 lockfile → 依赖图 → 提升或保留副本 → 写回；pnpm 与 npm 的差异是背景",
    ),
    HiveCase(
        case_id="gc-19",
        material="\n".join(
            [
                "构建系统按源文件哈希算 cache_key。",
                "命中就把上次的产物软链到输出目录。",
                "头文件的依赖没有进哈希，改 .h 不会触发重建。",
                "增量构建只比 mtime，mtime 被 git 改动打乱就会误判。",
                "清理用 cache_prune，按 LRU 淘汰。",
                "头文件漏进哈希这件事，谁补、什么时候补，都没有排期。",
                "远端缓存放在 S3，读一次比本地编译快三倍。",
            ]
        ),
        key_items=("cache_key", "头文件", "mtime", "cache_prune"),
        open_gaps=("头文件依赖由谁补进哈希",),
        note="主干是 cache_key → 命中软链 → 头文件漏哈希 → mtime 误判；S3 远端缓存是背景",
    ),
    HiveCase(
        case_id="gc-20",
        material="\n".join(
            [
                "发布走蓝绿：新版本先起 green，再切流量。",
                "切流量前调 readiness 探针，连续 3 次 200 才算就绪。",
                "readiness 只检查进程端口，不检查依赖的数据库。",
                "切换用 LB 权重，从 0 到 100 分 10 步推。",
                "出错时回滚就是把权重切回 blue。",
                "回滚不会断开 green 上的长连接，它们会继续打到新版本。",
                "发布窗口定在周二凌晨，是运维排班决定的。",
            ]
        ),
        key_items=("green", "readiness", "权重", "长连接"),
        open_gaps=("回滚后 green 上的长连接由谁断开",),
        note="主干是 green → readiness → 权重切换 → 回滚；发布窗口是背景",
    ),
    HiveCase(
        case_id="gc-21",
        material="\n".join(
            [
                "抽取阶段按 updated_at 增量拉取，每批 5000 行。",
                "落地先写 staging 表，再做 dedupe。",
                "dedupe 按业务主键取最新一条，旧版本直接丢弃。",
                "清洗之后 merge 进 fact 表，merge 用 upsert。",
                "upsert 只更新非空字段，空值会被旧值覆盖回来。",
                "任务失败重跑时，水位从最近一次继续。",
                "空值该不该覆盖旧值，没有人和下游对过。",
                "调度器是 airflow，DAG 里配了 retries=2。",
            ]
        ),
        key_items=("staging", "dedupe", "merge", "水位"),
        open_gaps=("空值覆盖旧值的口径由谁定",),
        note="主干是 增量抽取 → staging → dedupe → merge；airflow retries 是背景",
    ),
    HiveCase(
        case_id="gc-22",
        material="\n".join(
            [
                "实时链路先按 event_time 打 watermark，容忍 5 分钟乱序。",
                "窗口是 1 分钟的滚动窗，窗口结束后触发聚合。",
                "聚合结果写 sink 前先做去重，键是 window_start 加业务键。",
                "超过 watermark 的迟到数据走 side_output，不进主窗口。",
                "side_output 里的数据要补算进结果，补算任务还没有人写。",
                "状态后端用 rocksdb，checkpoint 每 30 秒一次。",
            ]
        ),
        key_items=("watermark", "滚动窗", "去重", "side_output"),
        open_gaps=("side_output 的迟到数据怎么补算",),
        note="主干是 watermark → 滚动窗 → 聚合去重 → sink；rocksdb 状态后端是背景",
    ),
    HiveCase(
        case_id="gc-23",
        material="\n".join(
            [
                "上游给 event 加字段时不改 schema 版本号。",
                "下游 reader 用 Avro，按 writer schema 反序列化。",
                "新增字段带默认值，老 reader 直接忽略它。",
                "删除字段时 writer 仍然写，reader 找不到就报 SchemaMismatch。",
                "registry 里保留全部历史版本，兼容性在注册时检查。",
                "兼容性只跑了 backward，forward 一直没有配。",
                "消费端还有一份手写的字段映射表，没人维护。",
                "kafka 集群刚升到 3.x，broker 侧一切正常。",
            ]
        ),
        key_items=("Avro", "SchemaMismatch", "registry", "兼容性"),
        open_gaps=("forward 兼容没配，谁保证老 reader 不被写坏",),
        note="主干是 writer schema → reader 反序列化 → 删字段报错 → registry 检查；kafka 升级是背景",
    ),
    HiveCase(
        case_id="gc-24",
        material="\n".join(
            [
                "新推荐位挂在 feature_flag 后面，默认关闭。",
                "灰度按 uid 哈希取模放 5%。",
                "命中灰度的请求走新链路，其余走旧链路。",
                "两条链路都打点，指标在同一个看板上。",
                "回滚就是把 feature_flag 关掉。",
                "推送延迟最长 30 秒，这期间旧实例仍跑旧逻辑。",
                "配置中心用 Apollo，审计早就过了。",
            ]
        ),
        key_items=("feature_flag", "灰度", "推送延迟", "Apollo"),
        open_gaps=("推送延迟窗口内新旧逻辑并存，由谁保证一致",),
        note="主干是 feature_flag → 灰度取模 → 新旧链路分流 → 关闭回滚；Apollo 是显眼但次要的背景",
    ),
    HiveCase(
        case_id="gc-25",
        material="\n".join(
            [
                "优先级是三档：high、normal、low。",
                "取任务时先扫 high，扫空了才降级到 normal。",
                "high 档没有配额，长任务进来会长期占住。",
                "低优先级任务可能一直饿着，监控上只报了队列深度。",
                "抢占是只在进程重启时发生的，运行中不抢。",
                "优先级写在任务提交参数里，由调用方自己填。",
                "Redis 的 zset 用来存队列，score 是入队时间。",
            ]
        ),
        key_items=("优先级", "配额", "抢占", "队列深度"),
        open_gaps=("低优先级任务饿死时由谁兜底",),
        note="主干是 分档 → 先扫高档 → 无配额 → 低档饥饿；zset 是显眼但次要的背景",
    ),
    HiveCase(
        case_id="gc-26",
        material="\n".join(
            [
                "继承按 global、service、env 三层来。",
                "下层没写的键沿用上层值，写了的直接覆盖。",
                "列表类型的键是整体替换，不是逐项合并。",
                "env 层留空的字符串会当成显式空值，把上层默认值覆盖掉。",
                "导出配置时只导出本层显式写过的键。",
                "发布脚本做回填，把默认值写进 env 层。",
                "回填只在发布时跑，跑完之后配置漂了没人管。",
                "env 层留空到底算不算显式空值，没人和业务确认过。",
            ]
        ),
        key_items=("继承", "整体替换", "显式空值", "回填"),
        open_gaps=("env 层留空算不算显式空值",),
        note="主干是 三层继承 → 覆盖规则 → 空值陷阱 → 回填脚本；config.example.yaml 是背景",
    ),
    HiveCase(
        case_id="gc-27",
        material="\n".join(
            [
                "服务端用 counter 记请求总数，histogram 记延迟分位。",
                "上报前先做采样，每 100 条只抽 1 条。",
                "采样只对 counter 生效，histogram 是全量上报。",
                "分位数是在客户端算的，跨实例不能直接相加。",
                "聚合层把各实例的 p99 再取平均，这个数没有统计意义。",
                "告警阈值配在 p99 上，所以最近误报很多。",
                "Prometheus 的 scrape_interval 是 15 秒，全局统一。",
            ]
        ),
        key_items=("counter", "histogram", "采样", "分位数"),
        open_gaps=("跨实例的分位数该怎么合，口径由谁定",),
        note="主干是 counter 与 histogram → 采样 → 客户端分位 → 聚合失真；scrape_interval 是背景",
    ),
    HiveCase(
        case_id="gc-28",
        material="\n".join(
            [
                "告警规则按 service 聚合成一条，避免刷屏。",
                "同一个 service 在 10 分钟内只发一次。",
                "依赖告警会抑制下游告警，抑制关系写在 rules.yaml。",
                "抑制按 label 匹配，没有做环路检测。",
                "两个服务互相依赖时，两条抑制会互相吞掉。",
                "值班同学靠静默按钮止血，静默没有过期时间。",
                "告警走 pagerduty，路由按排班表。",
            ]
        ),
        key_items=("抑制", "环路检测", "静默", "rules.yaml"),
        open_gaps=("静默没有过期时间，谁负责解除",),
        note="主干是 聚合 → 抑制 → label 匹配 → 互吞；pagerduty 路由是背景",
    ),
    HiveCase(
        case_id="gc-29",
        material="\n".join(
            [
                "入口生成 trace_id，写进日志上下文。",
                "跨进程调用时把 trace_id 放进 header 透传。",
                "只有 HTTP 客户端注入了 header，消息队列的 producer 没有。",
                "消费端从消息里取不到 trace_id，只能新起一条链。",
                "异步任务用的线程池不继承 MDC，上下文照样会丢。",
                "链路的采样率是 1%，决策只在入口做一次。",
                "otel collector 部署了两个副本，是上个月加的。",
            ]
        ),
        key_items=("trace_id", "header", "MDC", "采样率"),
        open_gaps=("消息队列那条断链由谁补 trace_id",),
        note="主干是 trace_id → header 透传 → MQ 断链 → 线程池丢上下文；collector 是背景",
    ),
    HiveCase(
        case_id="gc-30",
        material="\n".join(
            [
                "本地缓存是 LRU，容量 10000 条。",
                "get 命中就把节点移到链表头。",
                "put 超过容量时，把链表尾的节点移出去。",
                "淘汰回调是同步的，慢盘会把 get 一起拖住。",
                "缓存键是字符串拼接，里面没有租户前缀。",
                "两个租户的键会撞在一起，读到别人的数据。",
                "补上租户前缀之后旧键怎么迁，没有人给方案。",
                "guava 的 CacheBuilder 配了 expireAfterWrite=10m。",
            ]
        ),
        key_items=("LRU", "链表尾", "淘汰回调", "租户前缀"),
        open_gaps=("键里补租户前缀之后旧键怎么迁",),
        note="主干是 LRU 链表 → 淘汰 → 同步回调 → 键缺租户；guava 配置是背景",
    ),
    HiveCase(
        case_id="gc-31",
        material="\n".join(
            [
                "缓存 miss 时直接查库，没有做互斥。",
                "热点键失效的瞬间，几百个请求同时打到库上。",
                "连接池是 20 条，很快被打满。",
                "打满之后别的接口也拿不到连接，故障扩散出去。",
                "补救方案是加 singleflight，同一个键只放一个请求。",
                "singleflight 只挡本进程，多副本是各放一个。",
                "redis 集群是主从模式，读写都压在主节点。",
            ]
        ),
        key_items=("miss", "singleflight", "连接池", "多副本"),
        open_gaps=("多副本之间怎么只放一个请求进库",),
        note="主干是 miss → 击穿 → 连接池打满 → singleflight 只挡单进程；redis 主从是背景",
    ),
    HiveCase(
        case_id="gc-32",
        material="\n".join(
            [
                "发布后缓存是空的，第一波请求全部回源。",
                "预热脚本按热门榜的顺序灌 5000 个键，灌完才开始放量。",
                "热门榜每天凌晨生成，榜外的键不会被预热。",
                "写入路径先更库再删缓存。",
                "删除失败只记一条日志，旧值留到过期。",
                "TTL 定的是 24 小时。",
                "本地缓存与远端是两级，本地没有失效通知。",
                "预热脚本失败不重试，第二天才补。",
            ]
        ),
        key_items=("预热", "热门榜", "TTL", "本地缓存"),
        open_gaps=("删除失败后靠什么保证最终一致",),
        note="主干是 预热 → 回源 → 先更库再删缓存 → 旧值留到过期；两级缓存是显眼但次要的背景",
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
