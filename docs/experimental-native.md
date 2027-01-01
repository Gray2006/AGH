# 可选 Rust 后端与结构化证据

这里是 5.16.0 开发候选中的独立研究模块，不是正式安装包更新。默认使用原 Python 后端；
不自动编译、下载、启动 Rust，不更改既有数据库格式或学习规则。

## 选择可信证据的最短路径

当宿主已核验来源、授权范围和来源归属，并有完整 JSON 记录时，可调用
`agh.decision_bound.decide_bound_records(problem, bindings, predicates)`。
`bindings` 必须覆盖全部来源，`predicates` 必须覆盖全部条件。函数对每条记录仅校验其所属选项，
不调用模型、不写学习状态。缺失任一条件、冲突、无法核验、预算不足或多个符合项时拒绝自动决策。
它比原先 typed coverage 的候选排除准则更保守：即使另一条件已排除一个选项，缺失字段仍拒绝。
来自模型的归属、哈希或置信不能替代可信采集。文本 SHA-256 校验并不证明来源真实性。
任意自然语言材料仍使用原模型及核验路径；不能将这个结构化快速路径解释为通用认知突破。

## 可选本机构建

在独立工作目录中使用 Rust 1.85 或更新版（实测 1.101.0）：

```sh
cargo test --locked --offline
cargo build --release --locked --offline
sha256sum target/release/agh-decision-kernel
```

Python wheel 不携带原生程序；宿主可选择自己审核并固定实际构建文件的 SHA-256。
不支持从网络自动下载可执行程序。Linux 已验证，尚未完成 Windows 管道与实机原生测试。

```python
from agh.experimental_backend import DecisionBackendRouter

# task 为已构建的 SingleDecisionTask；binary 与 digest 来自受信的本机编译结果。
with DecisionBackendRouter(mode="shadow", binary=binary, expected_sha256=digest) as router:
    router.prewarm(task)  # 仅显式准备符合准入范围的任务
    # 在既有 run_single_decision 调用中追加 experimental_verified_evaluator=router
```

`python` 默认不启动子进程。可选 `shadow` 独立复核但保留 Python 结果。
`auto` 仅使用显式准备、范围受限的任务，默认独立审计；未满足准入、错误、超时、
进程崩溃或核验不一致时返回原 Python 路径，实例故障锁存，不自动重试。关闭审计的模式仅用于
隔离性能研究，不建议部署。先前真实本地配对测试中，审计模式额外开销、冷态及形态波动依然存在，
因此不启用为默认，也不宣称所有负载加速。

内存身份缓存和 `MemoryBackendRouter` 均独立可选，保持原 SQLite 事务回滚。
模型缺口追问与锚定反馈为新可选路径；后续证据不能替代初始独立阅读，未核验的反馈不能自动学习。
所有公开机制需保留真实模型、负面和独立验收记录，当前不满足 6.0.0 发布门槛。
