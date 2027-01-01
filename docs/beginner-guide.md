# 零基础使用指南：给 AI 接入 AGH

适用正式版：AGH 5.14.0。不需要会编程就能先体验审计和多视角分析；有自己的智能体或支持本地 MCP 的软件时，再连接 AGH。这里不把开发中的 6.0 当作已实现功能。

<a name="agh-guide-top"></a>

## 章节导航

- **一、入门与准备**
  - [1. AGH 是什么？](#agh-guide-1)
  - [2. 我应该用哪一种方式？](#agh-guide-2)
  - [3. 第一次安装（不用编程）](#agh-guide-3)
    - [Windows](#agh-guide-3-1)
    - [macOS / Linux](#agh-guide-3-2)
- **二、免费体验与审计**
  - [4. 免费体验多视角分析](#agh-guide-4)
    - [运行第一个离线演示](#agh-guide-4-1)
    - [看不同视角怎么读材料](#agh-guide-4-2)
  - [5. 看懂 AI 的审计报告](#agh-guide-5)
    - [打开可视化报告](#agh-guide-5-1)
    - [导入已有日志](#agh-guide-5-2)
- **三、AI 接入与进阶能力**
  - [6. 让已有 AI 软件调用 AGH（MCP）](#agh-guide-6)
    - [配置本地工具](#agh-guide-6-1)
    - [第一次调用怎样确认成功？](#agh-guide-6-2)
  - [7. 接入 GPT、DeepSeek 或其他实际模型](#agh-guide-7)
  - [8. 不只聊天：AGH 还能做什么？](#agh-guide-8)
- **四、维护与帮助**
  - [9. 维护、安全与常见问题](#agh-guide-9)

<a name="agh-guide-1"></a>

## 1. AGH 是什么？

AI 回答同一个问题，有时会遗漏材料、混淆来源，或者多个智能体各自说得有道理，合起来却无法验证。AGH 是一个帮助智能体**从不同视角分析材料、核对决策依据、记录调用和检查结果**的基础框架。

- 大模型负责生成回答。
- AGH 提供多视角读法、任务协作接口、证据与预算治理、失败记录、重放检查。
- 使用 AGH 的应用负责提供真实材料、模型、可用工具和执行权限。

它不是另一个通用聊天模型，也不是必须打开的桌面聊天软件。现有形态是 Python 库、命令行工具、本地 MCP 服务及 HTML 可视化审计报告。多视角方法是实验性架构，规则读法及部分治理机制已有验证，不保证 AI 一定比原模型准确。

[↑ 返回目录](#agh-guide-top)

<a name="agh-guide-2"></a>

## 2. 我应该用哪一种方式？

| 需求 | 推荐入口 |
| --- | --- |
| 不想付费，只想看看 AGH 有什么用 | 第 3～5 节：离线模拟、审计和多视角体验 |
| 已有支持本地 MCP 的 AI 软件，想直接调用 AGH | 第 6 节：连接本地 MCP |
| 已有模型日志，想统计和看问题 | 第 5 节：审计报告和导入 |
| 自己有智能体项目，希望接入真实模型与治理 | 第 7 节：由应用或编码助手集成 |
| 想研究 AI 学习、协作与治理 | 第 8 节：非聊天能力与独立实验 |

只使用官方聊天网页或手机 App 时，粘贴 GitHub 链接并不能安装 AGH；必须有能运行 Python 或本地工具的宿主。支持 MCP 的软件也需允许启动本地 stdio 服务，具体入口由该软件提供。

[↑ 返回目录](#agh-guide-top)

<a name="agh-guide-3"></a>

## 3. 第一次安装（不用编程）

AGH 5.14.0 可从 PyPI 安装。建议 Python 3.12 或 3.13，最低要求 3.11。第一次需要联网，安装完成后本章离线演示不需要模型密钥。不要以管理员身份运行。

<a name="agh-guide-3-1"></a>

### Windows

**[下载 AGH 5.16.0 Windows x64 独立安装程序（预览版）](https://github.com/Gray2006/AGH/releases/download/v5.16.0-preview.1/AGH-5.16.0-preview-windows-x64.exe)** · [SHA-256](https://github.com/Gray2006/AGH/releases/download/v5.16.0-preview.1/AGH-5.16.0-preview-windows-x64.exe.sha256) · [历史版本](https://github.com/Gray2006/AGH/releases)

预览版未签名，请先校验 SHA-256。双击安装后，在开始菜单打开 AGH Preview，输入 `agh quickstart`。此方式不需要创建虚拟环境。以下步骤适用于需要 Python 环境或复现本指南旧版示例的用户。

1. 到 [Python 官网](https://www.python.org/downloads/) 安装 Python 3.12 或 3.13。
2. 打开开始菜单，搜索 PowerShell。复制以下每一行并按 Enter；若你装的是 3.12，把两处 `py -3.13` 换为 `py -3.12`。

```powershell
py -3.13 --version
cd $HOME
mkdir AGH-start
cd AGH-start
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install agh-gestalt==5.14.0
.\.venv\Scripts\python.exe -m agh --version
```

看到 AGH 5.14.0 即安装成功。若 AGH-start 已存在，请选不同新目录，不删除已有项目。此方式不必安装 Git，也不用改变 PowerShell 执行策略。

<a name="agh-guide-3-2"></a>

### macOS / Linux

先安装或确认 Python 3.12/3.13；Linux 可能需要系统的 venv 组件。打开终端，逐行执行：

```bash
python3 --version
cd ~
mkdir AGH-start
cd AGH-start
python3 -m venv .venv
.venv/bin/python -m pip install agh-gestalt==5.14.0
.venv/bin/python -m agh --version
```

若默认 python3 不是推荐版本，请用已安装的对应命令（例如 python3.13）创建环境。后文 Windows 使用 `.\.venv\Scripts\python.exe`，macOS/Linux 使用 `.venv/bin/python`，后续参数相同。

[↑ 返回目录](#agh-guide-top)

<a name="agh-guide-4"></a>

## 4. 免费体验多视角分析

<a name="agh-guide-4-1"></a>

### 运行第一个离线演示

在刚才创建的目录，Windows 执行：

```powershell
.\.venv\Scripts\python.exe -m agh quickstart
```

macOS/Linux：

```bash
.venv/bin/python -m agh quickstart
```

这次会模拟三次模型调用、标记问题、核对日志和导出失败记录，不发送真实模型请求。生成的 `agh-quickstart/run.jsonl` 是审计记录，`failures.json` 是失败样本。若想独立重试，可使用 `--dir 新目录名`，不要覆盖想保留的记录。

<a name="agh-guide-4-2"></a>

### 看不同视角怎么读材料

Windows：

```powershell
.\.venv\Scripts\python.exe -m agh hive --rounds 3
```

macOS/Linux 用同样参数：`.venv/bin/python -m agh hive --rounds 3`。

默认使用当前正式版题库的第一道样例。AGH 内置规则视角会在样例中尝试找主体、背景、冲突和缺口，并显示多轮结果。观察不同读法的分歧以及未解决部分，不应把多数观点或得分当成真相。这个示例使用本地规则，不是 GPT 等真实模型。

[蜂巢架构与实验](gestalt-hive.md) · [项目证明了什么、没证明什么](what-it-proves.md)

[↑ 返回目录](#agh-guide-top)

<a name="agh-guide-5"></a>

## 5. 看懂 AI 的审计报告

<a name="agh-guide-5-1"></a>

### 打开可视化报告

完成第 4 节的 quickstart 后，Windows 运行：

```powershell
.\.venv\Scripts\python.exe -m agh audit summary --log agh-quickstart/run.jsonl
.\.venv\Scripts\python.exe -m agh audit verify --log agh-quickstart/run.jsonl
.\.venv\Scripts\python.exe -m agh ui --from-run --no-open
```

macOS/Linux 把 Python 路径换成 `.venv/bin/python` 即可。第三条生成本地 HTML，终端会显示文件路径；双击 HTML 用浏览器查看，无需服务器。

- **调用统计**：记录的模型次数、Token 与标记数量。
- **时间线和失败样本**：查找哪一步出现问题、是否已经标记。
- **哈希链校验**：检查这份记录是否被改动；通过并不意味着模型说的话一定正确。

<a name="agh-guide-5-2"></a>

### 导入已有日志

如果自己的应用能导出 JSONL 日志，将文件放在本地工作目录（不要包含密钥），按 [日志导入指南](import-guide.md) 确认格式。Windows 可运行：

```powershell
.\.venv\Scripts\python.exe -m agh import --from-jsonl my_log.jsonl
```

将 my_log.jsonl 替换为自己的文件名。支持自定义、Langfuse、LangSmith 等已支持格式，按终端结果确认导入数量与跳过行。导入只能证明导入之后的记录可核验，不证明原始来源正确。分享报告前要检查聊天原文、模型参数、项目名称和路径。

[↑ 返回目录](#agh-guide-top)

<a name="agh-guide-6"></a>

## 6. 让已有 AI 软件调用 AGH（MCP）

MCP 可以理解成 AI 应用的工具接口。这个正式版本提供三个本地只读工具，不需要模型 API 密钥。它们不自动连接外网、不写文件，也不自动修改其他应用。

<a name="agh-guide-6-1"></a>

### 配置本地工具

1. 先完成第 3 节安装（记住你的 AGH-start 文件夹路径）。
2. 在支持本地 stdio MCP 的 AI 客户端中打开 MCP 或工具配置，按该应用的要求增加一个服务器。如果配置文件已有其他服务器，只添加 agh 条目，不整体覆盖。
3. 以下是常见的 `mcpServers` JSON 格式示例。Windows 把用户名和路径换成自己电脑的实际路径：

```json
{
  "mcpServers": {
    "agh": {
      "command": "C:/Users/YourName/AGH-start/.venv/Scripts/python.exe",
      "args": ["-m", "agh.mcp_server"]
    }
  }
}
```

macOS/Linux 的 command 应改为类似 `/home/yourname/AGH-start/.venv/bin/python`（macOS 通常为 `/Users/yourname/...`）。JSON 示例不是聊天指令；请在客户端真正的本地 MCP 配置中填写。不同软件格式可能不同，且并非所有客户端都接受本版本的 MCP 协议子集。

4. 保存并重新加载客户端。如果工具列表出现 `agh_read`、`agh_learn`、`agh_gaps`，再做一次无敏感内容的真实工具调用。

<a name="agh-guide-6-2"></a>

### 第一次调用怎样确认成功？

可以在已接入工具的 AI 中说：

> 请调用 agh_read 分析这段材料：项目第一步收集需求，第二步核对证据，最后确认结果。指出还有哪些信息不足，并区分工具结果和你自己的推测。

检查客户端的工具调用记录，而不是只看 AI 自称“已接入”。三个工具的作用：

| 工具 | 用途 |
| --- | --- |
| agh_read | 多视角阅读，返回前景、争议、缺口 |
| agh_gaps | 只查尚未解决的缺口 |
| agh_learn | 借助本地知识库进一步探索缺口 |

这些工具的规则分析不消耗模型 Token；宿主本身调用大模型时仍可能收费。默认知识库是包内示例资料（如存在）。使用自己的知识库时请只指向授权的数据，格式及可选路径见[两种集成方向](https://github.com/Gray2006/AGH#两个方向的集成)。

[↑ 返回目录](#agh-guide-top)

<a name="agh-guide-7"></a>

## 7. 接入 GPT、DeepSeek 或其他实际模型

AGH 也可以由应用主动调用模型。先运行 `python -m agh providers`（用第 3 节的项目专用 Python）查看项目支持的适配器及密钥环境变量。列表中的默认模型名是发布时的配置，服务商可能调整模型名称；使用已获授权且兼容的模型，不额外购买额度、不将密钥贴进聊天或代码。

在线服务需要模型服务账号、可用 API 额度和安全配置；本地 Ollama 等方式需要相应的本机模型服务。普通用户不需要自己编写接入代码，可将下方需求交给能实际修改应用文件的编码助手：

> 请基于 AGH 5.14.0（https://github.com/Gray2006/AGH）检查我的 AI 应用，保留原本的模型和界面。优先接入只读分析与审计，按实际任务记录证据、预算和错误，提供独立核验与人工干预，不上传私密数据，不擅自开启联网、付费调用或执行外部操作。先用本地模拟测试证明真实调用 AGH，之后经我同意才用真实模型小规模验证。说明实际配置、通过测试及尚未实现的能力。

AGH 的模型调用、MCP、审计接入是不同的方式；不能把一个只读 MCP 工具误当作通用模型网关。开发者参考 [SDK/API](api.md)、[已有日志集成](import-guide.md) 和 [模型接入说明](https://github.com/Gray2006/AGH#接真-llm)。

[↑ 返回目录](#agh-guide-top)

<a name="agh-guide-8"></a>

## 8. 不只聊天：AGH 还能做什么？

| 能力 | 普通用户怎样理解 |
| --- | --- |
| 多视角阅读与协调 | 同一材料从不同组织角度分析，并列出冲突，而不是盲目投票 |
| 结构核验与证据治理 | 检查输出是否满足预先规定的结构、出处和授权约束 |
| 预算约束 | 应用可先预授权资源，再执行和结算；不是模型平台账单的硬限制 |
| 故障审计及重放 | 记录调用与失败样本，重放支持的流程，验证记录一致性 |
| 受限策略实验 | 比较不同配置，记录失败与效果；不能证明任意任务自主学习成功 |
| 多智能体实验与人类控制 | 提供治理与分工基础，高风险操作应由宿主保留审批、否决或接管 |

AGH 的 6.0 母巢自主决策和单智能体多视角突破属于后续研究，不能将当前规则样例、模型自报或测试通过宣传为已满足通用决策能力。

[↑ 返回目录](#agh-guide-top)

<a name="agh-guide-9"></a>

## 9. 维护、安全与常见问题

| 情况 | 怎么处理 |
| --- | --- |
| 找不到 Python | 安装对应版本，关闭终端重开再检查 |
| 自检提示 frozen config 缺失 | PyPI 安装的审计和 MCP 体验仍可使用；冻结层研究请完整检出正式源码，按研究文档配置。不要把此警告当已通过全套研究环境。 |
| 找不到 agh 模块 | 确认使用项目专用 Python，并重新检查安装 |
| MCP 工具不出现 | 核对本地 Python 的绝对路径、客户端协议支持和配置格式；查看客户端日志 |
| 没有 API 密钥 | 离线演示与本地 MCP 不需要密钥 |
| 模型调用失败 | 先查授权模型、网络、密钥和额度；不要不断重试收费调用 |
| 结果存在冲突 | 查原材料或外部证据；不把工具输出当正确答案 |
| 想更新 AGH | 查看 [正式发布](https://github.com/Gray2006/AGH/releases) 和 [PyPI](https://pypi.org/project/agh-gestalt/)，在新环境安装明确版本后复测；不要直接覆盖运行中的 AI 依赖 |
| 如何停止使用 | 关闭终端或在宿主中停用 AGH MCP；自行启动的后台服务另行停止 |

审计日志包含用户或工程数据时，应按用户隔离、限制访问；默认开发签名密钥不可用于真实生产安全。日志校验只能覆盖相应数据与算法，不是第三方认证。更多请看[边界与证据](what-it-proves.md)。

[↑ 返回目录](#agh-guide-top) · [项目主页](https://github.com/Gray2006/AGH) · [提交问题](https://github.com/Gray2006/AGH/issues)
