# AGH 5.15.0 开发候选：可核验证据与模型用量治理

本轮基于 5.14.0 的可靠性优化候选。新增两项实际机制，不仅仅是更改版本号：透明日志独立收据，以及跨模型协议逐次用量治理。没有新增强制依赖或默认模型调用；原有规则路径仍为零 Token。

## 1. 可移植证据收据

以前取树根、生成证明需要重新扫描整棵 Merkle 树。旧的 membership 校验不验证声明的序号或树大小。
现在维护增量哈希层，保留旧有奇数节点复制规范；append O(log n)，root O(1)，proof O(log n)，哈希层空间 O(n)。
同一锁内固定树头和索引证明，避免并发追加造成的快照不一致。

`verify_receipt` 离线核验原始 JSON payload 哈希、签发方签名、包含日志的签名树头、准确的索引、签名树大小、方向、路径长度和奇数节点补齐。调用方必须独立取得可信签发方密钥与日志密钥。

```python
from agh.claims import TransparencyLog, sign_statement, verify_receipt
from agh.crypto import KeyRing

issuer = KeyRing.with_secret("issuer", b"demo-issuer").get("issuer")
log_key = KeyRing.with_secret("log", b"demo-log").get("log")
payload = {"evaluation": "passed", "cases": 30}
statement = sign_statement(
    issuer, statement_id="run-42", issuer="team-a", subject="candidate",
    claim="regression result", payload=payload,
)
log = TransparencyLog(log_key)
receipt = log.receipt(log.append(statement))
assert verify_receipt(statement, payload, receipt, issuer_key=issuer, log_key=log_key)
assert not verify_receipt(statement, {"cases": 31}, receipt, issuer_key=issuer, log_key=log_key)
```

示例 HMAC 只是本地测试；跨组织应使用独立 Ed25519 私钥签名、受信公钥验签。
收据不证明声明事实为真，不证明最近树头、不证明不同树头一致或日志的全局无分叉；日志实例仍为内存对象。
未包含分隔符的旧声明保持可读可验；含 `|` 的旧签名存在字段歧义，需要重新签发，新签发使用具域标识的规范 JSON 签名。
旧 `signed_head()` 仍可用；新收据使用绑定 `kid` 的版本化树头。历史验签检查签发时间是否超出密钥有效期，同时尊重当前撤销状态。

### 本地性能对照

`python scripts/benchmark_receipts.py`：5000 条声明，250 次相同序列的 root + proof。
旧 PR #2 首轮 f279234 与本候选采用相同输入、签名、索引、环境；输出 SHA-256 完全相同。

| 操作 | 旧版 | 候选 |
|---|---:|---:|
| 5000 次 append | 44.2 ms | 88.8 ms |
| 250 次 root + proof | 4444.5 ms | 1.64 ms |

这是单次本机采样，不是通用吞吐承诺；增量树把一部分开销移动到 append，并保留哈希层以减少重复扫描。输出 SHA-256：`567ef73dcb83b77692f42f8e722a64e661d63c3325a5b799c550ba1515121a75`。

## 2. 多模型连接与自主迭代

- OpenAI 兼容、Anthropic、Gemini 及旧 OpenAI 客户端：默认 HTTP 传输遵守配置 timeout。临时网络错误保留原输出预算，真正截断时才逐级提高预算，到上限不再重复。永久 HTTP 错误停止重试；OpenAI JSON 模式 400 兼容回退最多额外一次。
- 过滤无法作为完整文本处理的状态；Gemini MAX_TOKENS 不返回半截文本，排除 thought 部分；模型显式拒绝或拦截不自动重试。
- `last_usage` 保持最后一次返回的原始用量字典；`last_attempt_usage` 按实际发送记录每次返回用量，`None` 表示未报告，不等于 0。顺序使用单客户端；并发调用请各用一个实例。多协议客户端隐藏 API key 的 repr。仅默认 loopback 的无密钥预设可省略 Authorization，远端仍需显式配置密钥。
- 自主迭代累计 OpenAI total_tokens（或完整输入输出计数）、Anthropic 输入输出和缓存读写计数、Gemini totalTokenCount。账户实际费用由服务端账单确定。
- `--daily-budget N` 是当前运行的已报告 token **软预算**，并非跨进程每日硬预算。预算模式关闭隐式调用重试及 JSON 400 回退；已报告用量到阈值或任一调用未报完整用量时，停止后续模型变异。本次请求仍可能超过剩余额度。报告新增 `model_attempts`、`unreported_usage_attempts`；`tokens_used` 为已报告合计，不含未知部分。日志新增 `llm.usage` 记录。

协议参考：[OpenAI Chat API](https://platform.openai.com/docs/api-reference/chat/object)、[Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create)、[Gemini generateContent](https://ai.google.dev/api/generate-content)。

## 3. 使用及验证边界

当前 PyPI 5.14.0 是此前已发正式版（2026-12-20），此开发候选未发布，未改动已发布 tag 或下游依赖锁定。源码版本为 5.15.0。
模型协议与用量测试使用注入 transport，不调用或评价真实模型；未声称改进模型的语言、推理能力或实测服务账单。

候选新增 85 项离线专项测试（证据收据、三协议和旧客户端、自治预算），全部通过。仅模型适配专项 44 项在上一轮候选 f279234 中复跑，1 项通过、43 项失败；其中包括此前缺少逐次计量字段的新契约，不能把失败数量等同于独立缺陷数。
下游 AGH-CGK 草稿 #12、7631feebf885dd047fcb35cec67c43e0ce402fb9 的 1001 项用本候选源码导入通过，未改动原依赖锁定。
