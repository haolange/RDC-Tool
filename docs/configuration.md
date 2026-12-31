# 配置

## 用户配置

用户使用对应主机的自包含发布包（Windows 通过 `install.cmd` / `scripts/gpu_tool_install.ps1` 安装）。发布包自带 Python、RenderDoc 运行库和主机工具，不需要安装 Python、创建虚拟环境或运行包管理器。

安装根目录由 `gpu_tool` 包自身的位置决定，运行库位置由主机布局决定（例如 `binaries/windows/x64`、`binaries/linux/x64`），都不接受环境变量覆盖：配对的原生构建回执始终约束实际加载的文件。

| 变量 | 作用 |
|---|---|
| `GPU_TOOL_ANDROID_ADB_PATH` | 使用指定的 `adb` 可执行文件（绝对路径），替代安装包自带的 adb；路径无效时报错，不回退 |
| `GPU_TOOL_SPIRV_TOOLS_PATH` | 使用指定目录下的 `spirv-as` / `spirv-dis`（绝对路径），替代自带版本；无效时报错，不回退 |
| `GPU_TOOL_DXC_TOOLS_PATH` | Windows 上使用指定目录下的 `dxc.exe` 和 `dxcompiler.dll`（绝对路径），替代自带版本；无效时报错，不回退 |
| `ANDROID_ADB_SERVER_ADDRESS`、`ANDROID_ADB_SERVER_PORT`、`ADB_SERVER_SOCKET` | adb 标准变量，指定要连接的 adb server（仅支持 TCP） |
| `GPU_TOOL_NGFX_PATH`、`GPU_TOOL_NGFX_CAPTURE_PATH`、`GPU_TOOL_NGFX_REPLAY_PATH`、`GPU_TOOL_NGFX_MCP_PATH`、`GPU_TOOL_GPUCAPTURE_PATH`、`GPU_TOOL_GPUDEBUG_PATH`、`GPU_TOOL_METALPERFTRACE_PATH`、`GPU_TOOL_STREAMLINE_CLI_PATH` | 厂商程序的可执行文件（绝对路径）；未设置时先查 PATH，再查厂商的默认安装目录，无效时报错，不回退。`gpu-tool native` 列出每个程序当前的位置 |
| `GPU_TOOL_LOG_LEVEL` | 运行时日志级别（默认 `WARNING`/`INFO`） |
| `GPU_TOOL_CONTEXT` | [Python SDK](python-sdk.md) 的 `connect()` 未指定 context 时使用的命名空间（默认 `default`）；`gpu-tool --daemon-context <id> run` 为脚本设置它。CLI 命令本身只认 `--daemon-context` |

## 维护者配置

| 变量 | 作用 |
|---|---|
| `GPU_TOOL_INTERMEDIATE_ROOT` | 开发、测试与发布验证的运行目录根（默认 `intermediate/`）；所有运行路径（`runtime`、`artifacts`、`logs`）都从它派生，用于隔离一次任务自己的测试或 smoke |
| `GPU_TOOL_ARTIFACT_DIR` | artifact 输出目录（默认 `<intermediate>/artifacts`） |
| `GPU_TOOL_CONTEXT_ARTIFACT_TOTAL_LIMIT`、`GPU_TOOL_CONTEXT_ARTIFACT_PER_TYPE_LIMIT` | 每个 context 快照保留的 artifact 总数与单类上限 |
| `GPU_TOOL_MAX_CONTEXTS`、`GPU_TOOL_MAX_SESSIONS_PER_CONTEXT`、`GPU_TOOL_MAX_CAPTURE_FILES`、`GPU_TOOL_MAX_CAPTURE_SIZE_BYTES`、`GPU_TOOL_MAX_ESTIMATED_REPLAY_MEMORY_BYTES`、`GPU_TOOL_REPLAY_MEMORY_MULTIPLIER`、`GPU_TOOL_MAX_RECENT_OPERATIONS` | 运行时资源上限（同 `system.set_config` 的 `runtime_limits`；`set_config` 的修改保存在 context 中，对该 context 的所有 worker 生效，直到 context 被清除） |
| `GPU_TOOL_REMOTE_DEVICE_SERIAL` | Android 远端 smoke 选择的设备序列号 |
| `GPU_TOOL_SMOKE_TIMEOUT`、`GPU_TOOL_SMOKE_OPEN_TIMEOUT` | `scripts/smoke_cli.sh` 单步与 capture 打开的超时秒数（默认 120 / 600） |

`runtime_limits.max_contexts` 只统计**实时占用**：一个 context 的 daemon、worker 或 owner 进程仍存活，或当前进程持有 live replay/preview 时才占用名额。持久化的 `runtime_state_*.json` 只是恢复与列举用的命名空间，空的或已死的记录不占名额；`GPU_TOOL_INTERMEDIATE_ROOT` 隔离的是目录，不替代实时占用计算。

## 内部变量

`GPU_TOOL_CONTEXT_ID`、`GPU_TOOL_DAEMON_PID`、`GPU_TOOL_DAEMON_BIRTH` 由 daemon 在启动 worker 时设置，用于 worker 证明自己与父 daemon 的进程身份，不是配置项。

## preview 运行约束

preview 使用 `screen_cap_ratio` 限制窗口尺寸，同时保持 framebuffer 的几何比例。
