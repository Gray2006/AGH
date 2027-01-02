# 原生模块开发

`task_runtime` 是纯 Rust 库，负责任务调用与重试预留、完成确认、令牌和调用上限。它不导入 Python、界面或模型 SDK。`evidence` 依赖该库，负责 Python 接口和错误转换。宿主负责输入来源、调用权限和对外报告。这个拆分不修改存储格式，不自动启用扩展。
任务图构建和分层调度位于 `task_runtime::graph`。校验器独立读取原依赖，拒绝遗漏、重复、先于依赖运行及同层乱序。循环依赖、旧扩展或校验失败时由宿主重新处理。

## 独立验证

在仓库根目录使用稳定版 Rust 运行以下命令。第一条仅测试核心规则，无需安装 Python 或链接解释器。

```sh
cargo test --locked --manifest-path native/Cargo.toml -p task_runtime
cargo fmt --manifest-path native/Cargo.toml --all -- --check
cargo clippy --locked --manifest-path native/Cargo.toml -p task_runtime --all-targets -- -D warnings
```

## 集成验证

同一仓库的原生模块共用 `native/Cargo.lock`。在已安装项目依赖的隔离 Python 3.12 环境中运行 `python -m pip install ./native/evidence`。双平台工作流位于 `.github/workflows/rust-core.yml`。模块内部版本独立于应用版本。调用方按 API 版本 1 检查兼容性，旧宿主可继续使用 Python 路径。

## 学习与策略评估

在 `with agh.rust_preview.rust_runtime() as runtime:` 中调用原有学习接口，可使用 Rust 视角排序。宿主提供对数值以保持跨平台一致，重名视角使用原排序。用 `runtime.frame_rankings` 核对使用次数。策略晋级须同时通过原有独立样本、身份和事务检查。数值判定不一致时停止写入，退出上下文后可用原路径重放。同分排序与降低令牌开销均不能证明模型能力提升。
