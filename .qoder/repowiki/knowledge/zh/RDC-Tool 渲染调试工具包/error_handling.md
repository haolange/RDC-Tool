## 1. 总体方案

RDC-Tool 采用「单一领域异常基类 `CoreError` + 语义子类 + `map_exception` 自动降级」三层模型。

- `rdc_tool/core/errors.py` 定义核心类型与转换器。
- 领域代码抛出业务语义异常（如 `ValidationError`、`NotFoundError`、`PermissionToolError`、`IOToolError`、`RuntimeToolError`、`InternalToolError`），以及模块自身的专用异常（如 `core/session_manager.py` 的 `SessionError`）。
- 进程边界 / RPC 边界由 `map_exception` 将一切原生 Exception 归一化为 `CoreError`，以便 CLI/daemon/worker 层通过 code+category 决定退出码与用户消息。

## 2. 核心文件与类型

| 文件 | 作用 |
|---|---|
| `rdc_tool/core/errors.py` | 唯一权威的错误分类；6 个预置 category 与 `map_exception` 映射器 |
| `rdc_tool/core/session_manager.py` | 领域专用异常 `SessionError`，带 `ErrorDetail(code, message, details)` |
| `rdc_tool/cli.py` | 顶层 try/except 包裹各命令入口，捕获并输出归一化错误；并通过 `operation_arguments.omit_none` 在调用内部 rd.* 操作前剔除 None 可选参数 |
| `rdc_tool/operation_arguments.py` | 新增 `omit_none()`，用于构造调用参数时剔除缺失选项避免下游校验失败 |
| `rdc_tool/daemon/server.py` / `worker.py` | 守护进程侧的异常捕获与 worker 崩溃恢复 |
| `rdc_tool/runtime/dispatch.py` | rd.* RPC 调度层的异常包装 |
| `tests/test_perf_service_failures.py` / `test_daemon_worker_failure.py` / `tests/test_cli_image_optional.py` | 断言特定 `code` 能被正确捕获与呈现，及 omit_none 行为 |

### CoreError 族

```python
@dataclass
class CoreError(Exception):
    code: str          # 稳定字符串标识
    message: str       # 面向用户的消息
    category: str      # 7 种之一：validation/not_found/runtime/permission/io/internal
    details: Dict[str, Any] = field(default_factory=dict)  # 结构化附件
```

子类的固定 `code`/`category` 双字面量：

| 子类 | code | category |
|---|---|---|
| `ValidationError` | `validation_error` | `validation` |
| `NotFoundError` | `not_found` | `not_found` |
| `RuntimeToolError` | `runtime_error` | `runtime` |
| `PermissionToolError` | `permission_error` | `permission` |
| `IOToolError` | `io_error` | `io` |
| `InternalToolError` | `internal_error` | `internal` |

### SessionError

`SessionError(Exception)` 不继承 `CoreError`，但具有兼容结构：构造时传入 `ErrorDetail(code, message, details)`；`map_exception` 通过反射读取其 `detail.code/message/details` 字段把它转成普通 `CoreError`，并以 `code == 'session_not_found'` 或 `_not_found` 后缀判定为 `not_found` category，其余归入 `runtime`。

## 3. map_exception 归一化规则

`map_exception(exc)` 的决策顺序是强制且有序的：

1. 已经是 `CoreError` → 原样返回（幂等）。
2. 命中 `SessionError`（延迟 import，避免循环依赖）→ 反射 `detail` 字段重构为 `CoreError`。
3. `FileNotFoundError` → `NotFoundError`。
4. `PermissionError` → `PermissionToolError`。
5. `ValueError` / `TypeError` / `KeyError` → `ValidationError`。
6. `OSError` → `IOToolError`。
7. 其余所有未识别异常 → `InternalToolError(str(exc))`。

该函数是「不可预见错误的最终安全网」。CLI/daemon/worker 在各自顶层调用处应包一层 try/except Exception 然后 `raise from` 或 `map_exception` 后再传播。

## 4. 跨进程边界的异常传播

- **RPC 层**：`rdc_tool/runtime/dispatch.py` 将调用方抛出的异常序列化后下发给目标操作实现；被调端再捕获并封装。多处可见 `except Exception as exc:  # noqa: BLE001`，表示此处故意吞掉未分类异常以避免单条 rd 调用拖垮整个连接。
- **Daemon 侧**：`daemon/server.py`、`daemon/worker.py` 用大量 bare `except Exception:` 保护长循环（事件轮询、状态持久、资源清理），失败时记录日志但不终止进程——这是守护进程的惯常模式。
- **Worker 进程**：`daemon/worker.py` 以裸 `try/except BaseException` 包裹 `main()`，配合 `cleanup_error` 命名习惯对关键资源释放路径做嵌套 `except Exception` 隔离。
- **Android 远端**：`runtime/remote_target.py` 中 ADB/SSH 链路异常在 `except Exception as cleanup_error/exc` 分支中累积而非立即中断。
- **CLI 调用前置处理**：`cli.py` 的 `_cmd_diff_image` / `_cmd_assert_image` 使用 `operation_arguments.omit_none(...)` 构造 `rd.util.diff_images` 参数，把缺失的 `output_path` 从参数字典中剔除，从而让下游操作将其视为「不存在」而非收到 `None` 引发校验失败；该行为被 `tests/test_cli_image_optional.py` 的参数化用例覆盖（`with_output` ∈ {False, True} 均断言 `output_path in params` 与预期一致）。

## 5. 使用约定（从代码观测到的实践）

1. **新领域错误优先创建 `SessionError(..., code=...)`**，如 `renderdoc_error`、`session_conflict`、`capture_already_open`、`controller_missing`、`output_missing`、`remote_presentation_stale`、`remote_capture_copy_failed`、`no_remote_server` 等 —— 全部集中在 `core/session_manager.py`。
2. **纯 Python-side I/O、权限、参数校验** 直接抛对应的 `*ToolError` 子类型，不要抛裸 `ValueError` 让上层猜测。
3. **任何可能跨 IPC/进程边界的异常**必须能被 `map_exception` 归一化；若抛新的裸异常类别，需确保它落入 `InternalToolError` 兜底。
4. **捕获 `Exception` 作为保活逻辑**时必须显式保留 trace —— 大量 `except Exception` 后紧跟日志/清理，而不重新 raise，用于保证 daemon/worker 不被坏消息终止。
5. `map_exception` 中的延迟 import `from rdc_tool.core.session_manager import SessionError` 是为了避免模块加载期循环导入 `core/errors.py` ↔ `core/session_manager.py`；这本身就是一种约束：新增的领域异常不应反过来 import `errors`。
6. **向内部 rd.* 操作提交参数前使用 `omit_none`**，用于剔除缺失的可选字段，使下游校验把「未提供」和「显式传 None」区分开来；该函数被 `cli.py`、`runtime/operations/export.py`、`runtime/vfs_tree.py` 共同使用。

## 6. 文档依据

错误分类 docstring 声明 `"Core error taxonomy with stable categories for exit-code mapping."`，说明 `code`+`category` 设计的目标是映射到稳定的退出码契约，而不仅仅是内部区分。

## 7. 尚未发现的机制

- 代码库未发现 panic/recover（Python `raise SystemExit` 之外的异常提升至线程根）的使用场景；也没有自定义中间件框架来统一拦截 HTTP/RPC 响应错误。因此本仓库的「错误处理架构」本质上就是：**数据类化的领域异常 + 一个位于 `core` 的唯一转换器 + 边界处的 try/except 聚合 + 调用前的 omit_none 参数清洗**。
