"""Definitions of the event.* operations."""

OPERATIONS = [
  {'name': 'event.diff_pipeline_state',
  'description': '对比两个 Event 的 Pipeline State 差异，可用于定位“状态被谁修改”的问题。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_a (integer): event_a (int): 基准 '
                   'eventId<br>event_b (integer): event_b (int): 对比 eventId<br>scope (string, '
                   "optional): scope (str, 可选, 默认 'all'): 对比范围，可选值 'all', 'shaders', 'bindings', "
                   "'raster', 'om', 'ia'<br>include_unchanged (boolean, optional): "
                   'include_unchanged (bool, 可选, 默认 false)',
  'returns_raw': 'ok (bool)<br>data (dict): {diff}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_a', 'event_b', 'scope', 'include_unchanged'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_a': {'description': 'event_a (int): 基准 eventId',
                                              'type': 'integer'},
                                  'event_b': {'description': 'event_b (int): 对比 eventId',
                                              'type': 'integer'},
                                  'scope': {'description': "scope (str, 可选, 默认 'all'): 对比范围，可选值 "
                                                           "'all', 'shaders', 'bindings', "
                                                           "'raster', 'om', 'ia'",
                                            'type': 'string'},
                                  'include_unchanged': {'description': 'include_unchanged (bool, '
                                                                       '可选, 默认 false)',
                                                        'type': 'boolean'}},
                   'required': ['session_id', 'event_a', 'event_b'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.get_action_details',
  'description': '获取单个 Action 的详细信息，包括 Drawcall 参数、Marker 范围以及输出目标等摘要。',
  'parameter_raw': 'session_id (string): session_id (str)<2>event_id (int)<br>event_id (integer, '
                   'optional): See input_schema for constraints.',
  'returns_raw': 'Returns parent_chain, nullable marker_path and depth_output; ResourceId is local to this capture.<br>ok (bool)<br>data (dict): {action}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)<2>event_id (int)',
                                                 'type': 'string'},
                                  'event_id': {'type': 'integer', 'minimum': 0}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.get_action_tree',
  'description': '读取当前帧 Action 树；event_id 只选择该节点及其子树，不返回相邻事件。相邻事件请用 event.search_actions 的 event_id_min/event_id_max 查询。根节点分页、深度及节点预算可能截断结果。',
  'parameter_raw': 'session_id (string): session_id (str)<br>max_depth (integer, optional): '
                   'max_depth (int, 可选)<br>filter (object, optional): See input_schema for '
                   'constraints.<br>offset (integer, optional): offset (int, 可选, 默认 0): '
                   '根节点分页偏移<br>limit (integer, optional): limit (int, 可选, 默认 256): '
                   '根节点分页大小<br>max_nodes (integer, optional): max_nodes (int, 可选, 默认 2000): '
                   '整棵树返回的最大节点数<br>event_id (integer, optional): 选择该事件及子树，不含相邻事件<br>include_markers (boolean, optional): See input_schema for '
                   'constraints.<br>include_drawcalls (boolean, optional): See input_schema for '
                   'constraints.<br>projection (object, optional): See input_schema for '
                   'constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {root, pagination}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'max_depth',
                  'filter',
                  'offset',
                  'limit',
                  'max_nodes',
                  'event_id',
                  'include_markers',
                  'include_drawcalls',
                  'projection'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'max_depth': {'description': 'max_depth (int, 可选)',
                                                'type': 'integer'},
                                  'filter': {'type': 'object',
                                             'properties': {'name_contains': {'type': 'string',
                                                                              'description': 'Case-insensitive '
                                                                                             'substring '
                                                                                             'match '
                                                                                             'against '
                                                                                             'action '
                                                                                             'names.'}},
                                             'additionalProperties': False},
                                  'offset': {'description': 'offset (int, 可选, 默认 0): 根节点分页偏移',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'limit': {'description': 'limit (int, 可选, 默认 256): 根节点分页大小',
                                            'type': 'integer',
                                            'minimum': 1},
                                  'max_nodes': {'description': 'max_nodes (int, 可选, 默认 2000): '
                                                               '整棵树返回的最大节点数',
                                                'type': 'integer',
                                                'minimum': 1},
                                  'event_id': {'description': '只选择指定事件及其子树；相邻事件用 event.search_actions 的 event_id_min/event_id_max 查询。',
                                               'type': 'integer', 'minimum': 0},
                                  'include_markers': {'type': 'boolean', 'default': True},
                                  'include_drawcalls': {'type': 'boolean', 'default': True},
                                  'projection': {'type': 'object',
                                                 'properties': {'kind': {'type': 'string',
                                                                         'enum': ['tabular']},
                                                                'include_tsv_text': {'type': 'boolean'}},
                                                 'required': ['kind'],
                                                 'additionalProperties': False}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'supports_projection': {'tabular': True},
  'path_inputs': []},
  {'name': 'event.get_active',
  'description': '读取当前 active event。',
  'parameter_raw': 'session_id (string): session_id (str)',
  'returns_raw': 'ok (bool)<br>data (dict): {active_event_id}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.get_callstack',
  'description': '获取指定 Event 的 CPU Callstack（如果捕获时包含该信息且平台支持）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer): event_id '
                   '(int)<br>resolve_symbols (boolean, optional): resolve_symbols (bool, 可选, 默认 '
                   'false)',
  'returns_raw': 'ok (bool)<br>data (dict): {callstack}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id', 'resolve_symbols'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'description': 'event_id (int)',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'resolve_symbols': {'description': 'resolve_symbols (bool, 可选, '
                                                                     '默认 false)',
                                                      'type': 'boolean'}},
                   'required': ['session_id', 'event_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.get_parent_chain',
  'description': '获取指定 Event 的父链（从根节点到当前 Event），用于还原 Marker Stack 或 Pass 层级。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer): event_id (int)',
  'returns_raw': 'ok (bool)<br>data (dict): {parent_chain}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'description': 'event_id (int)',
                                               'type': 'integer',
                                               'minimum': 0}},
                   'required': ['session_id', 'event_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.get_resource_usage',
  'description': '获取指定 Event 上资源的摘要使用情况，例如哪些资源被绑定为 RT/DS/SRV/UAV/CBV/IB/VB 等。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer): event_id (int)',
  'returns_raw': 'ok (bool)<br>data (dict): {usage}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'description': 'event_id (int)',
                                               'type': 'integer',
                                               'minimum': 0}},
                   'required': ['session_id', 'event_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.list_passes',
  'description': '按执行顺序列出当前帧的 Pass，附每个 Pass 的附件（load/store 行为）、依赖的帧内资源和写出的资源。',
  'parameter_raw': 'session_id (string)<br>offset (integer, optional): 默认 0<br>limit (integer, optional): 默认 100',
  'returns_raw': 'ok (bool)<br>data (dict): {passes, pagination}。每个 Pass 的 basis 说明划分依据：'
                 'api_render_pass（API 的 render pass 或 subpass）、output_targets（输出目标相同的连续 draw）、'
                 'dispatch_run、transfer_run、present；没有 API 边界时，连续的 dispatch 或传输在 marker 变化处、'
                 '以及读取本组已写资源处断开。marker 只负责命名（name_source=marker|generated），不改变 API 与输出目标给出的边界。'
                 'attachments[].load 为 clear|discard|load|unknown|none（API 没有 load op）；inputs/outputs 只列帧内会被写入的资源，'
                 '其余输入计入 static_input_count；certainty 含义见 graph.get_render_graph。'
                 '结果只来自捕获记录，不移动回放位置，同一捕获的 Pass index 固定。<br>'
                 'artifacts (list)<br>error (dict|null)<br>meta (dict)',
  'param_names': ['session_id', 'offset', 'limit'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)', 'type': 'string'},
                                  'offset': {'description': '起始 Pass index，默认 0', 'type': 'integer', 'minimum': 0},
                                  'limit': {'description': '返回的 Pass 数量，默认 100', 'type': 'integer',
                                            'minimum': 1, 'maximum': 1000}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.search_actions',
  'description': '在当前帧的 Action 树中搜索节点，支持按名称、Flag 或事件范围等条件。',
  'parameter_raw': 'session_id (string): session_id (str)<br>query (object): query (dict): 查询条件，例如 '
                   '{name_regex?, name_contains?, flags_include?, flags_exclude?, event_id_min?, '
                   'event_id_max?}；flags_include/flags_exclude 为 RenderDoc ActionFlags 成员名数组，'
                   '例如 Drawcall、Dispatch、Present，不是结果字段 is_draw；分别要求全部包含/全部排除，先筛选再应用 max_results；未知名称在获取回放controller前返回带无效果证明的 validation_error<br>max_results (integer, optional): max_results (int, 可选, 默认 '
                   '200)',
  'returns_raw': 'ok (bool)<br>data (dict): {matches}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'query', 'max_results'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'query': {'description': 'query (dict): 查询条件，例如 {name_regex?, '
                                                           'name_contains?, flags_include?, '
                                                           'flags_exclude?, event_id_min?, '
                                                           'event_id_max?}；flags_include/flags_exclude '
                                                           '为 RenderDoc ActionFlags 成员名数组（如 Drawcall、Dispatch、Present，不是结果字段 is_draw），分别要求全部包含/全部排除，'
                                                           '先筛选再应用 max_results；未知名称在获取回放controller前返回带无效果证明的 validation_error',
                                            'type': 'object'},
                                  'max_results': {'description': 'max_results (int, 可选, 默认 200)',
                                                  'type': 'integer'}},
                   'required': ['session_id', 'query'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.set_active',
  'description': '设置当前 active event；成功后 runtime 与 context snapshot 必须同步到同一个 resolved '
                 'event；无法证明保全的失败须隔离回放。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer): event_id (int)',
  'returns_raw': 'ok (bool)<br>data (dict): {active_event_id}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'description': 'event_id (int)',
                                               'type': 'integer',
                                               'minimum': 0}},
                   'required': ['session_id', 'event_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'event.get_api_calls',
  'description': 'Read captured calls associated with an action or explicit chunk indices.',
  'parameter_raw': 'session_id (string): session_id<br>event_id (integer): '
                   'event_id<br>chunk_indices (array): chunk_indices<br>offset (integer): '
                   'offset<br>limit (integer): limit<br>max_nodes (integer): '
                   'max_nodes<br>object_path (array): child indices within one '
                   'chunk<br>child_offset (integer): resume direct children<br>value_offset '
                   '(integer): resume string characters',
  'returns_raw': 'data: typed calls, total, offset, next_offset, node_budget_exhausted. Exactly '
                 'one event_id/chunk_indices; child and character omissions explicit. Buffers '
                 'referenced without automatic export. Invalid event/chunk and missing structured '
                 'data fail. Each node includes object_path; continue a single chunk using '
                 'next_child_offset or next_value_offset.'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'event_id',
                  'chunk_indices',
                  'offset',
                  'limit',
                  'max_nodes',
                  'object_path',
                  'child_offset',
                  'value_offset'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_replay'],
                     'reason': 'Requires an owning live handle.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'type': 'string', 'minLength': 1},
                                  'event_id': {'type': 'integer', 'minimum': 1},
                                  'chunk_indices': {'type': 'array',
                                                    'minItems': 1,
                                                    'maxItems': 1024,
                                                    'items': {'type': 'integer', 'minimum': 0}},
                                  'offset': {'type': 'integer',
                                             'minimum': 0,
                                             'maximum': 2147483647,
                                             'default': 0},
                                  'limit': {'type': 'integer',
                                            'minimum': 1,
                                            'maximum': 200,
                                            'default': 50},
                                  'max_nodes': {'type': 'integer',
                                                'minimum': 1,
                                                'maximum': 16384,
                                                'default': 4096},
                                  'object_path': {'type': 'array',
                                                  'maxItems': 64,
                                                  'items': {'type': 'integer', 'minimum': 0}},
                                  'child_offset': {'type': 'integer', 'minimum': 0, 'default': 0},
                                  'value_offset': {'type': 'integer', 'minimum': 0, 'default': 0}},
                   'required': ['session_id'],
                   'additionalProperties': False,
                   'oneOf': [{'required': ['event_id'], 'not': {'required': ['chunk_indices']}},
                             {'required': ['chunk_indices'], 'not': {'required': ['event_id']}}]},
  'scope': 'replay',
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
]
