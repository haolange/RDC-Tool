"""Definitions of the shader_debug.* operations."""

OPERATIONS = [
  {'name': 'shader_debug.clear_breakpoints',
  'description': '清除所有断点。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects',
  'returns_raw': 'ok (bool)<br>data (dict): tool-specific payload<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects',
                                                      'type': 'string'}},
                   'required': ['session_id', 'shader_debug_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.continue',
  'description': '继续执行 debugger（直到断点/结束/超时）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects<br>timeout_ms (integer, optional): stepping budget in milliseconds (default 10000)',
  'returns_raw': 'ok (bool)<br>data (dict): {state, stopped_reason: breakpoint|finished|timeout}; a timeout '
                 'also reports effects_attempted and context_preserved<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id', 'timeout_ms'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects',
                                                      'type': 'string'},
                                  'timeout_ms': {'description': 'timeout_ms (int, 可选, 默认 10000)',
                                                 'type': 'integer'}},
                   'required': ['session_id', 'shader_debug_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.evaluate_expression',
  'description': "读取精确变量名或JSON字面量；不支持算术、源码表达式或任意求值。",
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str)<br>expression (string): expression (str)',
  'returns_raw': 'ok (bool)<br>data (dict): {value}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id', 'expression'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str)',
                                                      'type': 'string'},
                                  'expression': {'description': 'expression (str)',
                                                 'type': 'string'}},
                   'required': ['session_id', 'shader_debug_id', 'expression'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.finish',
  'description': '结束并释放 shader debug session。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str)',
  'returns_raw': 'ok (bool)<br>data (dict): tool-specific payload<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str)',
                                                      'type': 'string'}},
                   'required': ['session_id', 'shader_debug_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.get_callstack',
  'description': '读取原生函数名调用栈；当前trace未提供的文件/行保持null，pc为trace stepIndex。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects',
  'returns_raw': 'ok (bool)<br>data (dict): {callstack}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects',
                                                      'type': 'string'}},
                   'required': ['session_id', 'shader_debug_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.get_variables',
  'description': '读取原生 trace 输入和当前调试步的累积可变变量；输入标记 variable_origin=trace_input，可变变量按 before/after 更新。值保留原生类型/数值视图，结构成员可限定展开深度。D3D12 请求粗着色时附带 debug_qualification，说明实际调用位置与有效速率未知。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects<br>name_filter (string, optional): name_filter (str, '
                   '可选): literal name substring<br>expand_depth (integer, optional): expand_depth (int, '
                   '可选, 默认 2)<br>max_variables (integer, optional): max_variables (int, 可选, 默认 '
                   '2048)',
  'returns_raw': 'ok (bool)<br>data (dict): {variables, debug_qualification?}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id', 'name_filter', 'expand_depth', 'max_variables'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects',
                                                      'type': 'string'},
                                  'name_filter': {'description': 'name_filter (str, 可选): '
                                                                 'literal name substring',
                                                  'type': 'string'},
                                  'expand_depth': {'description': 'expand_depth (int, 可选, 默认 2)',
                                                   'type': 'integer'},
                                  'max_variables': {'description': 'max_variables (int, 可选, 默认 '
                                                                   '2048)',
                                                    'type': 'integer'}},
                   'required': ['session_id', 'shader_debug_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.run_to',
  'description': '逐项运行到指定trace stepIndex（target.pc），不支持后退或源码位置。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str)<br>target (object): See input_schema for '
                   'constraints.<br>timeout_ms (integer, optional): stepping budget in milliseconds (default 10000)',
  'returns_raw': 'ok (bool)<br>data (dict): {state} once target.pc is reached; {state, stopped_reason=finished} '
                 'when the trace ends first; when the stepping budget runs out, {state, stopped_reason=timeout, '
                 'target_pc, target_reached=false, effects_attempted, context_preserved}: the debugger advanced to '
                 'the reported state and the replay event is not moved by debugger steps<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id', 'target', 'timeout_ms'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str)',
                                                      'type': 'string'},
                                  'target': {'type': 'object', 'properties': {'pc': {'type': 'integer', 'minimum': 0}},
                                             'required': ['pc'], 'additionalProperties': False},
                                  'timeout_ms': {'description': 'timeout_ms (int, 可选, 默认 10000)',
                                                 'type': 'integer'}},
                   'required': ['session_id', 'shader_debug_id', 'target'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.set_breakpoints',
  'description': '设置trace stepIndex断点；只支持pc，不接受未实现的源码位置。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str)<br>breakpoints (array): breakpoints (list[dict]): {pc}',
  'returns_raw': 'ok (bool)<br>data (dict): {active_breakpoints}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id', 'breakpoints'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str)',
                                                      'type': 'string'},
                                  'breakpoints': {'description': 'breakpoints (list[dict]): {pc}',
                                                  'type': 'array',
                                                  'items': {'type': 'object', 'properties': {'pc': {'type': 'integer', 'minimum': 0}}, 'required': ['pc'], 'additionalProperties': False}}},
                   'required': ['session_id', 'shader_debug_id', 'breakpoints'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.step',
  'description': '消费一项原生ShaderDebugState；ContinueDebug批次逐项保留。pc为trace stepIndex，只支持instruction模式。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects<br>step_mode (string, optional): step_mode (str, 可选, 默认 '
                   "'instruction'): 'instruction' only",
  'returns_raw': 'ok (bool)<br>data (dict): {state}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'shader_debug_id', 'step_mode'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects',
                                                      'type': 'string'},
                                  'step_mode': {'description': 'Only instruction stepping is supported.', 'type': 'string', 'enum': ['instruction']}},
                   'required': ['session_id', 'shader_debug_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.start',
  'description': '启动事件绑定的 pixel shader debugger。未指定 target 时按当前 Event 的输出目标查找；目标没有本 Event 的像素历史命中时，不接受 native debugger 句柄为成功。remote replay 会先读取 capability matrix。',
  'parameter_raw': 'session_id (string): session_id (str)<br>mode (string, optional): mode (str, '
                   "可选, 默认 'pixel'): 当前正式支持 `pixel`；传入其他 mode 会返回结构化 `validation_error`，并在 details "
                   '中附带 `supported_modes` / `requested_mode` / `failure_stage` / '
                   '`failure_reason`<br>event_id (integer, optional): event_id (int, 可选): 缺省为当前 '
                   'active event<br>params (object): params (dict): pixel 模式下使用 {x, y, sample?, '
                   'target?, view?, primitive?}；显式 target 只验证该目标，不回退到其他输出；缺省时使用当前 Event 输出，找不到时才尝试默认目标<br>context_id (string, optional): context_id (str, '
                   'optional): choose the context to use; defaults to the current daemon context',
  'returns_raw': 'ok (bool)<br>data (dict): {shader_debug_id, initial_state, resolved_context, debug_qualification?, '
                 'resolved_event_id, pixel_history_summary, selected_target_source, failure_stage, '
                 'failure_reason, attempts}<br>artifacts (list)<br>error (dict|null): remote '
                 'backend/session 明确不支持时，优先返回 capability-style 错误，而不是等到 trace 创建后才报 '
                 '`debugger_handle_missing`. When a target requires an unsupported Vulkan input-attachment '
                 'Pixel History, returns pixel_history_unsupported_input_attachment after replay position '
                 'restoration.<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'mode', 'event_id', 'params', 'context_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'mode': {'description': "mode (str, 可选, 默认 'pixel'): 当前正式支持 "
                                                          '`pixel`；传入其他 mode 会返回结构化 '
                                                          '`validation_error`，并在 details 中附带 '
                                                          '`supported_modes` / `requested_mode` / '
                                                          '`failure_stage` / `failure_reason`',
                                           'type': 'string'},
                                  'event_id': {'description': 'event_id (int, 可选): 缺省为当前 active '
                                                              'event',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'params': {'description': 'params (dict): pixel 模式下使用 {x, y, '
                                                            'sample?, target?, view?, primitive?}；显式 target 不回退，缺省按当前 Event 输出选择',
                                             'type': 'object'},
                                  'context_id': {'description': 'context_id (str, optional): '
                                                                'choose the context to use; '
                                                                'defaults to the current daemon '
                                                                'context',
                                                 'type': 'string'}},
                   'required': ['session_id', 'params'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_debug', 'replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader_debug.get_state',
  'description': '获取原生 debugger 状态。PC 为动态 trace stepIndex；next_instruction 为原生下一指令，非 SPIR-V ID。summary 返回原生稀疏位置映射（未知为 null），其 1-based disassembly_line 仅属于 RenderDoc debug disassembly，不等于 raw SPIR-V ASM 行号。full 另含最多64项原生 trace 输入及当前 mutable 变量（成员深度2）和64层原生调用栈及截断计数；输入标记 variable_origin=trace_input；不伪造寄存器、SSA 或未暴露变量。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_debug_id (string): '
                   'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects<br>detail_level (string, optional): detail_level (str, '
                   "可选, 默认 'full'): 'summary' | 'full'<br>event_id (integer, optional): Replay "
                   'event; omitted uses the owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {state, debug_qualification?}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'shader_debug_id', 'detail_level', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_debug_id': {'description': 'shader_debug_id (str), current owning replay only; stale/foreign handles fail before native effects',
                                                      'type': 'string'},
                                  'detail_level': {'description': 'detail_level (str, 可选, 默认 '
                                                                  "'full'): 'summary' | 'full'",
                                                   'type': 'string', 'enum': ['summary', 'full']},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'shader_debug_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
]
