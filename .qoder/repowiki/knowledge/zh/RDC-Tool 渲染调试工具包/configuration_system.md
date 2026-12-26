## 总体方案

RDC-Tool 采用「静态声明 + 环境变量覆盖 + 运行期 RPC 设置」三层配置模型，未使用任何外部配置库（如 `pydantic-settings`、`dynaconf`），全部基于 Python stdlib (`os.environ`、`dataclass`) 实现。

## 核心文件与职责

| 文件 | 职责 |
|---|---|
| `rdc_tool/config.py` | 权威数据模型；以 `dataclass` 分组声明所有可配置项并通过 `RdcToolConfig.from_env()` 从环境变量加载默认值 |
| `rdc_tool/runtime/settings.py` | 运行期生效入口：通过 `rd.core.set_config` / `get_config` RPC 读取 `live_state._config`，校验键集合并写回 `live_state._runtime.config` |
| `rdc_tool/host_tools.py` | 宿主工具路径覆盖表 `OVERRIDE_VARIABLES`：将 adb/dxcompiler/spirv_as 等第三方二进制与 `RDC_TOOL_*` 变量绑定 |
| `rdc_tool/runtime_paths.py` | `intermediate_root` 的权威来源：优先取 `RDC_TOOL_INTERMEDIATE_ROOT` |
| `rdc_tool/daemon/worker.py` | 子进程继承的环境变量注入：`RDC_TOOL_CONTEXT_ID`、`RDC_TOOL_DAEMON_PID`、`RDC_TOOL_DAEMON_BIRTH` |
| `rdc_tool/cli.py` | 在 CLI 启动阶段读取 `RDC_TOOL_LOG_LEVEL` 并设置 root logger 级别 |
| `docs/configuration.md` | 用户文档：列出所有受支持的 `RDC_TOOL_` 变量 |
| `tests/test_configuration_doc.py` | 强制约束：枚举源码和脚本中出现的 `RDC_TOOL_[A-Z0-9_]+` 常量，断言它们都在 `docs/configuration.md` 中出现 |

## 架构约定

1. **单一数据模型源**：`RdcToolConfig` 是配置的唯一 schema。其嵌套结构分为三组——`artifact`（制品目录）、`snapshot_retention`（快照保留策略）、`runtime_limits`（上下文数、捕获大小、重放内存倍数等）。
2. **环境变量命名空间**：全部以大写字母+下划线形式，并以 `RDC_TOOL_` 前缀起头；例如 `RDC_TOOL_ARTIFACT_DIR`、`RDC_TOOL_LOG_LEVEL`、`RDC_TOOL_MAX_CONTEXTS`、`RDC_TOOL_REPLAY_MEMORY_MULTIPLIER`。
3. **两组相互独立的环境变量用途**：
   - 应用层配置（`rdc_tool/config.py`）：控制行为参数与上限。
   - 宿主工具覆盖（`host_tools.py::OVERRIDE_VARIABLES`）：仅覆盖本地二进制路径，`adb` 要求绝对路径，其他工具为「目录/名称拼接」。无法找到则抛出 `HostToolUnavailableError`。
4. **运行期动态配置**：通过 `rd.core.set_config` RPC 传入 `config` 字典时，`_apply_runtime_config` 用白名单 `_RUNTIME_CONFIG_KEYS = {"artifact_dir", "log_level", "snapshot_retention", "runtime_limits"}` 严格校验，未知键直接抛出 `ValueError`（见 `test_runtime_config.py`）。
5. **持久化有效配置**：`_serialize_runtime_config` 把 `live_state._config` 序列化为扁平字典，写入 `live_state._runtime.config`，由 `get_config` RPC 暴露。序列化过程使用 `getattr(... or default)` 回退到硬编码默认值，使未初始化的 `live_state` 也能产生稳定输出。
6. **值域约束**：对数值型字段统一使用 `max(1, ...)` / `max(1.0, ...)` 钳制下限（上下文数、会话数、捕获数、字节容量、内存倍数、最近操作数均如此）。
7. **测试辅助变量**：测试套件通过 `RDC_TOOL_INTERMEDIATE_ROOT` 重写中间态根目录（由 `runtime_paths.intermediate_root()` 消费），并在 conftest.py 中以 `setdefault` 形式注入默认值，避免污染系统环境。
8. **平台相关 JSON**：`binaries/windows/x64/renderdoc.json` 不是 RDC-Tool 自身配置，而是 Vulkan Layer Manifest，通过 `enable_environment` / `disable_environment` 字段向 RenderDoc Vulkan 层注入 `ENABLE_VK_RENDERDOC_CAPTURE`、`DISABLE_VK_RENDERDOC_CAPTURE_1_48` 环境开关。

## 观察到的约定（非强制规则）

- 新增可配置项时，应先在 `RdcToolConfig` 的对应 dataclass 中添加字段，再在 `from_env` 中添加同名的 `os.environ.get("RDC_TOOL_XXX")` 分支，并在 `runtime/settings.py` 的 `_serialize_runtime_config` 中加入序列化的扁平条目；否则 `set_config` RPC 会因不在白名单中被拒绝。
- `log_level` 在 CLI 侧 `.upper()` 用于 logger，在运行期序列化时 `.lower()` 记录到 `live_state._runtime.config`。
- 宿主工具的 `validate_bundled_host_tools` 依赖 `binaries/windows/x64/manifest.runtime.json` 中的 SHA-256 校验来验证打包产物完整性，属于“安装完整性配置”的配套机制。
- 调用内部 `rd.*` 操作时，可选参数缺失可通过 `rdc_tool/operation_arguments.py::omit_none()` 剔除 None 键，避免下游操作因显式传入 `None` 触发校验失败；`cli.py` 的 `_cmd_diff_image` / `_cmd_assert_image` 即以该函数处理缺失 `output_path`。此机制属于参数准备而非环境变量配置，不影响 `RdcToolConfig` 的字段集合。

## 被测试强制执行的规则

1. `tests/test_configuration_doc.py` 断言：**每一个代码或脚本中出现的 `RDC_TOOL_*` 环境变量名都必须在 `docs/configuration.md` 中被文档化**，否则会失败。
2. `tests/test_runtime_config.py` 断言：调用 `rd.core.set_config` 传入不支持的键会返回 `{"ok": False}` 且错误消息中包含该键名；同时 `rd.core.get_config` 仅暴露 `{"artifact_dir", "log_level", "snapshot_retention", "runtime_limits"}` 四个顶层段。
3. `tests/test_cli_launcher.py` 检查 `bin/*.cmd` 包装器文本中不应包含字面量 `RDC_TOOL_`，避免硬编码变量名绕过集中管理。
4. `tests/test_host_tools.py` 断言未找到指定工具时会抛出带变量名的 `HostToolUnavailableError`（如匹配 `RDC_TOOL_ANDROID_ADB_PATH`）。