"""Definitions of the buffer.* operations."""

OPERATIONS = [
  {'name': 'buffer.get_data',
  'description': '读取 buffer 的原始字节数据（默认保存到文件以避免 JSON 过大）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>buffer_id (string): buffer_id '
                   '(str)<br>offset (integer): offset (int, 可选, 默认 0)<br>size (integer): size '
                   '(int, 可选): 读取字节数；缺省为 buffer 末尾<br>output_path (string): output_path (str, 可选): '
                   '若提供则写入该文件，否则写入临时 artifact 文件<br>as_base64 (boolean): as_base64 (bool, 可选, 默认 '
                   'false): 小数据可直接 base64 返回<br>state (string): Recorded frame-initial contents or '
                   'current/requested event; reads restore the original replay event.<br>event_id '
                   '(integer): Current-state event to read; mutually exclusive with '
                   'capture_initial.',
  'returns_raw': 'data: resource identity, byte_size, state, resolved_event_id, restored_event_id, '
                 'replay_state_restored=true, initial_provenance; base64 when requested (1 MiB '
                 'limit, no automatic artifact), otherwise explicit output/artifact. Initial '
                 'provenance unavailable, failed/incomplete read and restoration failure are '
                 'distinct errors. Restoration failure requires closing and reopening the session.'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'buffer_id',
                  'offset',
                  'size',
                  'output_path',
                  'as_base64',
                  'state',
                  'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'buffer_id': {'description': 'buffer_id (str)', 'type': 'string'},
                                  'offset': {'description': 'offset (int, 可选, 默认 0)',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'size': {'description': 'size (int, 可选): 读取字节数；缺省为 buffer 末尾',
                                           'type': 'integer',
                                           'minimum': 0},
                                  'output_path': {'description': 'output_path (str, 可选): '
                                                                 '若提供则写入该文件，否则写入临时 artifact 文件',
                                                  'type': 'string'},
                                  'as_base64': {'description': 'as_base64 (bool, 可选, 默认 false): '
                                                               '小数据可直接 base64 返回',
                                                'type': 'boolean'},
                                  'state': {'type': 'string',
                                            'enum': ['current', 'capture_initial'],
                                            'default': 'current',
                                            'description': 'Recorded frame-initial contents or '
                                                           'current/requested event; reads restore '
                                                           'the original replay event.'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 1,
                                               'description': 'Current-state event to read; '
                                                              'mutually exclusive with '
                                                              'capture_initial.'}},
                   'required': ['session_id', 'buffer_id'],
                   'additionalProperties': False,
                   'not': {'required': ['state', 'event_id'],
                           'properties': {'state': {'enum': ['capture_initial']}}}},
  'scope': 'replay',
  'effects': ['replay_position_temporary', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'output_path', 'access': 'write'}]},
  {'name': 'buffer.get_structured_data',
  'description': '按结构化布局解码 buffer 内容（适用于 StructuredBuffer/SSBO/顶点数据等）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>buffer_id (string): buffer_id '
                   '(str)<br>layout (object): layout (dict): 结构体布局定义，例如 {stride, '
                   'fields:[{name,type,offset,count?}]}<br>offset (integer, optional): offset '
                   '(int, 可选, 默认 0)<br>count (integer, optional): count (int, 可选): '
                   '解码元素个数<br>max_elements (integer, optional): max_elements (int, 可选, 默认 '
                   '4096)<br>size (integer, optional): See input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {elements}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'buffer_id', 'layout', 'offset', 'count', 'max_elements', 'size'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'buffer_id': {'description': 'buffer_id (str)', 'type': 'string'},
                                  'layout': {'type': 'object',
                                             'properties': {'stride': {'type': 'integer',
                                                                       'minimum': 1},
                                                            'fields': {'type': 'array',
                                                                       'items': {'type': 'object',
                                                                                 'properties': {'name': {'type': 'string'},
                                                                                                'type': {'type': 'string',
                                                                                                         'enum': ['u8',
                                                                                                                  'i8',
                                                                                                                  'u16',
                                                                                                                  'i16',
                                                                                                                  'u32',
                                                                                                                  'i32',
                                                                                                                  'f32']},
                                                                                                'offset': {'type': 'integer',
                                                                                                           'minimum': 0},
                                                                                                'count': {'type': 'integer',
                                                                                                          'minimum': 1}},
                                                                                 'required': ['name',
                                                                                              'type',
                                                                                              'offset'],
                                                                                 'additionalProperties': False}}},
                                             'required': ['stride', 'fields'],
                                             'additionalProperties': False},
                                  'offset': {'description': 'offset (int, 可选, 默认 0)',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'count': {'description': 'count (int, 可选): 解码元素个数',
                                            'type': 'integer'},
                                  'max_elements': {'description': 'max_elements (int, 可选, 默认 4096)',
                                                   'type': 'integer'},
                                  'size': {'type': 'integer', 'minimum': 0}},
                   'required': ['session_id', 'buffer_id', 'layout'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'buffer.search_pattern',
  'description': '在 buffer 内搜索字节模式（适用于查找 magic number、NaN pattern、特定 id）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>buffer_id (string): buffer_id '
                   "(str)<br>pattern (string): pattern (str): 支持 hex 字符串（如 'FF 00 ?? 7F'）或 "
                   'base64<br>offset (integer, optional): offset (int, 可选, 默认 0)<br>size (integer, '
                   'optional): size (int, 可选)<br>max_results (integer, optional): max_results '
                   '(int, 可选, 默认 256)',
  'returns_raw': 'ok (bool)<br>data (dict): {matches}<br>artifacts (list)<br>error '
                 '(dict|null): Invalid query flags, range bounds or regex are rejected before replay access. '
                 'validation with failure_stage=validate_query, effects_attempted=false and context_preserved=true '
                 'requires no native effects and unchanged replay, event, replacements and affected records; '
                 'otherwise runtime without that proof.<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'buffer_id', 'pattern', 'offset', 'size', 'max_results'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'buffer_id': {'description': 'buffer_id (str)', 'type': 'string'},
                                  'pattern': {'description': "pattern (str): 支持 hex 字符串（如 'FF 00 "
                                                             "?? 7F'）或 base64",
                                              'type': 'string'},
                                  'offset': {'description': 'offset (int, 可选, 默认 0)',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'size': {'description': 'size (int, 可选)',
                                           'type': 'integer',
                                           'minimum': 0},
                                  'max_results': {'description': 'max_results (int, 可选, 默认 256)',
                                                  'type': 'integer'}},
                   'required': ['session_id', 'buffer_id', 'pattern'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
]
