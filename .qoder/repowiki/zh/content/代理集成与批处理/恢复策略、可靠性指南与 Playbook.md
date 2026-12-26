# 恢复策略、可靠性指南与 Playbook

<cite>
**本文引用的文件**   
- [rdc-tool-native-agent-playbook.md](file://docs/rdc-tool-native-agent-playbook.md)
- [agent-model.md](file://docs/agent-model.md)
- [session-model.md](file://docs/session-model.md)
- [public-contract.md](file://docs/public-contract.md)
- [troubleshooting.md](file://docs/troubleshooting.md)
- [session_recovery.py](file://rdc_tool/runtime/session_recovery.py)
- [timeout_policy.py](file://rdc_tool/timeout_policy.py)
</cite>

## 目录
1. [定位与适用范围](#定位与适用范围)
2. [自动化恢复总览](#自动化恢复总览)
3. [Playbook：可执行恢复流程](#playbook可执行恢复流程)
4. [会话恢复语义](#会话恢复语义)
5. [进程回收与所有权重隔离](#进程回收与所有权重隔离)
6. [远程 Android 回放特定恢复](#远程-android-回放特定恢复)
7. [取消机制与最终手段](#取消机制与最终手段)
8. [可观测性与离线分析](#可观测性与离线分析)
9. [重试边界：可重试与上报人类](#重试边界可重试与上报人类)
10. [架构视图](#架构视图)
11. [附录：错误码速查](#附录错误码速查)

## 定位与适用范围
本文档面向 Agent 或自动化框架，目标是让自动化系统能够理解并实现以下目标：当 daemon、worker、远程 Android 回放或渲染驱动出现异常时，自动诊断、隔离失败状态、尝试可恢复操作，并最终把不可恢复的错误交给人类。

Playbook 是实际执行的 SOP；其余章节解释“为什么必须这样恢复”。本文件不记录完整 API 参数签名，而是给出调用序列、决策分支和证据采集点；精确参数、返回值结构与工具发现留给 tool 参考与 Catalog 定义。

本节不需要直接引用具体源文件。

## 自动化恢复总览
Agent 的可靠性不能依赖“无限重试”，而应依靠四层保护：
1. **有界探测**：用 `doctor`、`context status`、VFS 摘要和 `tools describe` 判断当前状态，避免盲目重建。
2. **会话状态机**：按 `recovered / degraded / deferred / requires_restart` 等恢复语义编排，而不是凭 session ID 相等推断连续性。
3. **进程身份验证**：使用 `(pid, start_generation)` 判定守护进程是否被系统回收，拒绝 PID 复用后的自动恢复。
4. **明确终止路径**：用预算、cancel receipt、栈转储与进程树终止保证恢复流程不会被原生卡死占用。

```mermaid
flowchart TD
    Start["收到任务"] --> Doctor["运行 doctor<br/>检测安装、工具、Android helper"]
    Doctor --> Context["只读查询 context status"]
    Context --> HasContext{"所选上下文有活动会话？"}
    HasContext -->|否| OpenCapture["打开 capture<br/>选择 session-id"]
    HasContext -->|是| ValidateState["校验恢复状态"]
    ValidateState --> Recovered{"recovered 且回放活跃？"}
    Recovered -->|是| DoWork["执行事件/frame/资源/导出"]
    Recovered -->|否| Decide["按错误类别决定是否重试或上报"]
    DoWork --> CancelCheck{"被 cancel 或无进展？"}
    CancelCheck -->|是| Terminate["发出 cancel receipt<br/>确认 worker 结局"]
    CancelCheck -->|否| Complete["保存证据并结束"]
    Decide --> Retry{"短周期内可重试？"}
    Retry -->|是| Backoff["退避后重新探测 context"]
    Retry -->|否| Escalate["收集 rejection proof 并上报人类"]
    Terminate --> Clean["清理自身拥有资源"]
    Clean --> End["结束自动化循环"]
    Backlock["连接远端失败"] --> Reset["断开远端句柄<br/>重建连接"]
    RestartWorker["worker_stuck/lost/unavailable"] --> Reopen["关闭并重启回放"]
    OpenCapture --> ValidateState
```

本节为概念流程，没有对应单一代码文件，因此不附“图表来源”。

**小节来源**
- [rdc-tool-native-agent-playbook.md:1-65](file://docs/rdc-tool-native-agent-playbook.md#L1-L65)
- [agent-model.md:1-32](file://docs/agent-model.md#L1-L32)

## Playbook：可执行恢复流程
### 第一阶段：诊断与环境就绪
1. 首次运行或在环境变化后运行 `rdc-tool --json doctor`，保留结果中的工具根、主机目标、RenderDoc 绑定、Android helper、catalog fingerprint 等信息。
2. 对需要跨命令共享状态的请求，始终传入同一 `--daemon-context <id>`。
3. 在任意非简单任务前运行 `rdc-tool context status --json`，检查：
   - 当前 `session_locator`；
   - daemon 与 worker 的 `pid` 及 `start_generation`；
   - 各 session 的 `requires_restart` 和 `worker_exit`；
   - 最近的 `worker_lifecycle`；
   - active_operation 中最后的 `native_call` 与进度时间戳。
4. 若 context 状态无法读取但仍有残留，不要自行删除文件；先按所有权流程处理 owner。

**小节来源**
- [rdc-tool-native-agent-playbook.md:14-38](file://docs/rdc-tool-native-agent-playbook.md#L14-L38)
- [agent-model.md:7-23](file://docs/agent-model.md#L7-L23)
- [public-contract.md:77-102](file://docs/public-contract.md#L77-L102)

### 第二阶段：检测本地 replay 支持
1. 如果目标是未知 capture，先用 VFS 摘要或 `vfs ls --path /` 确认目标存在，不要宽范围扫描 `/resources`、`/textures`、`/buffers`。
2. 调用 `capture open` 打开文件，再调用 `rd.capture.open_replay`。
3. 若返回 `local_replay_unsupported`（category 通常为 capability）：
   - 从 details 取得 `capture_api`、`host_target`、`recovery_hint`；
   - 不再继续本地回放；
   - 改为换支持该 API 的主机，或经 `rd.remote.connect` + `options.remote_id` 进行远端回放。

**小节来源**
- [rdc-tool-native-agent-playbook.md:40-54](file://docs/rdc-tool-native-agent-playbook.md#L40-L54)
- [public-contract.md:105-114](file://docs/public-contract.md#L105-L114)

### 第三阶段：探测 remote 与打开捕获
远端路径应先建立连接并确认句柄可用：
1. `rd.remote.connect`，保留返回的 `options.remote_id`。
2. `rd.remote.ping` 或直接进入后续 `rd.capture.open_file`、`rd.capture.open_replay`。
3. `rd.capture.open_replay` 使用 `rd.capture.open_file` 返回的 `capture_file_id` 与 `options.remote_id`，防止回退到本地。
4. 完成后用 `context status --json` 确认 context、backend_type、remote metadata、active_event_id 等已更新。

**小节来源**
- [rdc-tool-native-agent-playbook.md:112-130](file://docs/rdc-tool-native-agent-playbook.md#L112-L130)

### 第四阶段：切换 event/frame 与可视化
1. 通过 `event list`、VFS `/draws` 树或 `event show` 定位可疑事件。
2. 使用显式 event ID 调用管线、像素、shader、texture 等操作。
3. 如需窗口预览，可在 Windows 上使用 `session preview on`；其他主机应预期 `preview_unsupported_platform`，改用 `export screenshot` 或 `rd.session.observe`。
4. 视觉相关结果务必保留事件 ID、capture identity、frame 和 source/target 信息。

**小节来源**
- [rdc-tool-native-agent-playbook.md:66-93](file://docs/rdc-tool-native-agent-playbook.md#L66-L93)
- [session-model.md:146-165](file://docs/session-model.md#L146-L165)
- [public-contract.md:114-121](file://docs/public-contract.md#L114-L121)

### 第五阶段：读取资源、导出或结束
1. 小批量导航优先使用列表与投影；需要具体内容时才用 JSON。
2. texture/buffer/descriptor-store 等资源访问优先基于结构化清单和已发现的 resource ID。
3. 导出 PNG、OBJ、mesh、纹理数据等持久 artifact 时，写入约定的中间目录，并由宿主负责清理。
4. 完成调查后将结论与证据分组，包括命令、canonical JSON、artifact 路径与 capture 指纹。

**小节来源**
- [rdc-tool-native-agent-playbook.md:23-38](file://docs/rdc-tool-native-agent-playbook.md#L23-L38)
- [rdc-tool-native-agent-playbook.md:94-109](file://docs/rdc-tool-native-agent-playbook.md#L94-L109)
- [rdc-tool-native-agent-playbook.md:131-174](file://docs/rdc-tool-native-agent-playbook.md#L131-L174)

### 第六阶段：会话过期或损坏时的恢复
1. 运行 `context status --json`。
2. 尝试规范恢复路径：`close_replay` → `context clear`。
3. 若返回 `stale_session_requires_restart`，对该 daemon context 停止 daemon 并重新获取上下文。
4. 之后重新打开 capture 或传入正确 `--session-id`。

**小节来源**
- [rdc-tool-native-agent-playbook.md:56-73](file://docs/rdc-tool-native-agent-playbook.md#L56-L73)
- [session-model.md:26-43](file://docs/session-model.md#L26-L43)

## 会话恢复语义
会话模型提供稳定的恢复语义，Automation 应把这些语义作为状态机节点，而不是仅根据 error code 猜测行为。

| 语义 | 含义 | 自动化动作 |
|---|---|---|
| `recovered` | 恢复成功，session 处于活跃状态 | 继续操作；不要假定它能抵抗下一次 worker 或原生故障 |
| `degraded` | 某个回放或远端资源未能成功恢复 | 不应签发该 session 的成功证据；必要时重新打开捕获或重连远端 |
| `deferred` | 远端回放在当前自动恢复范围内被延后 | 只在发生需要 live 远端操作时再次恢复该 session |
| `requires_restart` | 上一 worker 丢失、fatal 或回放控制器不可用 | 必须由上层编排显式关闭并重开回放 |
| `missing` | 记录的 capture 文件缺失或手柄恢复失败 | 跳过该 capture，不要凭空重建回放 |
| `remote_handle_consumed` | 远端句柄已被 `open_replay` 消费 | 不得复用；须重新连接并获得新的句柄 |
| `local_replay_unsupported` | 本机 RenderDoc 不支持该 capture 的图形 API | 切换到能回放该 API 的主机或走远端路径 |
| `preview_unsupported_platform` | 当前平台不提供原生 preview 窗口 | 改用 `export screenshot` 或 `rd.session.observe` |

恢复扫描会在启动或进入 hydrated context 时执行：
- 超出每 context 会话上限的会话被标记为 `degraded`；
- 未恢复的远端会话默认标记为 `deferred`；
- 单个会话恢复失败会记录 `last_error`，并把该 session 标记为 `degraded`；
- 全部 recovered 时 recovery status 可达 `ready`，否则保持 `degraded`。

```mermaid
flowchart TD
    Entry["加载持久化会话"] --> Type{"后端类型"}
    Type --> Local["本地回放"]
    Type --> Remote["远端回放"]
    Local --> Health["健康检查与抓取索引"]
    Remote --> Bootstrap["恢复远端连接与 bootstrap"]
    Health --> Success{"创建与打开回放成功？"}
    Bootstrap --> Connect{"远端连接恢复成功？"}
    Success -->|是| Active["设置为 active/recovered"]
    Success -->|否| Degraded["state=degraded<br/>is_live=false<br/>attempt_count+1"]
    Connect --> CreateSession["注册远端句柄并创建会话"]
    CreateSession --> Active
    Degraded --> Observe["记录 last_error 与 recovery 状态"]
```

**图表来源**
- [session_recovery.py:200-350](file://rdc_tool/runtime/session_recovery.py#L200-L350)
- [session_recovery.py:350-506](file://rdc_tool/runtime/session_recovery.py#L350-L506)

**小节来源**
- [session-model.md:13-43](file://docs/session-model.md#L13-L43)
- [session_recovery.py:200-350](file://rdc_tool/runtime/session_recovery.py#L200-L350)
- [session_recovery.py:350-506](file://rdc_tool/runtime/session_recovery.py#L350-L506)

## 进程回收与所有权重隔离
### 如何使用 `(pid, start_generation)` 判断守护进程
每个进程的 `pid` 可能与之前进程复用，因此必须同时比较 OS 进程诞生标识 `start_generation`：
- PID 不同或 `start_generation` 变更 ⇒ 新进程；
- PID 相同但 `start_generation` 变更 ⇒ 旧进程退出后被系统回收，PID 复用；
- 无法读取身份 ⇒ 视为 unknown/unavailable，既不能证明已退出，也不能授权自动终止或替换；
- CLI discovery、version、doctor 不执行 worker 操作，不能作为 worker 连续性的依据；
- 真正的 daemon 子进程才报告自己和父 daemon 的 PID 以及 `start_generation`。

**小节来源**
- [public-contract.md:61-75](file://docs/public-contract.md#L61-L75)

### Daemon pid 与 Worker pid
- `context status` 是当前最安全的入口：它不会启动 daemon 或 worker，却能输出 daemon、worker、active_operation、排队请求、session recovery 状态和 `worker_lifecycle`。
- 若 worker 丢失、卡住或被替换，下一个操作可能触发新 worker，但**不会自动恢复回放**；所属会话会被保留为 `requires_restart`，直到由上层显式关闭和重开。
- `worker_stuck`、`worker_lost`、`worker_request_failed`、`worker_unavailable` 都意味着结果未知，daemon 从不重新提交请求。

**小节来源**
- [session-model.md:54-110](file://docs/session-model.md#L54-L110)
- [public-contract.md:105-154](file://docs/public-contract.md#L105-L154)

### `daemon_owner_unavailable` 的处理
`daemon_owner_unavailable` 表示不能确认 daemon 的所有权：
- owner 锁仍被持有，但状态文件缺失或无效；
- 存活的 owner status 探测失败；
- 状态发布期间 owner 身份变化；
- 启动失败后无法确认进程退出。

此时不能自动停止现有 owner、清除 context 或替换回放。正确做法是：
1. 保留现有 owner、state_path 和 reason；
2. 诊断 daemon endpoint、owner lock、IPC key 文件是否一致；
3. 如果确实要替换，必须先显式 `clear_context` 并 `daemon stop`，确认记录的 worker 已退出；
4. 只有在 owner 资源完全释放后才能启动新的 daemon。

**小节来源**
- [session-model.md:45-54](file://docs/session-model.md#L45-L54)
- [public-contract.md:92-104](file://docs/public-contract.md#L92-L104)
- [troubleshooting.md:62-73](file://docs/troubleshooting.md#L62-L73)

### 为什么 Agent 应指定 `--owner-pid`
Agent 在共享主机上使用时，必须在启动自己的 daemon 时传入 `--owner-pid`，并在自身进程终止后期望 daemon 清理自己创建的上下文和进程：
- owner 拥有该 context 的排他锁、IPC key、endpoint、worker、capture、replay 和 preview；
- 宿主进程崩溃后，操作系统会释放锁；
- 下一个 agent 不能用同一个 `--daemon-context` 直接抢占，否则会收到 `daemon_owner_unavailable`；
- `context clear` 可释放回放、preview、remote 与快照状态，但不强制终止 owner；`daemon stop` 要求无未释放资源。
- 人类用户与自动化可以共享同一机器，但不是互相 kill 的关系。Owner 只管理自己持有的生命周期。

```mermaid
sequenceDiagram
    participant Host as "主机/调度器"
    participant Owner as "Agent 所有者进程(--owner-pid)"
    participant Daemon as "Daemon(owner锁+IPC)"
    participant Worker as "Replay worker"
    
    Host->>Owner: 启动 rdc-tool 并传递 owner-pid
    Owner->>Daemon: 启动并分配 context owner
    Owner->>Worker: 调度回放请求
    Owner->>Daemon: daemon stop
    Daemon-->>Host: 确认 worker 与 context 已释放
    Note over Daemon,Worker: 若 Owner 崩溃，锁由 OS 释放<br/>不能直接抢占 owner
```

**图表来源**
- [session-model.md:43-54](file://docs/session-model.md#L43-L54)
- [session-model.md:54-90](file://docs/session-model.md#L54-L90)
- [public-contract.md:92-104](file://docs/public-contract.md#L92-L104)

**小节来源**
- [session-model.md:43-90](file://docs/session-model.md#L43-L90)

## 远程 Android 回放特定恢复
Android 远端链路比本地回放多出一个 bootstrap、forward、socket 和设备状态层。

### 阶段与常见失败
| 阶段 | 典型问题 | 自动处理方式 |
|---|---|---|
| 设备枚举与状态 | `adb_server_start_failed`、ADB 返回无效响应、offline/unauthorized/bootloader | 不进行 helper 准备；保留 ADB 原始错误细节，不解析文案自动切换设备 |
| helper 安装/准备 | 未决安装、端口占用、服务重复 | 等待或拒绝根据进程名杀死用户进程；由宿主协调已安装辅助程序 |
| forward/socket | abstract socket 不存在、socket 含糊、renderdoccmd 连接超时 | 区分 ADB 查询失败、socket 状态与原生 busy；修正网络/端口后重试 |
| 握手/连接 | 协议不兼容、helper 版本不匹配 | 不降级；使用配套运行时组件 |
| `open_replay` | 句柄被消费、远端忙、设备断连 | 新建连接并重建句柄，不复用旧 `remote_id` |
| 读回 | SaveTexture 返回 `DataNotAvailable`、空闲超时导致 server 关闭连接 | 将之视为读回失败，保留事件与 EID，不谎报成功 |

**小节来源**
- [troubleshooting.md:86-141](file://docs/troubleshooting.md#L86-L141)
- [session_model:86-110](file://docs/session-model.md#L86-L110)

### bootstrap 失败的重试策略
bootstrap 在同一连接预算和取消范围内执行：
1. 先确认 ADB server 就绪；
2. 只查询所需设备；
3. 已有明确 serial 时只做该设备的 get-state；
4. 准备好 helper、forward 并进行握手；
5. 成功后才进入 `rd.capture.open_file` → `rd.capture.open_replay`；
6. 失败时返回结构化失败阶段，不应无限重试；应由上层控制最大次数、退避间隔和总时限。

**小节来源**
- [troubleshooting.md:106-121](file://docs/troubleshooting.md#L106-L121)
- [public-contract.md:92-104](file://docs/public-contract.md#L92-L104)

### `renderdoccmd` 连接超时与 abstract socket
- `renderdoccmd` 通常由 connect 启动，不需要用户手动清空进程。
- 设备列表非空不等于服务就绪。
- socket 存在时优先使用已暴露 socket；抽象 socket 不可用或含糊时应报告结构化原因，而不是静默绕过。
- 复用兼容的用户服务不代表获得其停止、重装或改配置的权限；busy 状态下不抢占。

**小节来源**
- [troubleshooting.md:121-141](file://docs/troubleshooting.md#L121-L141)

### `remote_handle_consumed` 与 `remote_id reuse`
- `remote_handle_consumed` 表示远端句柄已被 `rd.capture.open_replay` 消费，所有权转入 session。
- 不能再将该句柄当作空闲连接复用；必须重新 connect 并获取新句柄。
- `_restore_remote_handle_from_session_record` 会从持久化元数据恢复 transport、endpoint、device_serial、bootstrap、origin_context_id、reuse_policy 等，但失败时会断开原远端句柄并退化该 session。

```mermaid
flowchart TD
    OldHandle["已存在的远端句柄"] --> CheckConsumed{"remote_handle_consumed？"}
    CheckConsumed -->|是| NewConnect["销毁旧句柄<br/>重新 connect"]
    CheckConsumed -->|否| UseOld["尝试复用兼容句柄"]
    NewConnect → ReopenReplay["重新 open_file/open_replay"]
    UseOld → ValidateOwnership["校验 origin_context_id 与 context_locality"]
    ValidateOwnership --> Success["恢复远端会话"]
```

**图表来源**
- [session_recovery.py:61-139](file://rdc_tool/runtime/session_recovery.py#L61-L139)
- [session_recovery.py:200-350](file://rdc_tool/runtime/session_recovery.py#L200-L350)

**小节来源**
- [rdc-tool-native-agent-playbook.md:112-130](file://docs/rdc-tool-native-agent-playbook.md#L112-L130)
- [session-model.md:36-41](file://docs/session-model.md#L36-L41)
- [session_recovery.py:61-139](file://rdc_tool/runtime/session_recovery.py#L61-L139)
- [session_recovery.py:200-350](file://rdc_tool/runtime/session_recovery.py#L200-L350)

## 取消机制与最终手段
### early cancel、no_progress budget 与 cancel receipt
- 每次 `call` 受 no-progress budget 约束，而不是外层固定进程截止时间。
- 只要还在发送 progress、heartbeat 或 native_call，就不会被判卡住。
- 调用方应设置 `--no-progress-ms`、`--request-id`、`--progress-stream`。
- 中止请求使用 `rdc-tool daemon cancel --request-id <id>`。
- 回执 outcome 可为：
  - `cancelled`：排队取消或运行中收敛；
  - `completed`：取消前已结束；
  - `terminated`：worker 被终止；
  - `not_found`：未找到最近回执。
- 不要只靠结束 CLI 进程来取消；daemon 会继续执行该请求并占用执行锁。

**小节来源**
- [agent-model.md:13-23](file://docs/agent-model.md#L13-L23)
- [public-contract.md:116-154](file://docs/public-contract.md#L116-L154)
- [troubleshooting.md:45-60](file://docs/troubleshooting.md#L45-L60)

### 长时间挂起与栈转储
- 所有阻塞的原生调用经过统一 native_calls 边界进入 replay executor；
- 每个请求布置 faulthandler，最多每秒重复布置全部线程栈；
- daemon 看门狗到期后会打印栈转储、短暂等待落盘，然后终止 worker 进程树，并以 `worker_stuck` 报告；
- worker 先行退出记为 `worker_lost`；
- worker stderr 写入有界轮转的 `worker.log`，daemon 写有界轮转的 `daemon.log`。

```mermaid
sequenceDiagram
    participant Caller as "Agent"
    participant CLI as "rdc-tool call"
    participant Daemon as "Daemon 看门狗"
    participant Worker as "Replay worker"
    
    Caller->>CLI: call rd.* --no-progress-ms --request-id
    CLI->>Daemon: 发送请求，开始接收 heartbeat/native_call
    Note over Daemon,Worker: 原生调用占位，faulthandler 定期布置栈
    alt 预算内无帧
        Daemon->>Worker: 终止进程树
        Daemon-->>CLI: worker_stuck reason=no_progress
    else cancel 后未收敛
        Daemon->>Worker: 终止进程树
        Daemon-->>CLI: worker_stuck reason=cancel_unsettled
    else worker 意外退出
        Daemon-->>CLI: worker_lost
    end
```

**图表来源**
- [session-model.md:90-110](file://docs/session-model.md#L90-L110)
- [public-contract.md:126-154](file://docs/public-contract.md#L126-L154)

**小节来源**
- [session-model.md:90-110](file://docs/session-model.md#L90-L110)
- [public-contract.md:126-154](file://docs/public-contract.md#L126-L154)
- [troubleshooting.md:45-73](file://docs/troubleshooting.md#L45-L73)

### process tree termination 的最终手段
- POSIX：daemon 在独立 session 中启动并领导进程组；结束 daemon 时结束进程组；单独结束 worker 前先暂停后代，再自上而下暂停、自下而上终止仍在同一 session 的后代；new session 子进程不视为该树一部分。
- Windows：确认身份后用进程树终止方式结束。
- 这种最终手段用于看门狗、取消卡死和异常退出情况，不是常规恢复的首选动作。

**小节来源**
- [session-model.md:54-90](file://docs/session-model.md#L54-L90)

## 可观测性与离线分析
自动化恢复必须具备可回溯性。以下字段应在日志和证据包中保留：

| 类别 | 必须记录的字段 | 用途 |
|---|---|---|
| 请求 | `request_id`、trace_id、operation、context_id | 关联一次调用的全部进度与错误 |
| 拒绝证明 | `failure_stage`、`effects_attempted`、`context_preserved` | 判断是否能安全重试，而不是副作用后重试 |
| 回放状态 | `session_id`、`capture_file_id`、`recovery.status`、`recovery.attempt_count` | 判断是否需要 restart |
| 进程身份 | daemon pid/start_generation、worker pid/start_generation | 判断系统回收与 worker 重建 |
| 工作流 | `worker_lifecycle` 条目 | 观察重启次数、退出原因和隔离影响 |
| 原生调用 | native_call name、phase、timestamp | 定位卡在哪个原生方法 |
| 进度 | stage、message、native_call、ts_ms | 证明并非“静默无进展” |
| 远端元数据 | `remote_id`、transport、endpoint、device_serial、bootstrap 摘要 | 区分连接、forward、握手和 replay |
| 资源证据 | fingerprint、file_size_bytes、event_id、resource_id | 排除文件变动和 ID 混淆 |

此外：
- 保留 rejection proof 的原始信封，即使它有 `ok=false`；
- 保留 `stack_log.path` 和 `stack_log.tail`；
- 保留 `worker_lifecycle` 最近 16 条记录；
- 保留 native_call 的最后一次名称、phase 和时间戳；
- 对于导出和 trace，保留 artifact 路径，但不要写敏感 capture、私有文件或绝对路径到公开发布产物；
- 对调试源码或二进制修改，保留 `edit_plan`、source/target/source_encoding 和失败阶段。

**小节来源**
- [public-contract.md:23-34](file://docs/public-contract.md#L23-L34)
- [public-contract.md:116-154](file://docs/public-contract.md#L116-L154)
- [rdc-tool-native-agent-playbook.md:131-174](file://docs/rdc-tool-native-agent-playbook.md#L131-L174)

## 重试边界：可重试与上报人类
#### 可短期重试
- 远端连接或 forward 临时不可达；
- renderdoccmd connection timeout 在设备或服务状态稳定后重试；
- abstract socket 临时缺失后设备/forward 恢复；
- 无活动会话时重新打开 capture 或传入 `--session-id`；
- `session_not_found` 等已知可修复的资源缺失。

重试应具备：
- 最大次数；
- 指数退避；
- 针对每类错误的不同上限；
- 明确的总预算，不应超过 catalog 的 no-progress 上限或上层作业限制；
- 每次重试后先读 `context status`，而不是盲目继续。

#### 不应自动重试，应上报人类
- `local_replay_unsupported`：主机能力不匹配，不是临时故障。
- `daemon_owner_unavailable`：需要先确认可信 owner、进程、锁和 IPC 状态；自动化只能诊断与协调，不应直接 kill。
- `requires_restart` 且 cleanup 失败：回放已隔离，需要人工检查 stale resources、replacement 和远端句柄。
- `remote_handle_consumed` 且无法重建连接：远端连接、device、helper 或 renderdoccmd 存在复杂状态。
- worker 以 `worker_lost`、`worker_request_failed` 或 `worker_unavailable` 结束时：原生计算结果未知，不能重新提交请求。
- `replay_fatal_error`：原生回放 controller 处于不可用状态。
- device offline、unauthorized、bootloader；ABI/protocol 不匹配；ABI/helper 配套不一致。
- 任何拒绝证明中 `effects_attempted=true` 或 `context_preserved=false` 的场景。
- 多次 retry 仍未收敛、接近人类值班窗口的失败。

```mermaid
flowchart TD
    Error["收到错误"] --> Category{"错误分类"}
    Category --> Temporary["临时/网络/连接"]
    Category --> Capability["能力或不支持"]
    Category --> Unknown["unknown/worker_lost/request_failed"]
    Category --> Stale["owner/锁/会话不干净"]
    Temporary --> BoundedRetry["受限重试+退避+审计"]
    Capability --> Report["标注能力差异并上报人类"]
    Unknown --> Record["保留 stack_log、request_id、worker_lifecycle<br/>不上报后立即重试"]
    Stale --> Isolate["隔离受影响 context/sessions<br/>通知人类做可信清理"]
```

本节为通用指导，没有单一代码映射，因此不附“图表来源”。

**小节来源**
- [session-model.md:54-110](file://docs/session-model.md#L54-L110)
- [public-contract.md:92-154](file://docs/public-contract.md#L92-L154)
- [troubleshooting.md:45-85](file://docs/troubleshooting.md#L45-L85)

## 架构视图
RDC-Agent 在本项目中采用 CLI-only 集成方式；命令入口由 launcher 转发到 Python runtime，再通过 daemon 与 worker 分层执行原生 Replay、RenderDoc 和 Android 远端逻辑。

```mermaid
graph TB
    subgraph "调用方"
      Agent["自动化 Agent / Host"]
      Human["人类用户"]
    end
    
    subgraph "rdc-tool CLI"
      Launcher["launcher/bin/rdc-tool.cmd"]
      RuntimeCLI["Python runtime + dispatch"]
    end
    
    subgraph "Daemon(每个 --daemon-context)"
      DServer["daemon server"]
      DOwn["ownership / state"]
    end
    
    subgraph "Worker(唯一 replay)"
      WExec["operations/*.py"]
      RAPI["RenderDoc 原生 API"]
    end
    
    subgraph "Android 远端"
      ADB["ADB / renderdoccmd"]
      Device["Android 设备"]
    end
    
    Agent --> Launcher
    Human --> Launcher
    Launcher --> RuntimeCLI
    RuntimeCLI --> DServer
    DServer --> DOwn
    DServer --> WExec
    WExec --> RAPI
    RuntimeCLI --> ADB
    ADB --> Device
```

**图表来源**
- [session-model.md:7-12](file://docs/session-model.md#L7-L12)
- [agent-model.md:1-11](file://docs/agent-model.md#L1-L11)

## 附录：错误码速查
下表列出自动化恢复中最常遇到的错误语义。完整契约参见公共契约与故障排查文档。

| 错误/状态 | 来源语义 | 是否自动重试 | 主要恢复步骤 |
|---|---|---|---|
| `session_required` | 所选 context 无活动会话 | 不盲目重试 | 重新打开 capture 或传入 `--session-id` |
| `local_replay_unsupported` | 本机运行库不支持 capture 的 API | 否 | 换主机或远端回放 |
| `preview_unsupported_platform` | 非 Windows 或其他平台无原生 preview | 否 | 用截图或 observe |
| `remote_handle_consumed` | 远端句柄已被 consume | 不复用旧句柄 | 重新连接并重建远端句柄 |
| `daemon_owner_unavailable` | 无法确认 daemon owner | 不自动替换 | 诊断 owner/state/path/endpoint，必要时人工清理 |
| `daemon_start_lock_timeout` | 启动锁争用超时 | 有限重试 | 等现有启动完成后重试同 context |
| `state_lock_timeout` | 持久状态锁争用超时 | 有限重试 | 让并发写入完成，不删锁文件 |
| `worker_stuck` | 预算内无帧或取消后未收敛 | 不重新提交请求 | 记录栈日志，关闭并重启回放 |
| `worker_lost` | worker 在回复前退出 | 不重新提交请求 | 确认 worker exit，按需恢复回放 |
| `worker_request_failed` | 帧无效或 worker 报错 | 不重新提交请求 | 检查 worker 日志，恢复会话 |
| `worker_unavailable` | 无法启动 worker | 不重新提交请求 | 检查上下文状态与 worker 历史 |
| `operation_cancelled` | 调用方主动取消 | 不适用 | 按 outcome 决定后续清理 |
| `daemon_unresponsive` / `daemon_lost` | 心跳中断或连接断开 | 谨慎重试 | 只读 context status，确认存活身份 |
| `stale_session_requires_restart` | 过期 session 清理失败 | 不静默忽略 | 停止并重启 daemon context |
| `session_not_found` | 持久 session 记录未知 | 可恢复场景重试 | 重新打开 capture，不虚构会话 |
| `replay_fatal_error` | 原生回放控制器致命错误 | 否 | 恢复失败时隔离会话 |
| `request_id_conflict` | 同一 request_id 冲突 | 否 | 更换 request_id |
| `validation` 错误 | 前置参数校验失败 | 通常否 | 纠正调用参数后重试一次 |
| `runtime` 错误 | 运行时副作用/传输/对象状态问题 | 依具体情况 | 先判 rejection proof，再决定重试或上报 |

**小节来源**
- [public-contract.md:23-34](file://docs/public-contract.md#L23-L34)
- [public-contract.md:92-154](file://docs/public-contract.md#L92-L154)
- [session-model.md:90-110](file://docs/session-model.md#L90-L110)
- [troubleshooting.md:45-85](file://docs/troubleshooting.md#L45-L85)