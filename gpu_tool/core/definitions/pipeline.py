"""Definitions of the pipeline.* operations."""

OPERATIONS = [
  {'name': 'pipeline.scan_state',
  'description': '在 event 区间内逐事件读取 pipeline 状态路径，返回满足 where 条件的事件及所选路径的值；可按 '
                 'ActionFlags 过滤事件，按 limit 截断并给出续扫起点。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_range (object): {start_event_id, '
                   'end_event_id}，闭区间<br>select (array): 每个匹配事件要取出的状态路径，语法 '
                   'field(.field|[index]|[key=value])*，根字段为 pipeline.get_state 的 pipeline_state '
                   '字段，例如 shaders[stage=ps].resource_id、render_targets[0].resource_id<br>where '
                   '(array, optional): [{path, equals}]，全部相等才算匹配；缺省时区间内每个事件都匹配<br>'
                   'flags_include (array, optional): RenderDoc ActionFlags 成员名，事件须全部包含，例如 '
                   'Drawcall<br>flags_exclude (array, optional): RenderDoc ActionFlags 成员名，事件须全部不含'
                   '<br>limit (integer, optional): 最多返回的匹配数，默认 200<br>max_events (integer, '
                   'optional): 最多检查的事件数，默认 2000',
  'returns_raw': 'data: {matches: [{event_id, values: {path: value}, missing: [path]}], examined_events: '
                 'integer, unresolved_paths: {path: 该路径在已检查事件上不存在的次数}, complete: boolean, '
                 'truncated: boolean, budget_exhausted: boolean, next_start_event_id: integer|null}. '
                 '路径在某事件上不存在时该事件不匹配、不报错；[key=value] 取第一个该键等于该值的元素。'
                 'truncated 或 budget_exhausted 时以 next_start_event_id 作为新的 start_event_id 续扫。'
                 '只访问真实事件；取消在事件之间生效。',
  'param_names': ['session_id',
                  'event_range',
                  'select',
                  'where',
                  'flags_include',
                  'flags_exclude',
                  'limit',
                  'max_events'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_range': {'type': 'object',
                                                  'properties': {'start_event_id': {'type': 'integer',
                                                                                    'minimum': 0},
                                                                 'end_event_id': {'type': 'integer',
                                                                                  'minimum': 0}},
                                                  'required': ['start_event_id', 'end_event_id'],
                                                  'additionalProperties': False},
                                  'select': {'description': 'State paths read at each matching event: '
                                                            'field(.field|[index]|[key=value])* rooted at a '
                                                            'pipeline.get_state pipeline_state field.',
                                             'type': 'array',
                                             'minItems': 1,
                                             'items': {'type': 'string', 'minLength': 1},
                                             'examples': [['shaders[stage=ps].resource_id']]},
                                  'where': {'description': 'Conditions that must all hold; a path missing at '
                                                           'an event fails the condition.',
                                            'type': 'array',
                                            'items': {'type': 'object',
                                                      'properties': {'path': {'type': 'string',
                                                                              'minLength': 1},
                                                                     'equals': {'description': 'JSON value '
                                                                                               'compared for '
                                                                                               'equality'}},
                                                      'required': ['path', 'equals'],
                                                      'additionalProperties': False}},
                                  'flags_include': {'description': 'RenderDoc ActionFlags member names an '
                                                                   'event must all carry',
                                                    'type': 'array',
                                                    'items': {'type': 'string', 'minLength': 1}},
                                  'flags_exclude': {'description': 'RenderDoc ActionFlags member names an '
                                                                   'event must carry none of',
                                                    'type': 'array',
                                                    'items': {'type': 'string', 'minLength': 1}},
                                  'limit': {'type': 'integer', 'minimum': 1, 'default': 200},
                                  'max_events': {'type': 'integer', 'minimum': 1, 'default': 2000}},
                   'required': ['session_id', 'event_range', 'select'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'pipeline.get_constant_buffers',
  'description': '获取指定 stage 的 Constant Buffer 绑定（slot/buffer/offset/size）。 输入范围不足时不调用完整布局解码器，不用未覆盖数据的零填充冒充值。',
  'parameter_raw': 'session_id (string): session_id (str)<br>stage (string): stage (str)<br>include_contents (boolean, optional): include_contents (bool, 可选, 默认 false): 若 true 则额外解码变量值（可能较慢）<br>max_bytes (integer, optional): 每常量块输入字节上限，默认1048576；0表示该块不设上限，负数无效。预算或绑定范围不足完整反射块时不发布完整布局解码值。<br>event_id (integer, optional): Replay event; omitted uses the owning session current event.<br>array_index (integer, optional): See input_schema for constraints.<br>flatten (boolean, optional): See input_schema for constraints.<br>slot (integer, optional): See input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {constant_buffers}<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选) input_coverage说明required_bytes、binding_bytes、byte_budget、permitted_bytes及complete_range_permitted；这不是原始字节回执。decode_status明确decoded/unavailable/raw_fallback，decode_input_bytes是传给解码器的长度。raw_fallback.byte_size为实际返回字节；truncated表示块读取不全，preview_bytes/preview_truncated另外限定hex_preview交付范围。预算不足、未绑定输入或未知范围不能解释成已观测零。'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'stage',
                  'include_contents',
                  'max_bytes',
                  'event_id',
                  'array_index',
                  'flatten',
                  'slot'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'stage': {'description': 'stage (str)', 'type': 'string'},
                                  'include_contents': {'description': 'include_contents (bool, 可选, '
                                                                      '默认 false): 若 true '
                                                                      '则额外解码变量值（可能较慢）',
                                                       'type': 'boolean'},
                                  'max_bytes': {'description': '每常量块输入字节上限，默认1048576；0表示该块不设上限，负数无效。预算或绑定范围不足完整反射块时不发布完整布局解码值。', 'type': 'integer', 'minimum': 0},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'array_index': {'type': 'integer', 'minimum': 0},
                                  'flatten': {'type': 'boolean'},
                                  'slot': {'type': 'integer', 'minimum': 0}},
                   'required': ['session_id', 'stage'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'pipeline.get_index_buffer',
  'description': '获取当前绑定的 Index Buffer（resource_id/format/offset）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer, optional): Replay '
                   'event; omitted uses the owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {index_buffer}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'pipeline.get_resource_bindings',
  'description': '获取指定 stage 的资源绑定（SRV/CBV/RO-Images 等）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>stage (string): stage (str): '
                   "'vs'|'hs'|'ds'|'gs'|'ps'|'cs'|'as'|'ms'<br>type (string, optional): See "
                   'input_schema for constraints.<br>event_id (integer, optional): Replay event; '
                   'omitted uses the owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {bindings}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'stage', 'type', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'stage': {'description': 'stage (str): '
                                                           "'vs'|'hs'|'ds'|'gs'|'ps'|'cs'|'as'|'ms'",
                                            'type': 'string'},
                                  'type': {'type': 'string',
                                           'enum': ['SRV', 'UAV', 'CBV', 'Sampler']},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'stage'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'pipeline.get_shader',
  'description': '获取指定 stage 的 shader 句柄与摘要信息（resource_id、entry、debug info 可用性等）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>stage (string): stage '
                   '(str)<br>event_id (integer, optional): Replay event; omitted uses the owning '
                   'session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {shader}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'stage', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'stage': {'description': 'Case-insensitive VS/HS/DS/GS/PS/CS/MS/AS. Pixel shader is PS. RT is recognized but unsupported; stage names are validated before replay access with structured errors.',
                                            'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'stage'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'pipeline.get_stage_state',
  'description': '获取指定 Shader Stage 的 Pipeline 子状态；RT 明确返回不支持，不映射为 Pixel Stage。',
  'parameter_raw': 'session_id (string): session_id (str)<br>stage (string): stage (str): '
                   "'VS'|'HS'|'DS'|'GS'|'PS'|'CS'|'AS'|'MS' (case-insensitive); RT is recognized but unsupported<br>event_id (integer, optional): "
                   'Replay event; omitted uses the owning session current event.<br>max_bytes '
                   '(integer, optional): See input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {stage_state}<br>artifacts (list)<br>error '
                 '(dict|null): invalid_shader_stage and shader_stage_unsupported are validation errors when the no-effect and entry-state proof succeeds; otherwise they are runtime failures without that proof.<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'stage', 'event_id', 'max_bytes'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'stage': {'description': 'Case-insensitive VS/HS/DS/GS/PS/CS/AS/MS. RT is recognized but unsupported; unknown names are rejected before replay access.',
                                            'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'max_bytes': {'type': 'integer', 'minimum': 0}},
                   'required': ['session_id', 'stage'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'pipeline.get_state',
  'description': '获取当前 active event 的完整 Pipeline State（返回结构按 API 类型组织）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer): event_id (int, '
                   '可选): 缺省为当前 active event，并回传 resolved_event_id<br>context_id (string): '
                   'context_id (str, optional): choose the context to use; defaults to the current '
                   'daemon context<br>detail (string): detail<br>sections (array): Only request '
                   'these state sections; omitted selects all.',
  'returns_raw': 'Shader hash is SHA-256 of recorded shader rawBytes, or null when unavailable; debug_name is the native non-autogenerated shader resource debug name or null; resource_name retains the native display name including autogenerated names; debug_source_files lists actual debug source filenames separately. Neither is derived from ResourceId.<br>data: resolved_event_id, pipeline_state. Full indexed viewports/scissors, blend '
                 'options and complete front/back stencil. Blend factors/operations and depth compare use native RenderDoc enum names (for example SrcAlpha, InvSrcAlpha, GreaterEqual); unlabelled values are reported as unknown(raw) without guessing. API-specific sections carry api, status '
                 'and native data; failed reads are not empty states.'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id', 'context_id', 'detail', 'sections'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'description': 'event_id (int, 可选): 缺省为当前 active '
                                                              'event，并回传 resolved_event_id',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'context_id': {'description': 'context_id (str, optional): '
                                                                'choose the context to use; '
                                                                'defaults to the current daemon '
                                                                'context',
                                                 'type': 'string'},
                                  'detail': {'type': 'string',
                                             'enum': ['summary', 'full'],
                                             'default': 'full'},
                                  'sections': {'type': 'array',
                                               'items': {'type': 'string',
                                                         'enum': ['shaders',
                                                                  'output_targets',
                                                                  'topology',
                                                                  'viewports_scissors',
                                                                  'blend',
                                                                  'depth_stencil',
                                                                  'bindings',
                                                                  'vertex_input',
                                                                  'rasterizer',
                                                                  'multisample',
                                                                  'push_constants',
                                                                  'dynamic_state',
                                                                  'root_signature',
                                                                  'descriptor_heaps',
                                                                  'resource_states']},
                                               'description': 'Only request these state sections; '
                                                              'omitted selects all.'}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'pipeline.get_vertex_buffers',
  'description': '获取当前绑定的 Vertex Buffers 列表（含 slot/stride/offset/resource_id）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer, optional): Replay '
                   'event; omitted uses the owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {vertex_buffers}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
]
