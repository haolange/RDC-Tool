# Python SDK

`gpu_tool.sdk` 让一个 Python 脚本对同一个 context daemon 连续执行操作。操作集、参数、结果语义与错误码和 `gpu-tool call` 完全相同（见[公共契约](public-contract.md)与[工具参考](tool-reference.md)），daemon、context 与回放会话也与 CLI 共享（见[会话模型](session-model.md)）。

## 何时用 SDK

单次查询、人工排查或 shell 里能写完的步骤继续用 CLI。下列情况写脚本：

- 要对很多事件或资源重复读取：SDK 不必为每次调用启动一个进程。
- 下一步取决于上一步的结果（筛选、循环、比较）。
- 要做 shader 替换实验，并保证结束后回放回到原样。

脚本用本安装的捆绑 Python 运行，无需安装任何东西，也不需要设置 `PYTHONPATH`：

```bat
gpu-tool --daemon-context task-123 run inspect.py C:\captures\case.rdc C:\out
```

`gpu-tool run <script.py> [参数...]` 可在任意工作目录执行；脚本后面的参数原样进入 `sys.argv`，脚本以 `__main__` 运行，退出码、traceback 与 Ctrl-C 与直接用 Python 运行一致。`--daemon-context` 写在 `run` 之前，并经 [`GPU_TOOL_CONTEXT`](configuration.md) 传给脚本；脚本不存在时返回 `category=validation` 的 `script_not_found` 信封。

## 完整示例

对一个 Vulkan 捕获的最后一个 draw：读取管线状态，把像素着色器换成纯红色后截图，再还原。

```python
import os
import sys

from gpu_tool import sdk

RED = """#version 450
layout(location = 0) out vec4 color;
void main() { color = vec4(1.0, 0.0, 0.0, 1.0); }
"""

# 相对路径由 daemon 按它自己的工作目录解释，传给操作的路径一律用绝对路径。
capture_path, out_dir = map(os.path.abspath, sys.argv[1:3])

with sdk.connect() as gpu:
    capture = gpu.capture.open_file(file_path=capture_path)["capture_file_id"]
    session = gpu.capture.open_replay(capture_file_id=capture)["session_id"]
    try:
        draws = gpu.event.search_actions(session_id=session, query={"flags_include": ["Drawcall"]},
                                         max_results=100000)["matches"]
        draw = draws[-1]["event_id"]
        state = gpu.pipeline.get_state(session_id=session, event_id=draw)["pipeline_state"]
        print("pipeline state fields:", ", ".join(sorted(state)))

        def screenshot(name):
            gpu.export.screenshot(session_id=session, event_id=draw, output_path=os.path.join(out_dir, name))

        with gpu.experiment(session) as experiment:
            screenshot("before.png")
            experiment.replace(stage="ps", event_id=draw, source_text=RED, source_encoding="glsl",
                               entry="main", target="ps_6_0")
            screenshot("replaced.png")
            experiment.restore()
            screenshot("restored.png")
    finally:
        gpu.capture.close_replay(session_id=session)
        gpu.capture.close_file(capture_file_id=capture)
```

## 连接与调用

- `sdk.connect(context=None, *, on_progress=None, no_progress_ms=None)`：`context` 省略时取 `GPU_TOOL_CONTEXT`，否则 `default`；需要时启动 daemon。`no_progress_ms` 是每次调用的[无进展预算](public-contract.md#execution-budget)。离开 `with` 只释放客户端自己持有的东西（取消它仍在运行的请求），不停止 daemon，也不清除 context。
- `gpu.<namespace>.<action>(**参数)` 与 `gpu.call("<namespace>.<action>", **参数)` 等价。属性由操作定义生成：`dir()` 列出实际名称，`help(gpu.shader.get_source)` 给出参数与返回说明，写错名称时 `AttributeError` 给出相近的名称。
- `gpu.operations(namespace=None)` 列出操作名，`gpu.describe(operation)` 返回完整定义。
- 参数在发送前按定义校验，可选参数不需要时省略，不要传 `None`。
- 返回值 `Result` 是该操作 `data` 的 `dict`，另有属性 `operation`、`artifacts`、`meta`（`meta["transport"]` 为 `sdk`）与 `projections`。

## 错误

失败一律抛异常，不返回失败信封。`OperationError` 带 `operation`、`code`、`category`、`message` 与 `details`，即信封的 `error`：

| 异常 | `category` | 处理方式 |
|---|---|---|
| `OperationValidationError` | `validation` | 修正参数或调用顺序；客户端校验失败时请求没有发出 |
| `OperationNotFoundError` | `not_found` | 会话、事件、对象或操作名不存在 |
| `OperationCapabilityError` | `capability` | 本机、驱动或捕获不支持，重试无用 |
| `OperationError` | 其余（`runtime`、`io`、`permission`、`internal`） | 按 `code` 与 `details` 处理，见[故障排查](troubleshooting.md) |

daemon 无法启动或联系时同样抛 `OperationError`。

## 进度

`on_progress(frame)` 收到 daemon 推送的帧，内容与 CLI `--progress-stream` 写到 stderr 的相同（progress、native_call 与 heartbeat）。回调在执行请求的线程上调用；回调抛出异常时该请求会被取消，异常由等待它的调用抛出。

```python
gpu = sdk.connect(on_progress=lambda frame: print(frame["kind"], file=sys.stderr))
```

## 取消

`call` 期间按 Ctrl-C：取消该请求，等到 daemon 的回执后再抛出 `KeyboardInterrupt`。需要自己控制时用 `start`：

```python
pending = gpu.start("graph.diff_captures", session_id=left, other_session_id=right)
try:
    difference = pending.result(timeout=60)
except TimeoutError:
    print(pending.cancel()["outcome"])  # cancelled、completed 或 terminated
```

`PendingCall` 提供 `result(timeout=None)`、`cancel()`、`done()` 与 `request_id`。`result` 超时不会取消请求。同一 context 的请求由 daemon 串行执行，`start` 不会让它们并行。

## Shader 替换实验

`with gpu.experiment(session_id) as experiment:` 管理一次实验：

- 进入时要求该会话没有任何 shader 替换（否则 `OperationValidationError`，`code=experiment_replacements_present`），并记录当前事件。
- `experiment.replace(...)` 就是本会话的 `shader.edit_and_replace`，其余参数相同。
- 离开 `with` 时（正常结束、异常或 Ctrl-C）撤销本实验创建的全部替换、回到原事件，并经 `shader.list_replacements` 与 `event.get_active` 核验。撤销期间到达的 Ctrl-C 等撤销完成后才生效。
- 无法证明已还原时抛 `ExperimentNotRestored`（原异常保留在 `__cause__`），`details` 列出原事件、当前事件、剩余替换与错误。此时不要相信该会话之后的读数，关闭回放或执行 `gpu-tool context clear`。实验块内绕过 `experiment.replace` 创建的替换不会被撤销，同样导致此异常。
- `experiment.restore()` 提前做同样的撤销与核验，便于在还原后再测一次；可重复调用。关闭回放要放在实验块之外。

要判断改动是否真的更快，把测量交给实验：进入时测一次基线，每次 `experiment.measure()` 测当前状态，全部撤销后再测一次，`comparisons` 按 `measure()` 的顺序给出 [`metric.compare`](public-contract.md#度量与设备) 的结论。前后两次原始状态的差就是机器自身的漂移，变化必须超出它才算数。

```python
def frame_time():
    return gpu.metric.get_frame_timing(session_id=session, samples=8)

with gpu.experiment(session, measure=frame_time) as experiment:
    experiment.replace(stage="ps", event_id=draw, source_text=RED, source_encoding="glsl", entry="main", target="ps_6_0")
    experiment.measure()
frame = experiment.comparisons[0]["comparisons"][0]
print(frame["verdict"], frame["relative"], frame["drift"])
```

保证只在脚本进程仍能执行代码时成立：进程被强制结束（如 `kill`、任务管理器结束进程）时不会撤销，替换留在 daemon 的会话中，用 `gpu-tool call shader.list_replacements` 查看并撤销，或清除 context。
