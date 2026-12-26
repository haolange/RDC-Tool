# APK 身份与安装状态管理

<cite>
**本文引用的文件列表**
- [android_apk_identity.py](file://rdc_tool/android_apk_identity.py)
- [android_install_state.py](file://rdc_tool/android_install_state.py)
- [remote_bootstrap.py](file://rdc_tool/remote_bootstrap.py)
- [test_remote_bootstrap.py](file://tests/test_remote_bootstrap.py)
- [test_android_install_state.py](file://tests/test_android_install_state.py)
- [test_android_helper_repair.py](file://tests/test_android_helper_repair.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构与边界](#项目结构与边界)
3. [APK 身份组成与作用](#apk-身份组成与作用)
4. [Android 安装状态的解析来源](#android-安装状态的解析来源)
5. [install vs repair 的决策逻辑](#install-vs-repair-的决策逻辑)
6. [安装失败的语义分类](#安装失败的语义分类)
7. [与远程引导和端口转发的集成](#与远程引导和端口转发的集成)
8. [面向维护者的设计边界](#面向维护者的设计边界)
9. [Agent 实用规则](#agent-实用规则)
10. [依赖关系分析](#依赖关系分析)
11. [故障排查指南](#故障排查指南)
12. [结论](#结论)

## 简介
本文围绕 Android RenderDoc 调试工具的辅助进程（通常称为 “RenderDocCmd” APK）的身份校验、安装前置检查、修复流程，以及它们如何影响远程端口转发和后续调试连接。核心实现位于两个独立模块：
- `rdc_tool/android_apk_identity.py`：仅从本地构建好的 APK 二进制中读取包名、版本号、SHA-256，不启动任何外部工具。
- `rdc_tool/android_install_state.py`：将 `dumpsys package installs` 输出严格解析为待确认安装会话集合。
- `rdc_tool/remote_bootstrap.py`：串联 ADB、包管理器、端口转发、活动启动，并把安装失败归一化为带诊断的结构化错误。

本文件的目标不是复述每个函数，而是把“APK 身份 — 安装状态 — 安装或修复 — 远程端口转发”这条链路讲清楚，同时明确哪些操作可以自动执行、哪些必须交给用户或 Agent。

## 项目结构与边界
```mermaid
flowchart TD
    APK["本地 RenderDoc APK"] --> Identity["读取 APK 身份<br/>包名/版本号/SHA-256"]
    Identity --> Bootstrap["Android 远程引导器"]
    Device["已连接 Android 设备"] --> PM["Android 包管理器"]
    PM --> State["活跃安装会话解析"]
    State --> Bootstrap
    Bootstrap --> Port["端口转发与远程服务发现"]
    Bootstrap --> Result["安装结果与诊断细节"]
```

**图表来源**
- [android_apk_identity.py:17-77](file://rdc_tool/android_apk_identity.py#L17-L77)
- [android_install_state.py:10-50](file://rdc_tool/android_install_state.py#L10-L50)
- [remote_bootstrap.py:407-440](file://rdc_tool/remote_bootstrap.py#L407-L440)
- [remote_bootstrap.py:1206-1226](file://ndc_tool/remote_bootstrap.py#L1206-L1226)

**本节来源**
- [remote_bootstrap.py:1-45](file://rdc_tool/remote_bootstrap.py#L1-L45)
- [remote_bootstrap.py:511-521](file://rdc_tool/remote_bootstrap.py#L511-L521)

## APK 身份组成与作用
### 字段含义
| 字段 | 数据来源 | 作用 |
|---|---|---|
| `package_name` | `AndroidManifest.xml` 中 `manifest` 属性的 `package` | 决定选择哪个架构对应的 RenderDocCmd 包；参与运行时快照与自动替换范围限定 |
| `version_code` | `AndroidManifest.xml` 中 `manifest.versionCode` | 本地期望版本的主要比较依据；用于决定是否更新或降级 |
| `version_name` | `AndroidManifest.xml` 中可选的 `versionName` | 不参与自动策略；实际运行版本由 Native 协商决定 |
| `apk_sha256` | 对输入 APK 计算 SHA-256 | 唯一标识本次被安装的文件；出现在设备动作、重试收据和诊断中 |

### 解析过程
`read_apk_identity` 直接打开 APK ZIP，定位 `AndroidManifest.xml`，只接受满足以下条件的二进制 XML：
1. 头信息标记为 canonical binary XML。
2. 字符串池合法且长度在限制内。
3. manifest 属性块存在并含有 `package` 和整型 `versionCode`。
4. 整个 APK 先进行 SHA-256 摘要。

任何非法头部、无效字符串索引、缺失必需字段或非 canonical 结构都会抛出本地值错误，并由上层统一转换为 `android_apk_invalid` 或 `android_apk_missing` 等可诊断错误。

```mermaid
flowchart TD
    Start["开始：读取 APK"] --> Digest["计算 APK SHA-256"]
    Digest --> Zip["打开 ZIP 并读取 AndroidManifest.xml"]
    Zip --> CheckSize{"清单是否超过大小限制"}
    CheckSize -->|是| ErrorSize["拒绝清单过大"]
    CheckSize -->|否| ParseXML["解析二进制 XML 与字符串池"]
    ParseXML --> Validate{"是否为标准 Manifest"}
    Validate -->|否| ErrorFormat["报告非标准或截断清单"]
    Validate --> Extract["提取 package 与 versionCode"]
    Extract --> Result["返回包名、版本号、SHA-256"]
    ErrorSize --> End["结束：失败"]
    ErrorFormat --> End
    Result --> End
```

**图表来源**
- [android_apk_identity.py:17-77](file://rdc_tool/android_apk_identity.py#L17-L77)

### 对安装与校验的影响
- **包名匹配失败**：即使 APK 签名完整，也会被当作本地工件与所选设备包不一致而直接拒绝。
- **版本代码缺失**：无法进行更新/降级判断，属于非法身份。
- **SHA-256**：不会用于 Android 签名校验本身，但作为本次安装的“证据指纹”，帮助上游记录是哪个 APK 触发了问题。

**本节来源**
- [android_apk_identity.py:17-77](file://rdc_tool/android_apk_identity.py#L17-L77)
- [remote_bootstrap.py:329-339](file://rdc_tool/remote_bootstrap.py#L329-L339)
- [test_android_helper_repair.py:1-40](file://tests/test_android_helper_repair.py#L1-L40)

## Android 安装状态的解析来源
### 数据源：`dumpsys package installs`
Android 端当前活跃的安装会话通过该命令暴露。`parse_active_install_session` 并不关心具体 APK 内容，它只关注：
- 输出是否以正确标题行开头。
- 是否能切分出 `Active Session <id>` 块。
- 每个会话是否恰好有一个 `appPackageName`。
- 生命周期标志：`mDestroyed`、`mSessionApplied`、`mSessionFailed`、`mFinalStatus`。
- `mCommitted`、`mSealed`、`mStageDirInUse` 等阶段状态。

### 会话归属判定
一个会话被视作与当前安装相关，当且仅当其包名为空或等于目标 helper 包名。否则视为其他应用的无关状态，不应阻塞当前流程。

### 终态清理条件
并非所有 `mDestroyed=true` 都是安全释放：如果安装仍持有 stage 目录，则说明尚未真正完成资源清理。只有存在实际终态结果（已应用、已失败或非零 final status），并且 stage 目录不再被使用时，才认为会话可跳过。

```mermaid
stateDiagram-v2
    [*] --> Unknown : "输入不含预期标题"
    Unknown --> Parsing : "存在 Active Session"
    Parsing --> Blocked : "会话关联 null 或目标包"
    Parsing --> Clear : "无相关会话"
    Blocked --> Waiting : "等待安装预算耗尽"
    Clear --> Decision : "继续预检或安装"
    Blocked --> Terminal : "观察到终态且释放完成"
    Terminal --> Clear
    Waiting --> Timeout : "取消或超时"
```

**图表来源**
- [android_install_state.py:10-50](file://rdc_tool/android_install_state.py#L10-L50)
- [remote_bootstrap.py:269-286](file://ndc_tool/remote_bootstrap.py#L269-L286)
- [test_android_install_state.py:1-200](file://tests/test_android_install_state.py#L1-L200)

**本节来源**
- [android_install_state.py:10-50](file://rdc_tool/android_install_state.py#L10-L50)
- [remote_bootstrap.py:269-286](file://rdc_tool/remote_bootstrap.py#L269-L286)
- [test_android_install_state.py:1-200](file://tests/test_android_install_state.py#L1-L200)

## install vs repair 的决策逻辑
整体策略是：**最小扰动**。默认优先复用设备上已存在的包，并在必要时只尝试一次升级或降级；真正的自动卸载+重装只在明确需要时触发。

### 已有包时的分支
1. **未要求期望版本**：直接保留现有安装，不调用包管理器修改。
2. **已安装版本未知或与期望相同**：把版本判断权交给后续 Native 握手。
3. **已安装版本存在但不匹配**：
   - 先获取运行中和已安装进程的快照。
   - 验证目标包确实在本机设备上可识别。
   - 再次调用 `_install_android_helper`，传入 `update=True` 与可能的 `downgrade=True`。

### 缺包时的分支
直接走常规安装流程，并设置安装原因 `missing_helper`。

### 签名冲突或不可变更新的分支
测试覆盖两种典型情况：
- `INSTALL_FAILED_UPDATE_INCOMPATIBLE`：通常由签名变更引起。
- `INSTALL_FAILED_VERSION_DOWNGRADE`：当前高于期望版本时，需使用 `-d`。

在这些情况下，上层会先尝试卸载旧包，再重新安装；若卸载后仍有活跃安装会话，会拒绝删除并回退为“未确认安装”。

```mermaid
flowchart TD
    Start["探测已安装包"] --> HasPackage{"是否存在目标包"}
    HasPackage -->|否| Install["普通安装"]
    HasPackage -->|是| NeedVersion{"是否指定期望版本"}
    NeedVersion -->|否| Keep["保留现有安装"]
    NeedVersion -->|是| Snapshot["抓取已安装与运行中身份"]
    Snapshot --> Match{"版本是否需要同步"}
    Match -->|否| Keep
    Match -->|是| Repair["尝试 update/dow ndage 安装"]
    Repair --> Incompatible{"是否更新不兼容或降级拒绝"}
    Incompatible -->|是| Uninstall["按诊断卸载旧包"]
    Uninstall --> Reinstall["重新安装"]
    Incompatible -->|否| Success["安装结果进入确认流程"]
```

**图表来源**
- [remote_bootstrap.py:407-440](file://ndc_tool/remote_bootstrap.py#L407-L440)
- [remote_bootstrap.py:342-404](file://ndc_tool/remote_bootstrap.py#L342-L404)
- [test_android_helper_repair.py:100-150](file://tests/test_android_helper_repair.py#L100-L150)

**本节来源**
- [remote_bootstrap.py:407-440](file://rdc_tool/remote_bootstrap.py#L407-L440)
- [remote_bootstrap.py:342-404](file://rdc_tool/remote_bootstrap.py#L342-L404)
- [test_android_helper_repair.py:100-150](file://tests/test_android_helper_repair.py#L100-L150)

## 安装失败的语义分类
### 推荐错误类别
| 类别 | 触发条件 | 含义 | 后续建议 |
|---|---|---|---|
| `adb_unavailable` | ADB 宿主工具不可解析 | 环境配置不完整或 PATH 异常 | 修复 host tools 路径后再试 |
| `android_package_probe_failed` | `pm list packages` 返回非 `package:<name>` | 包查询语义不明确 | 不应假设可用包存在 |
| `android_apk_missing` | 本地 APK 路径不存在 | 本地工件缺失 | 检查发行包解压 |
| `android_apk_invalid` | APK 损坏、清单非法、包名不匹配 | 本地 APK 身份无效 | 不要绕过；更换或重新打包 |
| `android_helper_state_unknown` | 无法确定已运行或已安装的 helper 进程 | 诊断能力受限 | 停止自动化修复，提示人工介入 |
| `remote_install_unconfirmed` | 安装响应模糊、AIDL 超时、PackageManager 状态无法确认 | 不能声明成功 | 上报 device_action，交由 Agent 决策 |
| `android_apk_install_failed` | 明确的 ADB 安装失败 | 安装行为已完成但失败 | 不重复重试，保留 returncode 与输出 |
| `remote_repair_state_changed` | 尝试修复前进程自行重启 | 系统/用户干预导致状态变化 | 停止修复并报告新状态 |
| `android_cleanup_failed` | 停止或清理活动失败 | 自动修复前提不成立 | 不强制安装 |

### 关键语义边界
- **权限不足或 transport 断开**：这类属于底层 ADB 通信失败。由于没有“可观察的安装完成结果”，代码应返回远端连接类错误，而不是声称已成功安装。
- **package manager 不可用**：不应隐式转为“没有活跃安装”；若输出含 diagnostic stderr，会被视作不可读状态。
- **重复安装冲突**：例如同时存在多个同名 session 或多段最终状态，解析器会显式报错，防止误判。
- **卸载挂起**：当 `mStageDirInUse` 仍为真，或 `mDestroyed` 单独出现但没有真实终态，不会被认定为终端状态，从而阻止危险清理。

**本节来源**
- [remote_bootstrap.py:259-404](file://rdc_tool/remote_bootstrap.py#L259-L404)
- [remote_bootstrap.py:706-715](file://ndc_tool/remote_bootstrap.py#L706-L715)
- [test_remote_bootstrap.py:33-120](file://tests/test_remote_bootstrap.py#L33-L120)
- [test_android_install_state.py:100-200](file://tests/test_android_install_state.py#L100-L200)

## 与远程引导和端口转发的集成
`remote_bootstrap.py` 是整个 Android 端的协调入口。它负责：
1. 查找 ADB。
2. 根据设备架构选择 RenderDocCmd APK。
3. 探测设备上是否已有目标包。
4. 解析并等待活跃的 `dumpsys package installs` 会话。
5. 安装或修复 APK。
6. 准备远程配置。
7. 创建端口转发并尝试连接 RenderDoc 服务端 socket。
8. 若原生握手失败，可在受控范围内触发兼容性修复。
9. 把所有中间事实序列化成可描述结果。

```mermaid
sequenceDiagram
    participant Agent as "上层调用方"
    participant Bootstrap as "remote_bootstrap"
    participant APK as "read_apk_identity"
    participant PM as "Android 包管理器"
    participant ADB as "ADB 命令"
    participant Socket as "Android 渲染服务"

    Agent->>Bootstrap: 调用远程引导
    Bootstrap->>APK: 解析本地 APK 身份
    APK-->>Bootstrap: 包名、版本代码、SHA-256
    Bootstrap->>PM: 查询已安装包
    PM-->>Bootstrap: 包列表或缺失
    alt 缺少包或不一致
        Bootstrap->>PM: 检测活跃安装会话
        PM-->>Bootstrap: 活跃会话或空
        Bootstrap->>ADB: 执行 install/install -r/-d
        ADB-->>Bootstrap: 返回值/输出
        Bootstrap->>PM: 再次确认安装结果
        PM-->>Bootstrap: clear/pending/unreadable
    end
    Bootstrap->>Socket: 创建本地到设备的端口转发
    Socket-->>Bootstrap: 是否可连接
    Bootstrap-->>Agent: AndroidBootstrapResult 或结构化错误
```

**图表来源**
- [remote_bootstrap.py:407-521](file://ndc_tool/remote_bootstrap.py#L407-L521)
- [remote_bootstrap.py:545-560](file://ndc_tool/remote_bootstrap.py#L545-L560)
- [remote_bootstrap.py:1206-1226](file://ndc_tool/remote_bootstrap.py#L1206-L1226)

**本节来源**
- [remote_bootstrap.py:259-404](file://rdc_tool/remote_bootstrap.py#L259-L404)
- [remote_bootstrap.py:511-560](file://rdc_tool/remote_bootstrap.py#L511-L560)
- [remote_bootstrap.py:1206-1226](file://ndc_tool/remote_bootstrap.py#L1206-L1226)
- [test_remote_bootstrap.py:33-120](file://tests/test_remote_bootstrap.py#L33-L120)

## 面向维护者的设计边界
1. **APK 安装逻辑不是通用安装器**  
   当前目标是让 RDC Tool 能自动补全最小必需的辅助进程，而不是提供 UI 安装包管理器、处理用户权限弹窗或替代 Google Play/企业分发通道。

2. **诊断优于猜测**  
   对于包查询失败、清单解析失败、未知 session 布局，代码优先抛出带上下文的错误，而不是假定“包不存在然后继续安装”。

3. **有限修复**  
   只有在能够明确识别自身 helper 包的前提下，才允许自动 stop/cleanup/reinstall；其他情况应报告 `android_helper_state_unknown`。

4. **可恢复性凭证优先于布尔成功标志**  
   很多中间状态（`installed_apk`、`uninstalled_existing`、`install_mode`、`install_reason`）是为诊断和 Agent 消费设计的，不表示“调试会话一定可用”。

5. **不要绕过 Android 签名约束**  
   遇到更新不兼容时，不能通过静默移除用户数据和隐藏冲突来掩盖问题；应卸载再安装，或在无法诊断时中止。

6. **只读系统分区和权限问题应终止自动化**  
   ADB 权限不足、设备离线、session 不可读、cleanup 失败等场景都应当返回结构化错误，而不是一边重试一边污染日志。

**本节来源**
- [remote_bootstrap.py:259-286](file://rdc_tool/remote_bootstrap.py#L259-L286)
- [remote_bootstrap.py:429-440](file://rdc_tool/remote_bootstrap.py#L429-L440)
- [remote_bootstrap.py:450-480](file://rdc_tool/remote_bootstrap.py#L450-L480)

## Agent 实用规则
### 当无法自动安装时的记录清单
Agent 收到远程引导错误或安装诊断后，应至少保存：
| 字段 | 说明 |
|---|---|
| `device_action.kind` | `"android_install"` |
| `device_action.state` | 通常为 `"unconfirmed"` |
| `device_action.device_serial` | 目标设备序列号 |
| `device_action.package_name` | 目标 RenderDocCmd 包名 |
| `device_action.apk_sha256` | 本地待安装 APK 摘要 |
| `device_action.sessions` | 活跃或可疑安装会话列表 |
| `device_action.observation` | `"unreadable"`、`"pending"` 或 `"verified"` |
| `returncode` / `stdout` / `stderr` | ADB 安装调用的原始回执 |
| `returned_error_code` | 如 `remote_install_unconfirmed`、`android_apk_install_failed` 等 |

### Agent 不应做的事
- 不要无限重试 `adb shell dumpsys package installs` 或 `adb install`。
- 不要在未确认终态的情况下自动卸载用户应用。
- 不要在包名不同、进程 PID/ID 不明时强行 force-stop 第三方进程。
- 不要把 ADB 超时视为安装成功，也不要只凭 returncode 0 就忽略 stdout/stderr。

### 推荐的 Agent 决策树
1. 若 `observation == unreadable`：记录诊断并停止自动修复。
2. 若 `observation == pending` 且包含目标 session：建议用户在前端查看或取消 Android 安装对话框。
3. 若存在显式安装失败：返回具体 Android 错误码（例如 INSTALL_FAILED_UPDATE_INCOMPATIBLE）。
4. 若只是连接取消或超时：返回连接层错误，不宣称已安装。
5. 如需人工安装：提供包名、期望版本、已安装 APK 摘要和设备序列号。

**本节来源**
- [remote_bootstrap.py:269-327](file://rdc_tool/remote_bootstrap.py#L269-L327)
- [test_android_install_state.py:1-200](file://tests/test_android_install_state.py#L1-L200)
- [test_remote_bootstrap.py:120-200](file://tests/test_remote_bootstrap.py#L120-L200)

## 依赖关系分析
```mermaid
graph TB
    APKIdentity["android_apk_identity.py<br/>read_apk_identity"] --> Bootstrap["remote_bootstrap.py"]
    InstallState["android_install_state.py<br/>parse_active_install_sessions"] --> Bootstrap
    Bootstrap --> Tests_RBT["test_remote_bootstrap.py"]
    Bootstrap --> Tests_State["test_android_install_state.py"]
    Bootstrap --> Tests_Repair["test_android_helper_repair.py"]
```

**图表来源**
- [android_apk_identity.py:17-77](file://ndc_tool/android_apk_identity.py#L17-L77)
- [android_install_state.py:10-50](file://ndc_tool/android_install_state.py#L10-L50)
- [remote_bootstrap.py:1-20](file://ndc_tool/remote_bootstrap.py#L1-L20)
- [test_remote_bootstrap.py:1-30](file://tests/test_remote_bootstrap.py#L1-L30)
- [test_android_install_state.py:1-20](file://tests/test_android_install_state.py#L1-L20)
- [test_android_helper_repair.py:1-20](file://tests/test_android_helper_repair.py#L1-L20)

**本节来源**
- [remote_bootstrap.py:1-20](file://ndc_tool/remote_bootstrap.py#L1-L20)
- [remote_bootstrap.py:329-339](file://ndc_tool/remote_bootstrap.py#L329-L339)
- [remote_bootstrap.py:274-286](file://ndc_tool/remote_bootstrap.py#L274-L286)

## 故障排查指南
### 常见症状与对应入口
| 现象 | 最可能位置 | 检查要点 |
|---|---|---|
| “APK manifest is truncated / not canonical binary XML” | APK 身份解析 | APK 是否来自正确架构目录；是否被截断或重打包破坏 |
| “Android package query returned an unknown state” | 包探测 | `pm list packages` 输出是否干净 |
| “PackageManager active install header is missing” | 活跃会话解析 | `dumpsys package installs` 输出是否被 vendor 修改 |
| “Cannot identify the selected Android helper” | 自动修复保护 | 无法可靠识别已安装/运行中的进程 |
| “Installation could not be verified” | 安装确认 | 是否有 timeout、ambiguous receipt 或仍在使用 stage 目录的会话 |
| “Failed to install Android helper” | 安装返回值 | 查看 returncode、stdout 和 stderr 中的 Android 错误码 |
| “Remote connection cancelled / timeout” | 连接预算 | 不应继续假装安装完成 |

### 最小排查步骤
1. 确认本地 APK 存在且为指定架构。
2. 运行 APK 身份读取；只要解析失败，不要再调用 ADB 安装。
3. 运行 `pm list packages <helper package>`，确认其返回值格式正常。
4. 运行 `dumpsys package installs`，检查是否存在与目标包名相同的 session。
5. 如果有 pending session，不要立即 uninstall；应先解释或让用户处理。
6. 如果安装失败，收集 returncode、stdout、stderr、设备序列号和 APK SHA-256。
7. 不要根据错误日志片段做二次猜测；把它作为 `device_action` 的一部分传回上层。

**本节来源**
- [android_apk_identity.py:17-77](file://ndc_tool/android_apk_identity.py#L17-L77)
- [android_install_state.py:10-50](file://ndc_tool/android_install_state.py#L10-L50)
- [remote_bootstrap.py:329-339](file://ndc_tool/remote_bootstrap.py#L329-L339)
- [remote_bootstrap.py:274-327](file://ndc_tool/remote_bootstrap.py#L274-L327)
- [remote_bootstrap.py:342-404](file://ndc_tool/remote_bootstrap.py#L342-L404)

## 结论
Android APK 身份与安装状态管理的关键在于：
- 使用稳定的本地 APK 元数据建立可信基准：包名、版本号、SHA-256。
- 以只读方式解析 Android 包管理器的活跃安装会话，避免把 vendor 私有状态误判为成功或清空状态。
- 默认保留设备上的 helper 包，仅在版本差异和已知不兼容场景下进行最小化修复。
- 对所有中间失败进行分类，并通过 `device_action` 携带包名、会话和设备信息，供 Agent 或上层 UI 做可解释决策。
- 不在自动流程中扮演用户级安装器；当无法确认安装结果时，宁可失败并提示，也不盲目重试。