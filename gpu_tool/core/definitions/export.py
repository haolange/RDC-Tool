"""Definitions of the export.* operations."""

OPERATIONS = [
  {'name': 'export.buffer',
  'description': '将 buffer 内容导出到文件；这是统一的 buffer 落盘导出入口。',
  'parameter_raw': 'session_id (string): session_id (str)<br>buffer_id (string): buffer_id '
                   '(str)<br>output_path (string): output_path (str)<br>offset (integer, '
                   'optional): offset (int, 可选, 默认 0)<br>size (integer, optional): size (int, 可选)',
  'returns_raw': 'ok (bool)<br>data (dict): {saved_path}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'buffer_id', 'output_path', 'offset', 'size'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'buffer_id': {'description': 'buffer_id (str)', 'type': 'string'},
                                  'output_path': {'description': 'output_path (str)',
                                                  'type': 'string'},
                                  'offset': {'description': 'offset (int, 可选, 默认 0)',
                                             'type': 'integer',
                                             'minimum': 0},
                                  'size': {'description': 'size (int, 可选)',
                                           'type': 'integer',
                                           'minimum': 0}},
                   'required': ['session_id', 'buffer_id', 'output_path'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'output_path', 'access': 'write'}]},
  {'name': 'export.cbuffer_dump',
  'description': '导出当前 event 的常量缓冲数据（按 stage/slot 命名），支持结构化变量值。 解码不可得或原始字节仅覆盖前缀时partial=true，导出文件保留范围和错误。',
  'parameter_raw': "session_id (string): session_id (str)<br>output_dir (string): output_dir (str)<br>stages (array, optional): stages (list[str], 可选, 默认 ['vs','ps','cs'])<br>slots (array, optional): slots (list[int], 可选)<br>max_bytes (integer, optional): 每常量块输入字节上限，默认1048576；0表示该块不设上限，负数无效。预算或绑定范围不足完整反射块时不发布完整布局解码值。<br>include_raw (boolean, optional): include_raw (bool, 可选, 默认 false)<br>include_decoded (boolean, optional): include_decoded (bool, 可选, 默认 true)",
  'returns_raw': 'ok (bool)<br>data (dict): {dumped_paths, saved_files, failures, partial, stages, slots}; each stage/slot is handled independently and partial failures are recorded instead of blocking the whole request.<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选) input_coverage说明required_bytes、binding_bytes、byte_budget、permitted_bytes及complete_range_permitted；这不是原始字节回执。decode_status明确decoded/unavailable/raw_fallback，decode_input_bytes是传给解码器的长度。raw_fallback.byte_size为实际返回字节；truncated表示块读取不全，preview_bytes/preview_truncated另外限定hex_preview交付范围。预算不足、未绑定输入或未知范围不能解释成已观测零。',
  'param_names': ['session_id',
                  'output_dir',
                  'stages',
                  'slots',
                  'max_bytes',
                  'include_raw',
                  'include_decoded'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'output_dir': {'description': 'output_dir (str)',
                                                 'type': 'string'},
                                  'stages': {'description': 'stages (list[str], 可选, 默认 '
                                                            "['vs','ps','cs'])",
                                             'type': 'array',
                                             'items': {'type': 'string'}},
                                  'slots': {'description': 'slots (list[int], 可选)',
                                            'type': 'array',
                                            'items': {}},
                                  'max_bytes': {'description': '每常量块输入字节上限，默认1048576；0表示该块不设上限，负数无效。预算或绑定范围不足完整反射块时不发布完整布局解码值。', 'type': 'integer', 'minimum': 0},
                                  'include_raw': {'description': 'include_raw (bool, 可选, 默认 false)',
                                                  'type': 'boolean'},
                                  'include_decoded': {'description': 'include_decoded (bool, 可选, '
                                                                     '默认 true)',
                                                      'type': 'boolean'}},
                   'required': ['session_id', 'output_dir'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'output_dir', 'access': 'write'}]},
  {'name': 'export.mesh',
  'description': 'Export post-VS positions or explicit VS input position/normal/UV as Wavefront OBJ. Supports '
                 'float32 positions and triangle list/strip, line list or point list topology; '
                 'VS input attributes require float semantics in original input space; postvs remains positions only.',
  'parameter_raw': 'session_id (string), output_path (string), event_id (integer, optional), '
                   'format=obj, space=postvs|vs_input, include_attributes=false|true (true requires vs_input)',
  'returns_raw': 'JSON declares exported attributes. VS input with include_attributes=true exports v/vt/vn with matching face indices; postvs is positions only.<br>data: '
                 '{saved_path,export_format,space,include_attributes,resolved_event_id,vertex_count,primitive_count}. '
                 'Unsupported geometry produces mesh_export_unsupported; no placeholder file is '
                 'written.'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id', 'format', 'output_path', 'include_attributes', 'space'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'description': 'event_id (int, 可选)',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'format': {'type': 'string', 'enum': ['obj'], 'default': 'obj'},
                                  'output_path': {'description': 'output_path (str)',
                                                  'type': 'string'},
                                  'include_attributes': {'type': 'boolean',
                                                                                                                  'default': False},
                                  'space': {'type': 'string',
                                            'enum': ['postvs', 'vs_input'],
                                            'default': 'postvs'}},
                   'required': ['session_id', 'output_path'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'output_path', 'access': 'write'}]},
  {'name': 'export.screenshot',
  'description': '导出指定 event 的展示截图；Present 目标不可用时可能回退到事件输出纹理，并在 target_source、evidence_truth_level 和 summary_degraded_reasons 中标记。截图尺寸与坐标可能不同于源纹理，不能据此宣称最终 framebuffer；原生纹理取证需先核对目标 texture，再用 export.texture。',
  'parameter_raw': 'session_id (string): session_id (str)<br>target (object, optional): See '
                   'input_schema for constraints.<br>event_id (integer, optional): event_id (int, '
                   '可选): 指定 event 输出；缺省为当前 active event<br>output_path (string): output_path '
                   '(str)<br>file_format (string, optional): file_format (str, 可选, 默认 '
                   "'png')<br>include_alpha (boolean, optional): include_alpha (bool, 可选, 默认 "
                   'true)<br>overlay (string, optional): overlay (str, 可选): '
                   "'None'|'Drawcall'|'Wireframe'|'Overdraw'",
  'returns_raw': 'ok (bool)<br>data (dict): single export returns {artifact_path, saved_path, '
                 'image_path, meta, resolved_event_id, selected_formats, requested_formats, '
                 'recommended_formats, name_info, texture_format, chosen_output_slot, texture_id, '
                 'target_source, binding_truth_level, visual_truth_level, evidence_truth_level, '
                 'summary_degraded_reasons}; multi-format export returns {exports, saved_paths, '
                 'image_paths, resolved_event_id, selected_formats, requested_formats, '
                 'recommended_formats, name_info, texture_format, chosen_output_slot, texture_id, '
                 'target_source, binding_truth_level, visual_truth_level, evidence_truth_level, '
                 'summary_degraded_reasons}<br>artifacts (list)<br>error (dict|null): '
                 'target-resolution failure restores the prior event where possible and reports '
                 'failure_stage, replay_state_restored, restored_event_id and '
                 'artifact_write_attempted in error.details; missing or failed restoration '
                 'does not prove replay safety<br>meta '
                 '(dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'target',
                  'event_id',
                  'output_path',
                  'file_format',
                  'include_alpha',
                  'overlay'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'target': {'type': 'object',
                                             'properties': {'texture_id': {'type': 'string'},
                                                            'rt_index': {'type': 'integer',
                                                                         'minimum': 0}},
                                             'additionalProperties': False},
                                  'event_id': {'description': 'event_id (int, 可选): 指定 event '
                                                              '输出；缺省为当前 active event',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'output_path': {'description': 'output_path (str)',
                                                  'type': 'string'},
                                  'file_format': {'description': "file_format (str, 可选, 默认 'png')",
                                                  'type': 'string'},
                                  'include_alpha': {'description': 'include_alpha (bool, 可选, 默认 '
                                                                   'true)',
                                                    'type': 'boolean'},
                                  'overlay': {'description': 'overlay (str, 可选): '
                                                             "'None'|'Drawcall'|'Wireframe'|'Overdraw'",
                                              'type': 'string'}},
                   'required': ['session_id', 'output_path'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': 'measurement',
  'path_inputs': [{'name': 'output_path', 'access': 'write'}]},
  {'name': 'export.shader_bundle',
  'description': '导出当前 event 相关 shader 的 bundle；event-bound shader 绑定与 `pipeline.get_shader` / '
                 '`shader.get_disassembly` / `shader.get_reflection` / '
                 '`shader.edit_and_replace` 保持一致。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer, optional): '
                   'event_id (int, 可选)<br>output_dir (string): output_dir '
                   '(str)<br>disassembly_target (string, optional): auto（默认）或当前支持的精确反汇编 target；'
                   '可装配的 raw 工作文件使用 SPIR-V ASM 或 DXIL ASM，显式 target 失败不会改用展示视图。'
                   '<br>include_binaries (boolean, optional): include_binaries (bool, 可选, 默认 '
                   'true)<br>include_reflection (boolean, optional): include_reflection (bool, 可选, '
                   '默认 true)<br>include_disassembly (boolean, optional): include_disassembly '
                   '(bool, 可选, 默认 true)',
  'returns_raw': 'ok (bool)<br>data (dict): {output_dir, bundle_path, '
                 'resolved_event_id, disassembly_target, complete, failures}; bundle 的 disassembly export '
                 '包含实际 target、source_encoding、is_raw_spirv_asm、source_hash、edit_plan 及精确 UTF-8 文件 hash/大小；'
                 '显式 target 不匹配时标记 unavailable/complete=false，不保存替代展示文本。<br>artifacts (list)<br>error (dict|null): 当请求 event 没有可绑定 '
                 'shader 时，显式返回 `shader_bundle_empty`<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'event_id',
                  'output_dir',
                  'disassembly_target',
                  'include_binaries',
                  'include_reflection',
                  'include_disassembly'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'description': 'event_id (int, 可选)',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'output_dir': {'description': 'output_dir (str)',
                                                 'type': 'string'},
                                  'disassembly_target': {'description': 'auto（默认）或精确反汇编 target；raw 可装配文件用 SPIR-V ASM 或 DXIL ASM，不静默替换 target', 'type': 'string'},
                                  'include_binaries': {'description': 'include_binaries (bool, 可选, '
                                                                      '默认 true)',
                                                       'type': 'boolean'},
                                  'include_reflection': {'description': 'include_reflection (bool, '
                                                                        '可选, 默认 true)',
                                                         'type': 'boolean'},
                                  'include_disassembly': {'description': 'include_disassembly '
                                                                         '(bool, 可选, 默认 true)',
                                                          'type': 'boolean'}},
                   'required': ['session_id', 'output_dir'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'output_dir', 'access': 'write'}]},
  {'name': 'export.texture',
  'description': '导出纹理；省略 channels、remap、flip_y 时使用原生 SaveTexture，显式传入任一显示控制字段（即使 flip_y=false）则使用显示映射渲染，输出坐标可能不同于源纹理。',
  'parameter_raw': 'session_id (string): session_id (str)<br>texture_id (string): texture_id '
                   '(str)<br>subresource (object, optional): See input_schema for '
                   'constraints.<br>output_path (string): output_path (str)<br>file_format '
                   "(string, optional): file_format (str, 可选, 默认 'png'): canonical output format; "
                   "high precision formats such as 'hdr'/'exr' fail closed if "
                   'unavailable<br>channels (string, optional): 显示通道；原生导出须省略'
                   '<br>remap (object, optional): 显示映射；原生导出须省略'
                   '<br>flip_y (boolean, optional): 显示翻转；原生导出须省略，显式 false 也触发显示渲染',
  'returns_raw': 'ok (bool)<br>data (dict): {artifact_path, saved_path, meta, selected_formats, '
                 'requested_formats, recommended_formats, name_info, texture_format}; native PNG/JPG '
                 'meta includes export_method=SaveTexture and image_width/image_height read from the saved file; multi-format '
                 'export returns {exports, saved_paths, selected_formats, requested_formats, '
                 'recommended_formats}. Explicit HDR/EXR/DDS requests never silently downgrade to '
                 'PNG; unavailable encoders return ok=false with '
                 'format_encoder_unavailable/format_not_supported, requested_formats, '
                 'supported_formats, recommended_formats, actual_format, and '
                 'downgrade_allowed=false.<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'texture_id',
                  'subresource',
                  'output_path',
                  'file_format',
                  'channels',
                  'remap',
                  'flip_y'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'texture_id': {'description': 'texture_id (str)',
                                                 'type': 'string'},
                                  'subresource': {'type': 'object',
                                                  'properties': {'mip': {'type': 'integer',
                                                                         'minimum': 0},
                                                                 'slice': {'type': 'integer',
                                                                           'minimum': 0},
                                                                 'sample': {'type': 'integer',
                                                                            'minimum': 0}},
                                                  'additionalProperties': False},
                                  'output_path': {'description': 'output_path (str)',
                                                  'type': 'string'},
                                  'file_format': {'description': "file_format (str, 可选, 默认 'png'): "
                                                                 'canonical output format; high '
                                                                 'precision formats such as '
                                                                 "'hdr'/'exr' fail closed if "
                                                                 'unavailable',
                                                  'type': 'string'},
                                  'channels': {'description': '显示通道；原生 SaveTexture 导出须省略',
                                               'type': 'string'},
                                  'remap': {'description': '显示映射；原生 SaveTexture 导出须省略',
                                            'type': 'object'},
                                  'flip_y': {'description': '显示翻转；原生 SaveTexture 导出须省略，显式 false 也触发显示渲染',
                                             'type': 'boolean'}},
                   'required': ['session_id', 'texture_id', 'output_path'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': 'measurement',
  'path_inputs': [{'name': 'output_path', 'access': 'write'}]},
]
