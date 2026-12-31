"""Definitions of the texture.* operations."""

OPERATIONS = [
  {'name': 'texture.compute_stats',
  'description': '用于计算纹理的统计量，包括均值 (mean)、标准差 (stddev)、NaN/Inf 计数以及 0/1 占比等，以便进行快速的健全性检查 (sanity '
                 'check)。',
  'parameter_raw': 'session_id (string): session_id (str)<br>texture_id (string): texture_id '
                   '(str)<br>mip (integer, optional): mip (int, 可选, 默认 0)<br>slice (integer, '
                   'optional): slice (int, 可选, 默认 0)<br>sample (integer, optional): sample (int, '
                   '可选, 默认 0)<br>stride (integer, optional): stride (int, 可选, 默认 1)<br>event_id '
                   '(integer, optional): Replay event; omitted uses the owning session current '
                   'event.',
  'returns_raw': 'data: {stats: {min,max,mean,nan_count,inf_count,channels}, resolved_event_id,texture_id,target_metadata, binding_truth_level, evidence_truth_level, summary_degraded_reasons}. Channel min/max exclude non-finite samples; all-nonfinite channels have null min/max. Unsupported packed/compressed formats fail explicitly.<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'texture_id', 'mip', 'slice', 'sample', 'stride', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'texture_id': {'description': 'texture_id (str)',
                                                 'type': 'string'},
                                  'mip': {'description': 'mip (int, 可选, 默认 0)',
                                          'type': 'integer',
                                          'minimum': 0},
                                  'slice': {'description': 'slice (int, 可选, 默认 0)',
                                            'type': 'integer',
                                            'minimum': 0},
                                  'sample': {'description': 'sample (int, 可选, 默认 0)',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'stride': {'description': 'stride (int, 可选, 默认 1)',
                                             'type': 'integer'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'texture_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'texture.diff',
  'description': '用于对比两张纹理 (要求尺寸相同且格式可转换)，并输出差异图以及各项指标，如峰值信噪比 (PSNR)、最大绝对误差 (max error) 和均方误差 '
                 '(mean squared error)。',
  'parameter_raw': 'session_id (string): session_id (str)<br>tex_a (object): See input_schema for '
                   'constraints.<br>tex_b (object): See input_schema for constraints.<br>metric '
                   "(array, optional): metric (list[str], 可选): 指标列表，可选 ['max_abs', 'mse', "
                   "'psnr']<br>event_id (integer, optional): See input_schema for constraints.",
  'returns_raw': 'data: {diff: '
                 '{mse,max_abs,psnr,identical,psnr_peak,psnr_status},event_a,event_b}. Identical '
                 'samples return psnr=null and psnr_status=infinite. Mismatched shapes or '
                 'non-finite samples fail. No files are created.'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'tex_a', 'tex_b', 'metric', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'tex_a': {'type': 'object',
                                            'properties': {'texture_id': {'type': 'string'},
                                                           'subresource': {'type': 'object',
                                                                           'properties': {'mip': {'type': 'integer',
                                                                                                  'minimum': 0},
                                                                                          'slice': {'type': 'integer',
                                                                                                    'minimum': 0},
                                                                                          'sample': {'type': 'integer',
                                                                                                     'minimum': 0}},
                                                                           'additionalProperties': False},
                                                           'event_id': {'type': 'integer',
                                                                        'minimum': 0}},
                                            'required': ['texture_id'],
                                            'additionalProperties': False},
                                  'tex_b': {'type': 'object',
                                            'properties': {'texture_id': {'type': 'string'},
                                                           'subresource': {'type': 'object',
                                                                           'properties': {'mip': {'type': 'integer',
                                                                                                  'minimum': 0},
                                                                                          'slice': {'type': 'integer',
                                                                                                    'minimum': 0},
                                                                                          'sample': {'type': 'integer',
                                                                                                     'minimum': 0}},
                                                                           'additionalProperties': False},
                                                           'event_id': {'type': 'integer',
                                                                        'minimum': 0}},
                                            'required': ['texture_id'],
                                            'additionalProperties': False},
                                  'metric': {'description': 'metric (list[str], 可选): 指标列表，可选 '
                                                            "['max_abs', 'mse', 'psnr']",
                                             'type': 'array',
                                             'items': {'type': 'string'}},
                                  'event_id': {'type': 'integer', 'minimum': 0}},
                   'required': ['session_id', 'tex_a', 'tex_b'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'texture.get_data',
  'description': '用于读取纹理子资源的数值 readback 容器。默认返回 `.npz` artifact，供后续统计、像素分析或离线数值处理；它不是图片导出接口。',
  'parameter_raw': 'session_id (string): session_id (str)<br>texture_id (string): texture_id '
                   '(str): 纹理资源 ID<br>event_id (integer): Current-state event to read; mutually '
                   'exclusive with capture_initial.<br>subresource (object): '
                   'subresource<br>output_path (string): output_path (str, 可选): 若提供则必须使用 `.npz` '
                   '扩展名<br>as_base64 (boolean): as_base64 (bool, 可选): 同时返回 `.npz` 容器的 base64 '
                   '文本<br>context_id (string): context_id (str, optional): choose the context to '
                   'use; defaults to the current daemon context<br>state (string): Recorded '
                   'frame-initial contents or current/requested event; reads restore the original '
                   'replay event.<br>representation (string): Numeric NPZ or original packed raw '
                   'bytes (.bin); raw supports depth/compressed formats without numeric decoding.',
  'returns_raw': 'data: texture_id, stats, content_kind, container_format, target_metadata, byte_size, state, resolved_event_id, restored_event_id, '
                 'replay_state_restored=true, initial_provenance; base64 when requested (1 MiB '
                 'limit, no automatic artifact), otherwise artifact_path and saved_path. Initial '
                 'provenance unavailable, failed/incomplete read and restoration failure are '
                 'distinct errors. Restoration failure requires closing and reopening the session.'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'texture_id',
                  'event_id',
                  'subresource',
                  'output_path',
                  'as_base64',
                  'context_id',
                  'state',
                  'representation'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'texture_id': {'description': 'texture_id (str): 纹理资源 ID',
                                                 'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 1,
                                               'description': 'Current-state event to read; '
                                                              'mutually exclusive with '
                                                              'capture_initial.'},
                                  'subresource': {'type': 'object',
                                                  'properties': {'mip': {'type': 'integer',
                                                                         'minimum': 0},
                                                                 'slice': {'type': 'integer',
                                                                           'minimum': 0},
                                                                 'sample': {'type': 'integer',
                                                                            'minimum': 0}},
                                                  'additionalProperties': False},
                                  'output_path': {'description': 'output_path (str, 可选): 若提供则必须使用 '
                                                                 '`.npz` 扩展名',
                                                  'type': 'string'},
                                  'as_base64': {'description': 'as_base64 (bool, 可选): 同时返回 `.npz` '
                                                               '容器的 base64 文本',
                                                'type': 'boolean'},
                                  'context_id': {'description': 'context_id (str, optional): '
                                                                'choose the context to use; '
                                                                'defaults to the current daemon '
                                                                'context',
                                                 'type': 'string'},
                                  'state': {'type': 'string',
                                            'enum': ['current', 'capture_initial'],
                                            'default': 'current',
                                            'description': 'Recorded frame-initial contents or '
                                                           'current/requested event; reads restore '
                                                           'the original replay event.'},
                                  'representation': {'type': 'string',
                                                     'enum': ['numeric', 'raw'],
                                                     'default': 'numeric',
                                                     'description': 'Numeric NPZ or original '
                                                                    'packed raw bytes (.bin); raw '
                                                                    'supports depth/compressed '
                                                                    'formats without numeric '
                                                                    'decoding.'}},
                   'required': ['session_id', 'texture_id'],
                   'additionalProperties': False,
                   'not': {'required': ['state', 'event_id'],
                           'properties': {'state': {'enum': ['capture_initial']}}}},
  'scope': 'replay',
  'effects': ['replay_position_temporary', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'output_path', 'access': 'write'}]},
  {'name': 'texture.get_histogram',
  'description': '用于计算纹理子资源的直方图。',
  'parameter_raw': 'session_id (string): session_id (str)<br>texture_id (string): texture_id '
                   '(str)<br>mip (integer, optional): mip (int, 可选, 默认 0)<br>slice (integer, '
                   'optional): slice (int, 可选, 默认 0)<br>channels (string, optional): channels '
                   "(str, 可选, 默认 'r')<br>bins (integer, optional): bins (int, 可选, 默认 256)<br>range "
                   '(object, optional): range (dict, 可选): 包含 {min, max} (如果缺省则自动计算)<br>event_id '
                   '(integer, optional): Replay event; omitted uses the owning session current '
                   'event.<br>sample (integer, optional): See input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {histogram: {<channel>: {bins, edges}}, resolved_event_id}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'texture_id',
                  'mip',
                  'slice',
                  'channels',
                  'bins',
                  'range',
                  'event_id',
                  'sample'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'texture_id': {'description': 'texture_id (str)',
                                                 'type': 'string'},
                                  'mip': {'description': 'mip (int, 可选, 默认 0)',
                                          'type': 'integer',
                                          'minimum': 0},
                                  'slice': {'description': 'slice (int, 可选, 默认 0)',
                                            'type': 'integer',
                                            'minimum': 0},
                                  'channels': {'description': "channels (str, 可选, 默认 'r')",
                                               'type': 'string'},
                                  'bins': {'description': 'bins (int, 可选, 默认 256)',
                                           'type': 'integer'},
                                  'range': {'description': 'range (dict, 可选): 包含 {min, max} '
                                                           '(如果缺省则自动计算)',
                                            'type': 'object'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'sample': {'type': 'integer', 'minimum': 0}},
                   'required': ['session_id', 'texture_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'texture.get_pixel_history',
  'description': '用于获取当前活动事件 (active event) 下某个像素的历史信息，即哪些绘制调用 (drawcall) 或调度 (dispatch) 影响了该像素。',
  'parameter_raw': 'session_id (string): session_id (str)<br>texture_id (string, optional): '
                   'texture_id (str): 通常为当前渲染目标 (RT)<br>x (integer): x (int)<br>y (integer): y '
                   '(int)<br>mip (integer, optional): mip (int, 可选, 默认 0)<br>slice (integer, '
                   'optional): slice (int, 可选, 默认 0)<br>sample (integer, optional): sample (int, '
                   '可选, 默认 0)<br>include_shaders (boolean, optional): include_shaders (bool, 可选, '
                   '默认 true)<br>target (object, optional): See input_schema for '
                   'constraints.<br>event_id (integer, optional): Replay event; omitted uses the '
                   'owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {history, history_bindings, history_bindings_status, resolved_event_id, texture_id, target_metadata, binding_truth_level, evidence_truth_level, view_format, summary_degraded_reasons}. When include_shaders is true, history_bindings contains shader and output-target bindings or an explicit error per writer event; top-level binding truth applies to resolved_event_id. Each history item preserves native validity, format-aware color_rgba, depth and stencil. TYPELESS uses the unique view bound at the requested event; without one, value_interpretation=raw_unsigned_integer and interpretation_note explicitly marks the raw values. Non-finite channels are null and listed in non_finite_channels; missing or invalid values are explicit. pre_mod is unavailable for non-first fragments. shader_out is native fragment output, not shader input; depth is ModificationValue.depth. Validity does not prove bit-exact FragCoord.z, invocation correspondence, or a numerical error bound; reconstructed depth-test flags and quantization do not supply that bound. Vulkan images used as both input and output attachments without input-attachment usage at any capture event return pixel_history_unsupported_input_attachment after replay position restoration.<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'texture_id',
                  'x',
                  'y',
                  'mip',
                  'slice',
                  'sample',
                  'include_shaders',
                  'target',
                  'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'texture_id': {'description': 'texture_id (str): 通常为当前渲染目标 (RT)',
                                                 'type': 'string'},
                                  'x': {'description': 'x (int)', 'type': 'integer', 'minimum': 0},
                                  'y': {'description': 'y (int)', 'type': 'integer', 'minimum': 0},
                                  'mip': {'description': 'mip (int, 可选, 默认 0)',
                                          'type': 'integer',
                                          'minimum': 0},
                                  'slice': {'description': 'slice (int, 可选, 默认 0)',
                                            'type': 'integer',
                                            'minimum': 0},
                                  'sample': {'description': 'sample (int, 可选, 默认 0)',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'include_shaders': {'description': 'include_shaders (bool, 可选, '
                                                                     '默认 true)',
                                                      'type': 'boolean'},
                                  'target': {'type': 'object',
                                             'properties': {'texture_id': {'type': 'string'},
                                                            'rt_index': {'type': 'integer',
                                                                         'minimum': 0}},
                                             'additionalProperties': False},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'x', 'y'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'texture.get_pixel_value',
  'description': '用于读取纹理在指定像素坐标处的值。该值将自动按照纹理格式解码为 float4 或 int4。Event ID 可能稀疏；比较前一事件时须先从 action tree 确认实际 event_id，不能用当前 ID 减一猜测。',
  'parameter_raw': 'session_id (string): session_id (str)<br>texture_id (string): texture_id '
                   '(str)<br>x (integer): x (int)<br>y (integer): y (int)<br>mip (integer, '
                   'optional): mip (int, 可选, 默认 0)<br>slice (integer, optional): slice (int, 可选, '
                   '默认 0)<br>sample (integer, optional): sample (int, 可选, 默认 0)<br>as_type '
                   "(string, optional): as_type (str, 可选, 默认 'float'): 返回值类型，可选 'float', 'uint', "
                   "'int'<br>event_id (integer, optional): Replay event from the action tree; IDs may be sparse; omitted uses the owning "
                   'session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {pixel: {x, y, event_id, texture_id, r, g, b, a, value_type, has_nan, has_inf, r_uint, g_uint, b_uint, a_uint}, resolved_event_id, texture_id, target_metadata, binding_truth_level, evidence_truth_level, summary_degraded_reasons}<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'texture_id',
                  'x',
                  'y',
                  'mip',
                  'slice',
                  'sample',
                  'as_type',
                  'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'texture_id': {'description': 'texture_id (str)',
                                                 'type': 'string'},
                                  'x': {'description': 'x (int)', 'type': 'integer', 'minimum': 0},
                                  'y': {'description': 'y (int)', 'type': 'integer', 'minimum': 0},
                                  'mip': {'description': 'mip (int, 可选, 默认 0)',
                                          'type': 'integer',
                                          'minimum': 0},
                                  'slice': {'description': 'slice (int, 可选, 默认 0)',
                                            'type': 'integer',
                                            'minimum': 0},
                                  'sample': {'description': 'sample (int, 可选, 默认 0)',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'as_type': {'description': "as_type (str, 可选, 默认 'float'): "
                                                             "返回值类型，可选 'float', 'uint', 'int'",
                                              'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'texture_id', 'x', 'y'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'texture.get_region_values',
  'description': '用于读取纹理中一个矩形区域内的像素值，常用于局部统计分析、查找 NaN 或 Inf 值。',
  'parameter_raw': 'session_id (string): session_id (str)<br>texture_id (string): texture_id '
                   '(str)<br>rect (object): rect (dict): 包含 {x, y, w, h}<br>mip (integer, '
                   'optional): mip (int, 可选, 默认 0)<br>slice (integer, optional): slice (int, 可选, '
                   '默认 0)<br>sample (integer, optional): sample (int, 可选, 默认 0)<br>stride '
                   '(integer, optional): stride (int, 可选, 默认 1): 采样步长，大于 1 可降低处理成本<br>as_type '
                   "(string, optional): as_type (str, 可选, 默认 'float')<br>event_id (integer, "
                   'optional): Replay event; omitted uses the owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {values, values_status, inline_value_limit, values_path, stats, resolved_event_id, texture_id, target_metadata, binding_truth_level, evidence_truth_level, summary_degraded_reasons}<br>values 为 stride/as_type 后完整嵌套数值数组，最多256标量；values_status=complete；超限为values=null/omitted_limit，不截断或伪造空列表。完整同数组仍导出NPZ到values_path。stats反映同一采样数组，含shape/dtype/stride、总体与逐rgba通道有限值min/max/mean和nan/inf_count；TYPELESS 按查询事件绑定的唯一 view 格式解码；没有唯一 view 时保留原始无符号整数并在 stats 标注，忽略 as_type。确定性解码失败在恢复原事件后返回 texture_readback_decode_failed。通道指解码数组分量，不证明纹理存在物理alpha。非有限值使用NaN/Infinity/-Infinity字符串，不转成0。<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'texture_id',
                  'rect',
                  'mip',
                  'slice',
                  'sample',
                  'stride',
                  'as_type',
                  'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'texture_id': {'description': 'texture_id (str)',
                                                 'type': 'string'},
                                  'rect': {'description': 'rect (dict): 包含 {x, y, w, h}',
                                           'type': 'object'},
                                  'mip': {'description': 'mip (int, 可选, 默认 0)',
                                          'type': 'integer',
                                          'minimum': 0},
                                  'slice': {'description': 'slice (int, 可选, 默认 0)',
                                            'type': 'integer',
                                            'minimum': 0},
                                  'sample': {'description': 'sample (int, 可选, 默认 0)',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'stride': {'description': 'stride (int, 可选, 默认 1): 采样步长，大于 1 '
                                                            '可降低处理成本',
                                             'type': 'integer'},
                                  'as_type': {'description': "as_type (str, 可选, 默认 'float')",
                                              'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'texture_id', 'rect'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'texture.render_overlay',
  'description': '用于将叠加层 (overlay) 渲染到纹理上并导出，例如绘制调用高亮、线框、视口/裁剪 (viewport/scissor) 或过度绘制 (quad '
                 'overdraw) 等。',
  'parameter_raw': 'session_id (string): session_id (str)<br>texture_id (string): texture_id '
                   "(str)<br>overlay (string): overlay (str): 叠加层类型，可选 'None', 'Drawcall', "
                   "'Wireframe', 'ViewportScissor', 'Overdraw'<br>event_id (integer, optional): "
                   'event_id (int, 可选): 叠加层关联的事件 ID<br>output_path (string, optional): output_path '
                   '(str, 可选)<br>image_format (string, optional): image_format (str, 可选, 默认 '
                   "'png')<br>channels (string, optional): See input_schema for "
                   'constraints.<br>file_format (string, optional): See input_schema for '
                   'constraints.<br>flip_y (boolean, optional): See input_schema for '
                   'constraints.<br>include_alpha (boolean, optional): See input_schema for '
                   'constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {image_path, image_mapping, artifact_path, saved_path, name_info, texture_format, resolved_event_id, texture_id, target_source, binding_truth_level, visual_truth_level, evidence_truth_level, summary_degraded_reasons}. image_mapping reports native source_size, effective_scale, image-space content_rect and flip_y, or an unavailable reason when dimensions are missing.<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'texture_id',
                  'overlay',
                  'event_id',
                  'output_path',
                  'image_format',
                  'channels',
                  'file_format',
                  'flip_y',
                  'include_alpha'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'texture_id': {'description': 'texture_id (str)',
                                                 'type': 'string'},
                                  'overlay': {'description': "overlay (str): 叠加层类型，可选 'None', "
                                                             "'Drawcall', 'Wireframe', "
                                                             "'ViewportScissor', 'Overdraw'",
                                              'type': 'string'},
                                  'event_id': {'description': 'event_id (int, 可选): 叠加层关联的事件 ID',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'output_path': {'description': 'output_path (str, 可选)',
                                                  'type': 'string'},
                                  'image_format': {'description': 'image_format (str, 可选, 默认 '
                                                                  "'png')",
                                                   'type': 'string'},
                                  'channels': {'type': 'string'},
                                  'file_format': {'type': 'string'},
                                  'flip_y': {'type': 'boolean'},
                                  'include_alpha': {'type': 'boolean'}},
                   'required': ['session_id', 'texture_id', 'overlay'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'output_path', 'access': 'write'}]},
]
