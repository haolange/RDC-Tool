## 1. 使用的框架与方法
- **框架**：纯 Python `logging`（标准库），无第三方日志框架。
- **输出形式**：全部为**文件日志**，使用 `rdc_tool.io_utils.rotating_log_handler` 创建的 `logging.handlers.RotatingFileHandler`；CLI 根 logger 默认输出到 stderr/stdout（被统一 reconfigure 为 utf-8）。
- **滚动策略**：所有进程级日志采用 `maxBytes=2 MiB` + `backupCount=1`（当前文件 + 1 个轮换生成，单份不超过 2 MiB，常驻文件最多一份历史）。常量定义见 `io_utils.PROCESS_LOG_MAX_BYTES` / `PROCESS_LOG_BACKUPS`。
- **编码**：处理器强制 `encoding="utf-8"`。

## 2. 关键文件
- `rdc_tool/io_utils.py` — 提供统一的 `rotating_log_handler(path)` 工厂与 `PROCESS_LOG_MAX_BYTES=2*1024*1024`、`PROCESS_LOG_BACKUPS=1` 常量。
- `rdc_tool/cli.py` — CLI 入口通过 `logging.getLogger().setLevel(...)` 设置根 logger 级别，并读取环境变量 `RDC_TOOL_LOG_LEVEL`（默认 `WARNING`）。
- `rdc_tool/daemon/server.py` — Daemon 进程主流程：`basicConfig(level=, handlers=[handler])` 配合 `RotatingFileHandler` 写入 `daemon.log`；格式字符串固定为 `"%(asctime)s pid=%(process)d [%(name)s] %(levelname)s: %(message)s"`；接受 `--log-level` CLI 参数（默认 `INFO`）。
- `rdc_tool/daemon/state.py` — 暴露 `daemon_log_path(context)` 作为 daemon 日志路径的权威来源（Daemon/Worker 都复用）。
- `rdc_tool/daemon/worker.py` — 每个 worker 以 `f"rdc_tool.worker_stderr.{self.context_id}"` 创建**带上下文前缀的子 Logger**，关闭 propagate，按 `worker_log_path(context_id)` 写独立日志文件；`_pump_stderr` 把子进程原始 stdout/stderr 行写入该文件。
- `rdc_tool/config.py` — `RdcToolConfig.log_level: str = "INFO"`，`from_env()` 读取 `RDC_TOOL_LOG_LEVEL` 覆盖。
- `rdc_tool/runtime/settings.py` — 运行时配置持久 schema 包含 `log_level`；`_RUNTIME_CONFIG_KEYS` 显式注册键名；`set_log_level` RPC 会更新 `live_state._config.log_level` 并调 `logging.getLogger().setLevel(...)`。
- `rdc_tool/runtime/operations/core.py` — 暴露 `set_log_level` action：解析 level（支持 `trace/debug/info/warn/warning/error`），同时 `settings._apply_runtime_config({"log_level": level})` 持久化。
- `tests/test_runtime_config.py` — 断言配置集合包含 `log_level`，是对可配置性的测试约束。

## 3. 架构与约定
### 3.1 三套日志出口（进程粒度分离）
| 进程 | Logger 命名空间 | 文件 | 级别来源 | 备注 |
|---|---|---|---|---|
| CLI 调用方 | 根 logger (`""`) | stderr (utf-8) | `RDC_TOOL_LOG_LEVEL` env，默认 `WARNING` | 仅控制 console 输出 |
| Daemon | 自定义 root（`basicConfig`）+ `rdc_tool.daemon` | `.../daemon_{context}/daemon.log` | `--log-level` arg，默认 `INFO` | 固定 `pid=` + `[name]` + 消息格式 |
| Worker | `rdc_tool.worker_stderr.<context_id>` | `.../daemon_{context}/worker.log` | 固定 `INFO`，propagate=False | 只复制子进程原始文本（`%(message)s`） |

### 3.2 模块级 Logger 获取方式
- 顶层服务：多数用 `logger = logging.getLogger(__name__)`（例如 `render_service`、`pipeline_service`、`perf_service`、`event_graph`、`session_manager`、`patch_engine`、`artifact_store`、`runtime.live_state`、`runtime.operations.core`）。
- 需要共享层级命名的地方：`rdc_tool.daemon`、`rdc_tool.core.perf_service`、`rdc_tool.runtime`，在 daemon/server.py 中通过 `basicConfig` 设置的 handler 捕获。
- 进程间隔离的 worker 日志通过带 `context_id` 的命名空间实现，避免不同上下文日志互相串扰。

### 3.3 运行时动态调整
- 运行时代码可通过 `rd.core.set_log_level` 操作（对应 operation def 名称 `rd.core.set_log_level`）将新 level 应用至全局 root logger，并持久进 `RdcToolConfig.log_level`。
- level 名称大小写不敏感：`str.upper()` 后再 lookup `logging` 级别。
- get_logs 支持按最小级别过滤（枚举包括 `trace, debug, info, warn, warning, error`）。

## 4. 已观察到的约定与约束
- **约定（描述性）**：业务模块使用 `logging.getLogger(__name__)` 或指定包名（如 `rdc_tool.runtime`、`rdc_tool.daemon`）来获取 logger，而不是直接使用 `logging.info(...)`。
- **约定（描述性）**：所有进程级文件日志一律经过 `rdc_tool.io_utils.rotating_log_handler`，因此遵循 2 MiB / 保留 1 份滚动的统一上限。
- **约定（描述性）**：CLI 端日志级别走环境变量 `RDC_TOOL_LOG_LEVEL`（默认 `WARNING`）；daemon 端走 `--log-level` 参数（默认 `INFO`）；二者最终都映射到 `logging` 内置 level。
- **约定（描述性）**：每个 worker 日志文件名由 `worker_log_path(context_id)` 决定，且 logger `propagate=False`，确保父子进程日志物理隔离。
- **规则（由类型/编目声明约束）**：运行时持久化配置 schema 明确包含 `log_level: str = "INFO"`（`config.py::RdcToolConfig`）；`runtime/settings.py::_RUNTIME_CONFIG_KEYS` 将其列入白名单，未在此集合中的字段不会被序列化/反序列化。
- **规则（由测试验证）**：`tests/test_runtime_config.py` 断言配置对象必须拥有 `{"artifact_dir", "log_level", "snapshot_retention", "runtime_limits"}` 四个字段，说明新增 runtime config 需同步维护此 set。
- **规则（由源码直接实施）**：daemon main 中使用 `logging.basicConfig(...)` 注册唯一的 rotating file handler，而非各组件各自调用，从而保证 daemon 进程只有一个受控日志输出点（含 PID、时间戳、名称、level、消息五段格式）。
- **规则（由源码直接实施）**：CLI 启动阶段对所有 `sys.stdout` / `sys.stderr` 执行 `.reconfigure(encoding="utf-8")`，使 console 输出的日志编码统一为 UTF-8，避免 Windows 终端下的编码混用问题。