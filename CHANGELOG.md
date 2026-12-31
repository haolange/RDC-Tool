# 变更记录 `Changelog`

## 2.0.0 — 未发布

- 新增 Python SDK `gpu_tool.sdk`（[用法](docs/python-sdk.md)）：按操作定义生成的 `gpu.<namespace>.<action>`、结构化异常、进度回调、可取消的调用，以及保证还原并核验的 shader 替换实验 `gpu.experiment`。新增命令 `gpu-tool run <script.py>` 用捆绑 Python 运行脚本，新增环境变量 `GPU_TOOL_CONTEXT`。CLI、batch 与 SDK 共用 `daemon/client.py` 的同一请求路径，CLI 行为不变。
- 产品由 RDC-Tool 改名为 GPU Tool：命令 `gpu-tool`、包 `gpu_tool`、环境变量 `GPU_TOOL_*`、安装脚本 `gpu_tool_install.ps1`。不提供旧命令、旧包名或旧变量的别名。
- 操作名改为 `<领域>.<动作>`，不再带 `rd.` 前缀，旧名一律无效。归并的 namespace：`rd.replay`、`rd.diag` 并入 `capture`；`rd.macro` 并入 `pipeline`（`scan_pipeline_state` → `pipeline.scan_state`）；`rd.perf` → `metric`（`enumerate_counters`/`describe_counter`/`sample_counters` → `list`/`describe`/`sample`）；`rd.remote` → `renderdoc`；`rd.debug` 与 `rd.shader.debug_start`/`get_debug_state` → `shader_debug`（`start`/`get_state`）；`rd.core` → `system`；`rd.util` → `artifact`（`list_artifacts`/`cleanup_artifacts` → `list`/`cleanup`）。
- 操作分组由 namespace 唯一决定（`core/definitions` 的 `NAMESPACE_TITLES`），不再逐个手写。
- 重新分层：`runtime/` 目录消失，代码分为 Public、Daemon、Backend、Native Access、Host、Core 与基础层，依赖只能自上而下，由 `tests/test_runtime_layering.py` 逐模块检查；Native Access 不引用统一模型，Backend 与 Core 不启动进程也不加载动态库。
- daemon 由单个 worker 改为按 backend 登记：`renderdoc` worker 加载 RenderDoc 并持有回放，`tools` worker 不加载任何厂商库。一个 worker 退出不影响另一个。没有 RenderDoc 绑定的主机上，`tools` worker 照常工作，需要 RenderDoc 的操作返回 `backend_unavailable`（category `capability`），不启动进程。
- `context status` 与 daemon 状态的 `worker` 改为按名称的 `workers`；`worker_lifecycle` 条目增加 `worker`，worker 故障的 `details.worker` 与取消回执的 `worker_exit` 增加 `name`；worker 日志按名称分文件。
- `system.set_config` 的修改保存在 context 中，对所有 worker 生效，清除 context 时恢复默认。
- 修复本地回放在 worker 退出后无法清理：`capture.close_replay` 与 `session.clear_context` 此前总以 `session_not_found` 失败，context 和 daemon 因此无法正常关闭。现在确认原 worker 已退出后直接移除记录，退出无法确认时仍然拒绝。
- 修复同一个 worker 第二次关闭最后一个本地回放时段错误：此前每次关闭都调用 `ShutdownReplay`，而 RenderDoc 在一个进程里只支持启动和结束各一次。现在只在 worker 退出时结束。
- `artifact.diff_images` 缺少 Pillow 时的 category 为 `capability`（此前被改写为 `validation`）。
- 操作定义按 namespace 分模块存放，catalog 中的操作顺序随之按 namespace 排列；操作集合与每个定义不变，指纹改变。
- 新增整帧确定性分析：`graph.get_render_graph`、`graph.get_resource_versions`（可按 mip/slice 展开）、`graph.trace_provenance`（可从一个像素开始）、`graph.diff_captures` 与 `shader.get_fingerprint`。每条结论带 `certainty`，读取后恢复原事件。
- `event.list_passes` 重新实现：依据 API render pass、输出目标、dispatch 与传输划分，附 load/store、依赖资源与写出资源，不再逐 draw 移动回放位置。删除参数 `marker_policy`，增加 `offset`；`/passes` VFS 节点随之更新。
- `metric.*` 统一返回 `conditions` 与 `measurements`：`metric.sample` 改用 `metric_ids`（指标 id 或统一名称）并支持多次采样与预热，删除 `counter_ids` 与 `stride`；`metric.describe` 改用 `metric_id`；`metric.list` 支持按分类、来源与关键字筛选；`metric.get_event_durations` 的耗时单位由微秒改为原生的秒。
- 新增 `metric.compare`：条件不一致时拒绝比较，用置信区间与还原后的漂移判断变化是否真实。
- 新增 `device.list` 与 `device.get_capabilities`；`capture.open_replay` 的 `options` 只接受 `remote_id` 与 `device_id`，后者指定回放用的 GPU。此前文档列出的 `force_api`、`gpu_id`、`software_replay`、`enable_debug`、`replay_cache_mb` 从未实现，已删除。
- 删除 `capture.get_driver_info`：它把 API 枚举当作设备名，驱动版本恒为空。GPU 身份改由 `device.get_capabilities` 提供。`capture.open_replay` 不再返回恒为空的 `api_properties`。
- 操作定义新增 `backends`，catalog 随之公布每个操作由哪些 backend 实现。
- 依赖 fork 修复（`haolange/renderdoc@fb7885f`）：同一进程同时打开两个 Vulkan 捕获时，先打开的捕获此前读不到任何 descriptor。未包含该提交的原生库上，`graph.diff_captures` 会把 Vulkan 绑定误报为差异。
- 新增 `trace.collect`、`trace.load` 与 `trace.query`：RenderDoc、Perfetto 与 Nsight 三种来源共用一种结果结构。工作只凭 `EID:<n>` 标签对应到捕获事件。
- 新增 `nvidia.collect_gpu_trace`、`android.list_gpu_data_sources`、`android.collect_perfetto`、`arm.collect_streamline`、`arm.report_streamline`、`apple.inspect_gputrace`、`apple.collect_performance` 与 `artifact.read_table`。
- `device.list`、`device.get_capabilities`、`metric.list` 与 `metric.describe` 覆盖 Android 设备与 Mac 的 GPU；AMD 与 Intel 的硬件 counter 归入统一分类，标为 `approximate`。
- 新增主机布局 `darwin-arm64`，只启动 `tools` worker。平台层把 Linux 与 macOS 的差异分到 `_linux.py` 与 `_darwin.py`；Unix socket 文件名缩短，以适应 macOS 较长的 `TMPDIR`。
- 操作定义的 `returns_raw` 按真实回放逐个核对：补全漏写的字段，改正 `session.get_replay_events`、`resource.estimate_memory`、`texture.get_pixel_value` 等与实际不符的说明。`pipeline.get_state` 写明每个 `sections` 对应的字段。fixture 集成测试检查每次成功返回的字段都有说明。
- 原生枚举一律输出名称：primitive topology、shader `encoding`、`resource.get_usage` 的 `usage`、`capture.get_api_properties` 的 `pipeline_type` 与 `local_renderer` 此前是数字文本。`mesh.get_post_transform_data` 只保留 `topology`，删除 `topology_name`。`pipeline.get_index_buffer` 的 `format` 原本就是步长，改名 `stride` 并返回整数。
- 参数被拒时写明可用的参数：多选一的参数列出各个选项，未知参数附上该操作接受的全部名称。
- 修复 `vfs.tree` 展开 `/` 或 `/pipeline` 时以 `invalid_shader_stage` 失败：`/pipeline/shaders` 的子项路径多了一层 `shaders`。
- 新增 `scripts/probe_native_tools.py`：录下厂商工具的真实帮助与输出并脱敏。
- `check_identity` 改为全仓白名单检查：除历史记录、`.qoder/` 与 `binaries/` 外，出现旧产品名或旧操作名即失败。

## 1.3.1 — 2026-12-26

- 跨事件管线状态扫描、shader 编辑与补丁预览更新，失败时恢复入口事件；资源使用查询区分不适用与空结果。
- 更新 daemon 状态与安装布局，移除旧格式兼容路径；旧状态不符合当前格式时需按文档处理。
- 修复 RepoWiki 的编码和仓库文档链接，恢复文档检查。

## 1.2.0 — 2026-11-26

- 1.2.0 版本基线。catalog 指纹随下列契约变化更新，RDC-Agent 须配对新指纹。
- 跨事件状态扫描：`rd.macro.scan_pipeline_state` 取代 `rd.macro.find_state_change_point`。一次调用逐事件读取 `select` 的状态路径，返回满足全部 `where` 条件的事件及其值，可按 ActionFlags 过滤事件，`limit` 截断或 `max_events` 耗尽时给出 `next_start_event_id`。路径语法 `字段(.字段|[序号]|[键=值])*` 与 `rd.event.diff_pipeline_state` 一致，`[键=值]` 按元素内容选取，不再依赖只含已绑定阶段的 shader 数组下标；根字段必须是 pipeline_state 字段，所需 section 由 `PIPELINE_SECTIONS` 反查（原手写表把 viewport/scissor 拼错、额外 section 无法访问）；路径在某事件上不存在时计入 `unresolved_paths`，不再让整次调用失败。ActionFlags 过滤的校验由 `rd.event.search_actions` 与它共用。
- Shader 编辑：未指定 `source_target`／`source_encoding` 时，默认源若是 RenderDoc 的只读 SPIR-V 视图则改取原始 `SPIR-V ASM`；只读源的拒绝无论 `ops`、`diff_text` 还是 `source_text` 都返回 `shader_source_target_read_only`（不再借用后端能力错误 `shader_replace_backend_unsupported`），统一先恢复入口事件并附恢复回执，Tool 与消费者按 `failure_stage=validate_edit_plan` + `failure_reason=source_encoding_not_safely_replaceable` 识别。`rd.shader.compile` 带 `diff_text` 或 `ops` 时预览当前绑定 shader 的补丁：沿用 `edit_and_replace` 的源解析与补丁路径构建后释放、不替换，返回前后源码、diff 与构建输入制品及两份源码 hash；`entry`、`target` 不再必填。
- `rd.resource.get_usage`：shader、管线对象等 RenderDoc 不记录使用情况的资源返回 `usage_tracking: {status: not_applicable, reason}`，与“有记录但未使用”区分；返回 `total` 与 `truncated`，不再静默截断，默认上限按定义取 20000（代码此前为 10000）；`effects` 改为空，它从不移动回放。
- 执行预算：操作不再受按命名空间划分的固定时长约束（删除 `rd.debug.*` 的 60+5 秒、打开 120 秒、远端打开 200 秒、connect 200+85+5+5 秒等常量），改为“无进展”预算：进度事件或原生调用帧都会把截止时间前移，默认 300000 ms，范围 30000–3600000 ms。每个 catalog 条目发布 `execution_budget: {rule: "no_progress", default_no_progress_ms, min_no_progress_ms, max_no_progress_ms}`；`rd.remote.connect` 删除 `timeout_policy` 与 `timeout_ms` 参数，连接预算改为随 bootstrap 进度前移的同一预算。同一预算内依次触发协作截止、worker 栈转储与 daemon 看门狗。
- exec 协议与 CLI：exec 携带 `request_id`、`no_progress_ms` 与 `stream`；daemon 生成 trace id，在 exec 连接上每 2 秒发送心跳（排队时同样发送，`_exec_lock` 以 1 秒切片获取），请求流式时转发 progress 与 native_call 帧。CLI 等待 exec 不设总截止时间：daemon 的 `(pid, birth)` 已退出或连接关闭为 `daemon_lost`，心跳中断 15 秒为 `daemon_unresponsive`。`call` 新增 `--no-progress-ms`、`--request-id` 与 `--progress-stream`（帧以 NDJSON 写 stderr，stdout 仍只输出一个信封），`batch` 新增前者与 `--progress-stream`。
- 单一原生调用边界 `rdc_tool/native_calls.py`：所有执行器入口统一复制 context 变量、发送节流的 native_call 帧（名称变化必发，否则至多每 0.5 秒一帧；超过 1 秒的调用发 exit 帧），取消时先等待原生调用返回再抛出；删除各服务各自的 `_offload` 与 `asyncio.to_thread`。进度 ContextVar 移入 `rdc_tool/progress.py`。
- 看门狗与证据：worker 启用 faulthandler，每个请求在看门狗前布置栈转储（C 线程，不需要 GIL）；daemon 把 worker stderr 写入有界轮转的 `worker.log`，自身写有界轮转的 `daemon.log`（各 2×2 MiB）。无进展到期后 daemon 等待转储、终止 worker 进程树并确认退出。POSIX 上不领导进程组的 worker 改为冻结后代并由叶到根逐个确认身份后结束，自行开 session 的子进程（如 adb server）不在树内。daemon 状态保存有界的 `worker_lifecycle`（16 条），session 的 `worker_exit` 记录退出原因、trace/request id 与栈日志。
- 规范错误：worker 故障返回 `result_kind` 为操作名的 canonical 信封，错误码 `worker_stuck`（`reason`：`no_progress`/`cancel_unsettled`）、`worker_lost`、`worker_request_failed`，details 含阶段、原因、未知结果、worker 身份、退出确认、回放重启要求、栈日志、trace/request id、最后进度与预算；worker 无法启动为 `worker_unavailable`。CLI 不再把 daemon 错误压扁成 `runtime_error`。`context clear` 改受同一看门狗约束。
- 取消：`rdc-tool daemon cancel --request-id R` 与 daemon `cancel` 方法不占用执行锁；排队请求直接返回 `operation_cancelled`（`outcome: not_started`），运行中的请求经 worker 独立 stdin 线程的控制行在下一个原生调用边界停止，10 秒内未收敛则按 `cancel_unsettled` 终止 worker。回执为 `{request_id, trace_id, outcome: cancelled|completed|terminated|not_found, worker_exit?, settled_at_ms}`。调试器 continue/run_to 循环与 adb 传输轮询取消；`ContinueDebug` 的状态在原生调用内即入句柄，取消不会丢失。
- `context status` 改为只读：daemon 存活时调用不写状态、不启动 worker 的 `context_status`，否则读取状态文件并探测记录的身份，从不启动 daemon；报告 daemon/worker 身份、活动请求、排队请求、session 恢复（含 `requires_restart` 与 `worker_exit`）与 worker 生命周期。修正会话模型中“请求从不隐式拉起替代 worker”的错误表述。
- `rd.debug.run_to` 步进预算耗尽时与 `continue` 一致地成功返回 `stopped_reason: "timeout"`、当前状态、`target_pc` 与 `target_reached: false`，两者都如实报告 `effects_attempted` 与 `context_preserved`。删除 `rd.shader.debug_start` 未读取的 `timeout_ms`，以及 PixelHistory 的 20 秒假超时（`asyncio.wait_for` 包装、`PIXEL_HISTORY_TIMEOUT_S` 与相关分支）。
- Android capture 传输：push 与设备端写入改为由 `platform` 启动的 adb 客户端，按目标文件大小增长判断进度并报告 `capture_transfer_progress`；停滞或取消时结束 adb 客户端并保留恢复路径。未确认释放的设备端临时目录登记到 context，由 `context clear` 清理。
- 持久化的 context 状态不再写入 `schema_version` 标记；旧文件在下次保存时去掉该字段。
- 发行包 SBOM 的文档标识由 `rdc-tool.sbom.v1` 改为不带版本号的 `rdc-tool.sbom`（包版本仍在其 `version` 字段），发行包校验要求该标识。
- `version --json` 新增 `data.catalog`（`schema_version`、`fingerprint`、`tool_count`），与 `tools list --json` 报告的同一份 catalog 一致；RDC-Agent 据此把（版本，指纹）与其打包的 catalog 快照成对校验。发布包校验要求该字段存在。
- 修复 Linux 本地回放在打开 capture 时段错误：POSIX 加载原语此前先用 ctypes 预加载 `librenderdoc.so`，RenderDoc 的库构造函数此时还看不到 Python 绑定导出的 `renderdoc__replay__marker`，便按"被注入的捕获目标"安装钩子，随后在 `WrappedVulkan::Serialise_vkCreateSwapchainKHR` 崩溃。Linux 主机布局把原生库移到 `lib/librenderdoc.so`（Vulkan layer 清单同在 `lib/`），由绑定自带的 RUNPATH `$ORIGIN/../lib/` 作为依赖加载，POSIX 不再预加载任何库。此前记为"lavapipe 上原生回放崩溃"的阻塞即此缺陷，与驱动无关。
- 统一请求拒绝的无副作用证明：事件缺失等前置拒绝仅在未尝试原生效果且入口回放及关联状态逐项不变时返回 `validation` 与保全字段；无法证明时返回 `runtime`。事件不存在的分类由 `not_found` 改为 `validation` 或 `runtime`；仅有未尝试 shader replacement 不再证明整个回放未变。
- 新增 `rdc_tool/platform/` 平台层（host、locks、process、ipc、native、preview），每个契约一套共享逻辑加 Windows/POSIX 原语；平台包外禁止任何主机判断，由 `tests/test_platform_boundary.py` 守护。此前 HEAD 在 Linux 上无法 import。参考外部 PR #2 重新实现并署名。
- 锁：进程内 mutex 与文件锁共用一个 monotonic deadline，文件锁只做非阻塞重试；daemon 启动等待 30 秒，持久化 context 状态与 snapshot 等待 10 秒并返回声明错误 `state_lock_timeout`。Windows 不再使用约 10 秒后静默放弃的 `LK_LOCK`。
- 进程身份 `(pid, birth)` 成为唯一存活依据：PID 复用与僵尸判为已退出，不可读身份为 unknown，永不当作已退出、永不授权终止；POSIX daemon 领导独立进程组，停止时整组回收；内存不可测时报告 `null` 与原因而非固定 0。
- 安全：daemon IPC 在解码任何请求前完成 HMAC 握手（此前 Windows daemon 先 unpickle 再比对 token）；IPC key 经 stdin 交给 daemon，不再出现在 argv 与任何输出中（`daemon status`/`start`、attach、`context clear` 曾打印它）；POSIX socket 位于 0700 私有目录，state 文件为 0600；握手失败不再终止 accept 循环。
- daemon state 由 `rdc_tool/daemon/state.py` 唯一拥有，输出字段 `pipe_name` 改为 `endpoint`；删除未文档化的 `daemon start --pipe-name`、`start_daemon` 别名、`session_state*.json` 与 `context_id`/`started_at_ms` 双写双读。旧格式 state 判为无效，按恢复指引重新启动即可。
- 原生 preview 窗口成为主机能力：非 Windows 主机返回 `preview_unsupported_platform`，`rd.core.get_capabilities` 报告 `preview_window`。
- CLI 单入口：`cli/run_cli.py` 只定位安装并调用 `rdc_tool.cli.main`；删除第二套 version 载荷、私有 `--context-id` 别名、吞掉子命令 help 的拦截与非标准 envelope 的简化 doctor；shell 补全词表从 argparse 树与 catalog 派生；删除 `RDX_*` 退役守卫。
- 删除约 3.8k 行死代码（6 个模块、26 个只被它们使用的 model、`jinja2` 依赖、无读取者的配置节与环境变量、约 30 个无引用函数）；`rd.core.set_config` 只接受实际生效的键，未知键报错；`RDC_TOOL_ARTIFACT_STORE` 并入 `RDC_TOOL_ARTIFACT_DIR`；删除 S3 artifact 模式与 shader encoding 静默回退（请求的 encoding 不可用时按目标不可用报错）。
- Catalog 运行时单源：运行时、前置条件路由与 discovery 只读 `operation_definitions` 构建的不可变索引，`spec/tool_catalog.json` 仅为生成物；两个 CI job 都运行 `build_catalog --check`；doctor 报告 catalog 来源、fingerprint 与工具数。
- `requires-python >=3.14`；CI 新增 ubuntu job；LFS filter 不再作用于捆绑 Python 的 `.pyd`/`.exe` 普通 blob（此前 LFS 检出总显示 105 个文件被修改，并阻塞正式打包的干净源码检查）。
- 原生构建回执迁出 `binaries/windows/x64/manifest.runtime.json`，成为全目标共享的 `binaries/native_build.json`；`source` 新增必填 `repository` 与 `revision`（fork `haolange/renderdoc@dde8822`，已核验其两个 parent 即原记录的 base/upstream），主机输出角色改为平台中立的 `native_library`／`binding_module`。二进制未变，`receipt_sha256` 随回执内容变化。
- 回执校验改为“存在即严格、缺席仅报告”：doctor 与发布脚本按场景所需目标（默认本主机 + 两个 Android helper）判定，结果新增 `targets` 与 `missing_targets`。
- `rd.capture.open_replay` 在本地回放前检查 `LocalReplaySupport`：本主机运行库不能回放该 capture API 时返回 `local_replay_unsupported`，不再进入原生回放后才失败。
- `package_runtime` 跨平台：`--host` 组装本主机运行目录；捆绑 Python 来自 `scripts/python-runtimes.json` 钉住的官方归档（Windows NuGet 3.14.3、Linux python-build-standalone 3.14.6），依赖按哈希锁 `scripts/runtime-dependencies.lock` 安装，不再复制开发机 `.venv`；新增 `--host-tools` 输入；运行目录中无归属的文件直接拒绝。解释器路径改由主机布局声明，manifest 的 `bundled_python` 只记录来源（Windows 清单按既有回执事实补齐，二进制未变）。
- `bin/rdc-tool` 按主机选择捆绑解释器（Linux x86_64 → `binaries/linux/x64/python/bin/python3.14`，MSYS/Cygwin → Windows 解释器），未知主机与缺失解释器以退出码 2 明确拒绝；两个 launcher 清除 `PYTHONHOME`/`PYTHONPATH`、以 `python -s` 启动，不再导出任何 `RDC_TOOL_*` 变量。preview 几何 smoke 改经公开 launcher 运行，adb 只走主机工具契约，删除 PATH/SDK 搜索。
- daemon 与 worker 子进程以 `python -P -m` 启动：工作目录里同名的 `rdc_tool` 包不再遮蔽安装本身（Linux 候选真实运行发现）。
- 新增 `scripts/native_source_digest.py`，按 Git 提交内容定义回执的 `tree_sha256`；本地候选只认证并携带其回执配对的目标；新增需显式开启的 `fixture_integration` 真实回放测试（`--fixture-integration`、`--fixture-root`）；删除与 `vkcube.rdc` 字节相同的 `hello_triangle.rdc`。
- 13.5k 行的 `server_runtime.py` 按领域拆入 `rdc_tool/runtime/`：`dispatch`（执行）→ `routing`（catalog 路由、参数与前置条件、replay 健康作用域）→ `operations/<ns>.py`（每个命名空间一个 `dispatch(action, args)`）→ 服务与记录模块；删除 `server.py` 转发壳、`tool_router.py`、19 个一行 `handlers/`、`core/engine.py`、`core/operation_registry.py` 与 `replay_observation.py`（并入 `runtime/observation.py`），worker 入口移至 `rdc_tool.runtime.worker_main`。新增分层门禁：只允许 replay 服务组成环、服务层不依赖操作层、各命名空间处理的动作与 catalog 完全一致（删除了无法到达的 `remote.set_overlay_options` 分支）。
- 发布脚本按主机布局工作：包名带主机目标，`binaries/` 只带本主机运行目录、Android helper 与共享回执；校验解压时还原权限位；原生加载核验不再依赖 Windows 专属 `PATH`。删除发布门禁与包校验中的“已删除名单”（旧别名、pre-GA 标记、MCP 标记、`rdc_tool.bat` 示例、旧路径扫描）及依赖 `rg` 的双实现扫描器；catalog 与定义完全一致的检查已覆盖多余工具。
- 操作结果改为类型化的 `Success`/`Failure`：构造时一次性转成 JSON 安全数据，`dispatch` 只做类型分派，其他返回值一律为 `internal_error`；删除 `_ok`/`_err` 的 JSON 字符串往返、五种结果形状嗅探与“未知结构判成功”，操作间组合不再解析字符串。修复 `rd.util.list_artifacts` 的 `data.artifacts` 被丢弃（契约声明了该字段）；`rd.debug.evaluate_expression` 在读取变量失败时返回该失败，而不是当作空变量表。
- 仓库与文档：删除 `.qoder/`（175 个过期生成页）、空 `policy/` 与强制跟踪的 `intermediate/` 占位；全部文档改为中文叙述（术语保留英文）；RenderDoc 基线、环境变量、脚本说明与 RDC-Agent 配对各只在一处声明并由测试守护；用户文档不再写死工具总数，`docs/tool-reference.md` 改为中文生成；`docs/tool-interface-upgrade.md` 收为已删除操作的历史处置记录；`docs/tool-convergence-tasks.md` 只保留当前 Task 清单。
- Linux 原生构建不再需要修改 fork：dde8822 的 `vk_pixelhistory.cpp` 缺少 `#include <vector>`，改用 `-include vector` 编译选项补齐，源码树保持干净，Linux 产物与 Windows、Android 产物同属一个 revision；绑定通过 `Python3_EXECUTABLE` 对捆绑解释器编译。按此构建的本地候选与两个 Android helper 同源配对（doctor 三个目标均为 `verified`），配置见 `docs/release-baseline.md`。
- 修复 POSIX 上 `daemon stop` 偶发误报超时：读取正在被 init 回收的进程的 `/proc/<pid>/stat` 会在 `open` 成功后以 ESRCH 失败（立即回收的环境下约四成概率），此前被当作“身份不可读”而判为仍存活；现在 ESRCH 判为已退出，停止流程也不再在确认退出后重复探测。超时消息报告实际存活判定（`alive`/`unknown`）。

## 1.1.2 — 2026-10-29

- 修复 Windows 后台 worker 的 Android 冷启动：使用同安装 ADB 有界启动 server，显式设备按冻结 serial 查询 get-state，仅在 device 状态继续准备。
- 未指定 serial 时保留明确枚举并校验响应；空响应与未授权、离线分别失败，不静默切换设备、不增加隐藏重试。
- ADB 子进程在 Windows 使用分离进程组，继续复用连接 deadline、取消和退出回收；不改变 helper 归属、catalog 或用户数据边界。

## 1.1.1 — 2026-10-29

- Windows 安装自包含 ADB 36.0.2、所需 DLL 与 SPIRV-Tools v2026.4 汇编/反汇编程序，固定来源、哈希与许可证并写入 SBOM。
- ADB/SPIR-V 默认解析本安装；保留显式高级覆盖，无效覆盖直接失败，删除 PATH/SDK 静默搜索与无调用配置。
- doctor、runtime manifest 重生成和发行门禁验证完整工具链；未连接设备与安装损坏分别报告。
- 修复非交互 ADB 继承 stdin 导致输出丢失，连接与传输统一使用受控标准输入；不改变操作 catalog 与用户数据边界。


## 1.1.0 — 2026-10-29

- 汇总原生事件取证与远端回放能力，补齐 shader 编译、替换、设备恢复与回放证据契约。
- Shader patch 绑定精确目标 ID 与原始源码，拒绝有歧义或来源不匹配的替换。
- 同一 daemon context 启动串行化，锁竞争共用有界 deadline，避免重复启动和无限等待。
- 发行包记录清洁源码提交号、完整文件哈希及一致版本的 Python distribution metadata；升级清除上一份发行清单中已替代的程序文件。
- 修复 bash smoke 入口变量，沿用 RenderDoc 1.45 基线及同安装捆绑 Python/CLI 绑定；实际能力以 catalog 指纹和参数契约校验。

## 1.0.2 — 2026-09-23

- 将 `rd.session.*` worker 操作预算统一提高到 60 秒；CLI daemon transport 继续增加 5 秒响应缓冲，门限为 65 秒。
- 与 RDC-Agent 默认 120 秒外层 CLI 等待对齐；操作目录与 IPC/result contract 不变。
- 补充 session timeout 策略测试、故障排查说明与会话模型文档。

## 1.0.1 — 2026-09-20

- 恢复完整 Apache-2.0 LICENSE 并收入新 zip，不修改 v1.0.0 tag 或旧资产。
- 核对发行版本、CHANGELOG、manifest、SBOM、license inventory 与 checksum；包内 LICENSE 必须与当前源码逐字节一致。
- 打包使用独立暂存目录，成功或失败均释放；Agent 可直接选择解压目录。
- 发行验证使用隔离运行目录，成功、失败或取消时先释放 context 再停止自有 daemon；清理失败使门禁失败并保留恢复信息，不吞掉占用错误。

## 1.0.0

### Breaking

- Breaking: 产品和公共命令统一为 `rdc-tool`，旧 `rdx` / `rdx-tools` 入口不提供转发或兼容别名。嵌入宿主绑定同安装捆绑 Python 与 `cli/run_cli.py`。

### 首个 GA baseline

- 发布口径锁定为 1.0.0 首个 GA baseline；pre-GA 的 owner/lease/baton/handoff 与 runtime materialization 实验不进入 1.0 公共契约。
- 收敛 CLI context 模型：`--daemon-context` 仅表示隔离 runtime namespace，不承载业务编排或任务交接语义。
- 移除 worker runtime materialization/cache 设计，worker 直接使用 packaged runtime binaries 与 `pymodules`。
- 明确 `rd.remote.connect` 的 direct RenderDoc 与 Android adb bootstrap 参数契约。
- 加固 release package 验证：发布包必须与当前 release source tree manifest 一致，且不得携带 pre-GA runtime cache / owner-handoff surface。
- 新增持久化 `context/session` state，支持本地 `.rdc` warm resume、多 session `current_session_id` 选择、trace-linked operation history、runtime metrics 与 bounded event-tree pagination。
- 新增 `rd.session.list_sessions`、`rd.session.select_session`、`rd.session.resume`、`rd.core.get_operation_history`、`rd.core.get_runtime_metrics`、`rd.core.list_tools`、`rd.core.search_tools` 与 `rd.core.get_tool_graph`。
- 新增只读 `rd.vfs.*` tools，以及配套的 CLI `vfs` commands，用于在 draws、passes、resources、pipeline、context 与 artifacts 上执行 JSON-first 导航。
- 修复 `scripts/release_gate.py`，使 `rg` fallback 能区分 literal/path scan 与 regex scan，并避免在无效 regex assembly 时崩溃。
- 新增 `pyproject.toml`，让依赖、pytest markers 与本地开发 entrypoints 可复现，同时不改变 repo-first runtime model。
- 新增聚焦 VFS 的 tests 与 release-gate regression coverage。
- 新增 stable/GA CLI surface：`--version`、`version --json`、`completion powershell|bash|zsh|fish`、自包含 Windows x64 release package、安装生命周期脚本、package verification 与 1.x 兼容承诺文档。
