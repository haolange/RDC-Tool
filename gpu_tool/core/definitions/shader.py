"""Definitions of the shader.* operations."""

OPERATIONS = [
  {'name': 'shader.compile',
  'description': '通过当前 replay controller 的 BuildTargetShader 独立构建 shader，不替换资源；raw SPIR-V ASM 使用 spirv-as，DXIL ASM 使用 DXC 装配并校验签名。返回原生构建 ID 与明确区分的构建输入/读回制品。'
                 '带 `diff_text` 或 `ops` 时改为补丁预览：对 `event_id` + `stage` 当前绑定的 shader 按 `shader.edit_and_replace` 的同一解析与补丁路径生成补丁后源码并构建，然后释放构建结果、不调用 ReplaceResource；'
                 '返回 source_before/source_after/patch_diff 与构建输入制品及两份源码 hash，用于在干预前审计补丁（如只加注释的 sham 对照）。',
  'parameter_raw': 'source_text (string, optional): source_text (str, 可选): inline HLSL/GLSL/SPIR-V ASM '
                   'source text<br>source_path (string, optional): source_path (str, 可选): shader '
                   'source file path; file directory is added to include_dirs<br>stage (string): '
                   'stage (str)<br>entry (string): entry (str)<br>target (string): target (str): '
                   "e.g. 'vs_6_6'/'ps_6_6' or 'spirv1.6'<br>source_encoding (string, optional): "
                   'source_encoding (str, 可选): hlsl/glsl/spirvasm/dxilasm; native DXIL/DXBC text is not accepted '
                   'as source<br>defines (object, optional): defines (dict, 可选)<br>include_dirs '
                   '(array, optional): include_dirs (list[str], 可选)<br>additional_args (array, '
                   'optional): additional_args (list[str], 可选)<br>output_path (string, optional): '
                   'output_path (str, 可选)<br>diff_text / ops / source_target / expected_source_hash: patch preview of the bound shader, '
                   'same meaning as shader.edit_and_replace<br>session_id (string): See input_schema for '
                   'constraints.<br>event_id (integer, optional): Replay event; omitted uses the '
                   'owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): patch preview returns {session_id, status=built|noop, resolved_event_id, stage, '
                 'original_shader_id, original_shader_hash, patched_source_hash, messages, compile{encoding, disassembly_target, '
                 'entry_point, compile_flags, build_input}, edit_plan, artifacts{source_before, source_after, patch_diff, build_input?}}; '
                 'a read-only source target rejects with shader_source_target_read_only like edit_and_replace; '
                 'otherwise {session_id, shader_id, entry, target, stage, '
                 'source_kind, resolved_source_path, include_dirs, source_encoding, build_encoding, build_input, '
                 'supported_source_encodings, runtime_replacement_supported, '
                 'runtime_replacement_reason, messages, compiler_messages, edit_plan, saved_path?, '
                 'artifact_path?, byte_size?, artifact_kind?}<br>artifacts (list)<br>error (dict|null): compile '
                 'validation/build failures include source_kind, resolved_source_path, '
                 'include_dirs, entry, target, and failure_stage. Unsupported source encoding '
                 'returns shader_compile_encoding_unsupported. Prebuild rejection/assembly failure returns effects_attempted=false, context_preserved=true; native build failures do not. Assembled SPIR-V and validated DXIL artifacts are build inputs, not device code. '
                 'Native DXIL/DXBC disassembly remains read-only.<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['source_text',
                  'source_path',
                  'stage',
                  'entry',
                  'target',
                  'source_encoding',
                  'defines',
                  'include_dirs',
                  'additional_args',
                  'output_path',
                  'diff_text',
                  'ops',
                  'source_target',
                  'expected_source_hash',
                  'session_id',
                  'event_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'source_text': {'description': 'source_text (str, 可选): inline '
                                                                 'HLSL/GLSL/SPIR-V ASM source text',
                                                  'type': 'string'},
                                  'source_path': {'description': 'source_path (str, 可选): shader '
                                                                 'source file path; file directory '
                                                                 'is added to include_dirs',
                                                  'type': 'string'},
                                  'stage': {'description': 'Use canonical shader stage: vs, hs, ds, gs, ps, cs, ms, or as. Pixel shader is ps.',
                                            'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']},
                                  'entry': {'description': 'entry (str)', 'type': 'string'},
                                  'target': {'description': "target (str): e.g. 'vs_6_6'/'ps_6_6' "
                                                            "or 'spirv1.6'",
                                             'type': 'string'},
                                  'source_encoding': {'description': 'source_encoding (str, 可选): '
                                                                     'hlsl/glsl/spirvasm/dxilasm; '
                                                                     'native DXIL/DXBC text is not '
                                                                     'accepted as source',
                                                      'type': 'string'},
                                  'defines': {'description': 'defines (dict, 可选)',
                                              'type': 'object'},
                                  'include_dirs': {'description': 'include_dirs (list[str], 可选)',
                                                   'type': 'array',
                                                   'items': {'type': 'string'}},
                                  'additional_args': {'description': 'additional_args (list[str], '
                                                                     '可选)',
                                                      'type': 'array',
                                                      'items': {'type': 'string'}},
                                  'output_path': {'description': 'output_path (str, 可选)',
                                                  'type': 'string'},
                                  'diff_text': {'type': 'string', 'description': 'Unified diff against the bound shader source at event_id + stage; builds the patched source without replacing it.'},
                                  'ops': {'type': 'array', 'items': {'type': 'object'}, 'description': 'Structured patch ops, as in shader.edit_and_replace; builds the patched source without replacing it.'},
                                  'source_target': {'type': 'string', 'description': 'Disassembly target to patch, as in shader.edit_and_replace.'},
                                  'expected_source_hash': {'type': 'string', 'description': 'SHA-256 of the bound shader source; a mismatch rejects before building.'},
                                  'session_id': {'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'stage'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'source_path', 'access': 'read'},
                  {'name': 'include_dirs', 'access': 'read_directory'},
                  {'name': 'output_path', 'access': 'write'}]},
  {'name': 'shader.edit_and_replace',
  'description': '在当前 Replay Session 中替换 shader；支持 `event_id + stage` 与 `event_id + stage + '
                 'shader_id` 两种入口，显式 `shader_id` 会优先作为绑定 identity 校验。',
  'parameter_raw': 'session_id (string): session_id (str)<br>stage (string): stage '
                   '(str)<br>event_id (integer, optional): event_id (int, 可选)<br>shader_id '
                   '(string, optional): shader_id (str, 可选): expected bound shader identity<br>ops '
                   '(array, optional): ops (list, 可选): structured patch ops; for SPIR-V ASM, '
                   'force_full_precision removes RelaxedPrecision decorations only for '
                   'the IDs listed in variables; an empty variables list applies to all '
                   'RelaxedPrecision decorations<br>source_text '
                   '(string, optional): source_text (str, 可选): full replacement source '
                   'text<br>source_path (string, optional): source_path (str, 可选): full '
                   'replacement source file path<br>entry (string, optional): entry (str, required '
                   'for full HLSL/GLSL replacement unless reflection provides it)<br>target '
                   '(string, optional): target (str, required for full HLSL/GLSL replacement, e.g. '
                   'ps_6_6)<br>source_encoding (string, optional): source_encoding (str, 可选, e.g. '
                   'hlsl/glsl/spirvasm/dxilasm)<br>diff_text (string, optional): diff_text (str, '
                   '可选)<br>emit_patch_artifacts (boolean, optional): emit_patch_artifacts (bool, '
                   '可选)<br>output_dir (string, optional): output_dir (str, '
                   '可选)<br>expected_source_hash (string, optional): See input_schema for '
                   'constraints.<br>include_dirs (array, optional): See input_schema for '
                   'constraints.<br>intent (string, optional): See input_schema for '
                   'constraints.<br>max_diff_ops (integer, optional): See input_schema for '
                   'constraints.<br>preserve_outputs (boolean, optional): See input_schema for '
                   'constraints.<br>replacement_id (string, optional): See input_schema for '
                   'constraints.<br>source_target (string, optional): See input_schema for '
                   'constraints.',
  'returns_raw': "ok (bool)<br>data (dict): {replacement_id, status='applied'|'noop', "
                 'resolved_event_id, messages, edit_plan, replacement{edit_plan, compile{encoding, '
                 'disassembly_target, entry_point, compile_flags, build_input}, artifacts{source_before, '
                 'source_after, patch_diff, build_input}}}<br>build_input (dict): exact bytes passed '
                 'to BuildTargetShader, linked to original_shader_id and returned target_shader_id; '
                 'status=available includes sha256, byte_size, encoding, byte_kind, and spirv_header. '
                 'A binary SPIR-V input exposes the observed header id_bound when valid; source text '
                 'does not imply compiled output or a bound. device_binary_observed=false: this is '
                 'submitted build input, not device ISA or native shader readback. No-op has unavailable '
                 'build input; failed builds do not report an applied target.<br>artifacts (list): when '
                 'emit_patch_artifacts=true or output_dir is provided, includes before/after/diff text '
                 'and exact build-input bytes when a build occurred (.spv for SPIR-V modules, .txt '
                 'for source text); no artifact request causes no extra persistence<br>error '
                 '(dict|null): a read-only source target rejects with shader_source_target_read_only and failure_stage=validate_edit_plan, restoring the entry event; native DXIL/DXBC disassembly remains read-only; DXIL ASM accepts source_text/diff_text '
                 'with expected_source_hash and no structured ops. User-provided HLSL/GLSL full replacement '
                 'can compile then ReplaceResource when runtime_full_replace_supported=true. Build '
                 'failures do not call ReplaceResource. Replace failures include '
                 'replacement_attempted, cleanup_attempted, context_preserved, failure_stage, and '
                 'failure_reason.<br>meta (dict)<br>projections (dict, optional)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'stage',
                  'event_id',
                  'shader_id',
                  'ops',
                  'source_text',
                  'source_path',
                  'entry',
                  'target',
                  'source_encoding',
                  'diff_text',
                  'emit_patch_artifacts',
                  'output_dir',
                  'expected_source_hash',
                  'include_dirs',
                  'intent',
                  'max_diff_ops',
                  'preserve_outputs',
                  'replacement_id',
                  'source_target'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'stage': {'description': 'Use canonical shader stage: vs, hs, ds, gs, ps, cs, ms, or as. Pixel shader is ps.',
                                            'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']},
                                  'event_id': {'description': 'event_id (int, 可选)',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'shader_id': {'description': 'shader_id (str, 可选): expected '
                                                               'bound shader identity',
                                                'type': 'string'},
                                  'ops': {'description': 'Structured patch ops. For SPIR-V ASM, '
                                                         'force_full_precision removes RelaxedPrecision decorations '
                                                         'only for the IDs listed in variables; '
                                                         'an empty variables list applies to all RelaxedPrecision decorations.',
                                          'type': 'array',
                                          'items': {'type': 'object'}},
                                  'source_text': {'description': 'source_text (str, 可选): full '
                                                                 'replacement source text',
                                                  'type': 'string'},
                                  'source_path': {'description': 'source_path (str, 可选): full '
                                                                 'replacement source file path',
                                                  'type': 'string'},
                                  'entry': {'description': 'entry (str, required for full '
                                                           'HLSL/GLSL replacement unless '
                                                           'reflection provides it)',
                                            'type': 'string'},
                                  'target': {'description': 'target (str, required for full '
                                                            'HLSL/GLSL replacement, e.g. ps_6_6)',
                                             'type': 'string'},
                                  'source_encoding': {'description': 'source_encoding (str, 可选, '
                                                                     'e.g. hlsl/glsl/spirvasm/dxilasm)',
                                                      'type': 'string'},
                                  'diff_text': {'description': 'diff_text (str, 可选)',
                                                'type': 'string'},
                                  'emit_patch_artifacts': {'description': 'emit_patch_artifacts '
                                                                          '(bool, 可选)',
                                                           'type': 'boolean'},
                                  'output_dir': {'description': 'output_dir (str, 可选)',
                                                 'type': 'string'},
                                  'expected_source_hash': {'type': 'string', 'description': 'SHA-256 of the currently bound original shader source before applying this patch, not the replacement source_text/source_path file hash. Required for DXIL ASM; a mismatch rejects before compilation or replacement.'},
                                  'include_dirs': {'type': 'array', 'items': {'type': 'string'}},
                                  'intent': {'type': 'string'},
                                  'max_diff_ops': {'type': 'integer', 'minimum': 0},
                                  'preserve_outputs': {'type': 'boolean'},
                                  'replacement_id': {'type': 'string'},
                                  'source_target': {'type': 'string', 'description': 'Disassembly target to edit, from shader.get_disassembly available_targets and edit_plan. Omitted: HLSL or GLSL when the backend builds them, otherwise raw SPIR-V ASM; read-only views are never chosen by default.'}},
                   'required': ['session_id', 'stage'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_replacement', 'replay_position', 'artifact_write'],
  'evidence_kind': 'intervention',
  'path_inputs': [{'name': 'source_path', 'access': 'read'},
                  {'name': 'output_dir', 'access': 'write'},
                  {'name': 'include_dirs', 'access': 'read_directory'}]},
  {'name': 'shader.extract_binary',
  'description': '提取 shader 的二进制 blob（DXIL/DXBC/SPIR-V 等），并保存为文件。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_id (string, optional): '
                   'shader_id (str)<br>output_path (string, optional): output_path (str, '
                   "可选)<br>container (string, optional): container (str, 可选): `'auto'<br>event_id "
                   '(integer, optional): Replay event; omitted uses the owning session current '
                   'event.<br>stage (string, optional): See input_schema for '
                   'constraints.<br>as_base64 (boolean, optional): See input_schema for '
                   'constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {shader_id, encoding, container, byte_size, resolved_event_id, artifact_path, base64 (with as_base64)}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'shader_id',
                  'output_path',
                  'container',
                  'event_id',
                  'stage',
                  'as_base64'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_id': {'description': 'shader_id (str)', 'type': 'string'},
                                  'output_path': {'description': 'output_path (str, 可选)',
                                                  'type': 'string'},
                                  'container': {'description': "container (str, 可选): `'auto'",
                                                'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'stage': {'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']},
                                  'as_base64': {'type': 'boolean'}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'output_path', 'access': 'write'}]},
  {'name': 'shader.get_fingerprint',
  'description': '计算某个 draw 或 dispatch 所用 shader 的三级指纹，用于跨捕获、跨版本判断代码是否相同。其他 action 不运行 shader，shaders 为空。',
  'parameter_raw': 'session_id (string)<br>event_id (integer, optional): 默认当前事件<br>stage (string, optional): 只返回该 stage',
  'returns_raw': 'ok (bool)<br>data (dict): {session_id, event_id, shaders:{stage: {shader_id, entry_point, encoding, language, '
                 'byte_size, l0, l1, l2, features, unavailable}}}。l0 是原始字节的 hash；l1 只看代码：名字、id 编号、源码与调试信息、'
                 '反射和签名数据变化都不影响它；l2 只看控制流与指令构成，常量或操作数不同仍相等。低一级相等不代表高一级相等，'
                 'l2 相等也不代表语义相同。features 给出 l2 所依据的循环、分支、指令分类等计数。'
                 '不支持的级别为 null，原因在 unavailable。读取后恢复原事件。<br>'
                 'artifacts (list)<br>error (dict|null): 该 action 不使用这个 stage 时返回 shader_not_bound<br>meta (dict)',
  'param_names': ['session_id', 'event_id', 'stage'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)', 'type': 'string'},
                                  'event_id': {'description': '默认当前事件', 'type': 'integer', 'minimum': 1},
                                  'stage': {'description': 'Use canonical shader stage: vs, hs, ds, gs, ps, cs, ms, or as. Pixel shader is ps.',
                                            'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position_temporary'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader.get_bindpoint_mapping',
  'description': '获取 shader 资源绑定点映射（register/space/binding -> semantic meaning）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_id (string, optional): '
                   'shader_id (str)<br>event_id (integer, optional): Replay event; omitted uses '
                   'the owning session current event.<br>stage (string, optional): See '
                   'input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {mapping, shader_id, resolved_event_id}<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'shader_id', 'event_id', 'stage'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_id': {'description': 'shader_id (str)', 'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'stage': {'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader.get_constant_block_layout',
  'description': '读取常量块布局（variables、offset、type、array、matrix layout）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_id (string, optional): '
                   "shader_id (str)<br>block_name_or_index (['string', 'integer']): See "
                   'input_schema for constraints.<br>event_id (integer, optional): Replay event; '
                   'omitted uses the owning session current event.<br>stage (string, optional): '
                   'See input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {layout, shader_id, resolved_event_id}<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'shader_id', 'block_name_or_index', 'event_id', 'stage'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_id': {'description': 'shader_id (str)', 'type': 'string'},
                                  'block_name_or_index': {'type': ['string', 'integer']},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'stage': {'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']}},
                   'required': ['session_id', 'block_name_or_index'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader.get_constant_buffer_contents',
  'description': '读取指定 stage 的反射常量块索引 slot 并解码变量；slot 不是 API 固定绑定号。无数据仍报错；已知读取失败仅在原事件实际恢复并核验后附恢复证明，恢复失败保持不确定。 输入范围不足时不调用完整布局解码器，不用未覆盖数据的零填充冒充值。',
  'parameter_raw': 'session_id (string): session_id (str)<br>stage (string): stage (str)<br>slot (integer): reflection constantBlocks index, not fixed binding number<br>array_index (integer, optional): array_index (int, 可选, 默认 0): CB array/space 情况<br>max_bytes (integer, optional): 每常量块输入字节上限，默认1048576；0表示该块不设上限，负数无效。预算或绑定范围不足完整反射块时不发布完整布局解码值。<br>flatten (boolean, optional): flatten (bool, 可选, 默认 true): 是否将嵌套结构摊平成 path->value<br>event_id (integer, optional): Replay event; omitted uses the owning session current event.<br>shader_id (string, optional): See input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {cbuffer, shader_id, resolved_event_id}<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选) input_coverage说明required_bytes、binding_bytes、byte_budget、permitted_bytes及complete_range_permitted；这不是原始字节回执。decode_status明确decoded/unavailable/raw_fallback，decode_input_bytes是传给解码器的长度。raw_fallback.byte_size为实际返回字节；truncated表示块读取不全，preview_bytes/preview_truncated另外限定hex_preview交付范围。预算不足、未绑定输入或未知范围不能解释成已观测零。<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'stage',
                  'slot',
                  'array_index',
                  'max_bytes',
                  'flatten',
                  'event_id',
                  'shader_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'stage': {'description': 'Use canonical shader stage: vs, hs, ds, gs, ps, cs, ms, or as. Pixel shader is ps.',
                                            'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']},
                                  'slot': {'description': 'Index in shader reflection constantBlocks, not API fixed binding number.',
                                           'type': 'integer',
                                           'minimum': 0},
                                  'array_index': {'description': 'array_index (int, 可选, 默认 0): CB '
                                                                 'array/space 情况',
                                                  'type': 'integer',
                                                  'minimum': 0},
                                  'max_bytes': {'description': '每常量块输入字节上限，默认1048576；0表示该块不设上限，负数无效。预算或绑定范围不足完整反射块时不发布完整布局解码值。', 'type': 'integer', 'minimum': 0},
                                  'flatten': {'description': 'flatten (bool, 可选, 默认 true): '
                                                             '是否将嵌套结构摊平成 path->value',
                                              'type': 'boolean'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'shader_id': {'type': 'string'}},
                   'required': ['session_id', 'stage', 'slot'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader.get_disassembly',
  'description': '获取指定 shader 的反汇编/IR；event-bound shader 解析与 '
                 '`pipeline.get_shader`、`export.shader_bundle`、`shader.get_reflection`、`shader.edit_and_replace` '
                 '使用同一套绑定逻辑。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_id (string, optional): '
                   'shader_id (str)<br>target (string, optional): auto（默认）或当前 replay 支持的精确 '
                   'disassembly target 名称；raw 使用 SPIR-V ASM 或 DXIL ASM，不能把 encoding 名当成 target。'
                   '<br>source_encoding (string, optional): spirvasm 或 dxilasm。'
                   '<br>event_id (integer, optional): Replay event; omitted uses the owning '
                   'session current event.<br>stage (string, optional): See input_schema for '
                   'constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {disassembly, target, source_encoding, '
                 'is_raw_spirv_asm, source_hash, shader_id, resolved_event_id, '
                 'edit_plan, available_targets, available_targets_status, available_targets_error}<br>'
                 'available_targets 是原生 GetDisassemblyTargets(true) 的结果；status=complete（包括合法空列表）、unavailable（查询失败，error 保留原因）或 unsupported（原生接口缺失）。'
                 '该列表不隐含 GPU ISA 支持，也不包含 Tool 独立提供的 raw ASM fallback；实际返回 target/is_raw_spirv_asm/edit_plan 分别说明当前视图及可编辑性。<br>`edit_plan` describes shader_format, input_kind, can_edit_text, '
                 'can_build, can_replace, requires_toolchain, build_input_kind, '
                 'allowed_edit_inputs, allowed_ops, recommended_next_tool, and blocked_reason. allowed_edit_inputs lists independent input forms (full source_text, diff_text, or structured ops); allowed_ops only names supported structured ops and does not restrict source_text or diff_text edits. '
                 "The default RenderDoc SPIR-V view is read-only; request target='SPIR-V ASM' "
                 'and inspect that result edit_plan before attempting replacement. '
                 "Native DXIL/DXBC disassembly is read-only; target='DXIL ASM' is editable DXIL LLVM IR."
                 '<br>artifacts (list)<br>error (dict|null): 绑定失败显式返回 '
                 '`shader_binding_lookup_failed` / `shader_stage_mismatch`；当请求 target '
                 '不存在或源码不可取时，显式返回 `shader_disassembly_unavailable` 并带 `failure_stage` / '
                 '`failure_reason`；未知 target 在应用 replay event 前拒绝，返回 available_targets 与 '
                 'effects_attempted=false / context_preserved=true<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'shader_id', 'target', 'source_encoding', 'event_id', 'stage'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_id': {'description': 'shader_id (str)', 'type': 'string'},
                                  'target': {'description': 'auto（默认）或当前 replay 支持的精确 disassembly target；raw 用 SPIR-V ASM 或 DXIL ASM',
                                             'type': 'string'},
                                  'source_encoding': {'description': 'raw source encoding: spirvasm or dxilasm', 'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'stage': {'type': 'string',
                                            'description': 'Use canonical shader stage: vs, hs, ds, gs, ps, cs, ms, or as. Pixel shader is ps.',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader.get_messages',
  'description': '获取 RenderDoc 在 shader 编译/替换/调试过程产生的 messages。',
  'parameter_raw': 'session_id (string): session_id (str)<br>severity_min (string, optional): '
                   "severity_min (str, 可选, 默认 'info'): `'debug'<br>event_id (integer, optional): "
                   'Replay event; omitted uses the owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {messages, severity_min}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'severity_min', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'severity_min': {'description': 'severity_min (str, 可选, 默认 '
                                                                  "'info'): `'debug'",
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
  {'name': 'shader.get_reflection',
  'description': '获取指定 shader 的反射信息；支持 `event_id + stage` 与 `event_id + stage + shader_id` 两种 '
                 'event-bound 绑定方式，显式 `shader_id` 会优先参与身份校验。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_id (string, optional): '
                   'shader_id (str, 可选): 若提供，则必须与请求 event/stage 当前绑定 shader identity 一致<br>stage '
                   '(string, optional): stage (str, 可选): 若未提供 `shader_id`，则与 `event_id` 一起解析当前绑定 '
                   'shader<br>event_id (integer, optional): event_id (int, 可选): 缺省为当前 active '
                   'event<br>include_bindings (boolean, optional): include_bindings (bool, 可选, 默认 '
                   'true)<br>include_constant_blocks (boolean, optional): include_constant_blocks '
                   '(bool, 可选, 默认 true)<br>context_id (string, optional): context_id (str, '
                   'optional): choose the context to use; defaults to the current daemon context',
  'returns_raw': 'ok (bool)<br>data (dict): {reflection, shader_id, '
                 'resolved_event_id}; reflection.debug_info 包含原生 debuggable、'
                 'source_debug_information 与 status，原生字段缺席时返回 null，'
                 '不能据此声称可调试<br>artifacts (list)<br>error (dict|null): 绑定失败显式返回 '
                 '`shader_binding_lookup_failed` / `shader_stage_mismatch` / '
                 '`shader_reflection_unavailable`，不再把所有失败折叠成 `shader_not_bound`<br>meta '
                 '(dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id',
                  'shader_id',
                  'stage',
                  'event_id',
                  'include_bindings',
                  'include_constant_blocks',
                  'context_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_id': {'description': 'shader_id (str, 可选): 若提供，则必须与请求 '
                                                               'event/stage 当前绑定 shader identity '
                                                               '一致',
                                                'type': 'string'},
                                  'stage': {'description': 'stage (str, 可选): 若未提供 `shader_id`，则与 '
                                                           '`event_id` 一起解析当前绑定 shader',
                                            'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']},
                                  'event_id': {'description': 'event_id (int, 可选): 缺省为当前 active '
                                                              'event',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'include_bindings': {'description': 'include_bindings (bool, 可选, '
                                                                      '默认 true)',
                                                       'type': 'boolean'},
                                  'include_constant_blocks': {'description': 'include_constant_blocks '
                                                                             '(bool, 可选, 默认 true)',
                                                              'type': 'boolean'},
                                  'context_id': {'description': 'context_id (str, optional): '
                                                                'choose the context to use; '
                                                                'defaults to the current daemon '
                                                                'context',
                                                 'type': 'string'}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader.get_source',
  'description': '获取 shader 的源码/调试信息（若捕获包含 debug info，例如 PDB/DWARF/source embedding）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_id (string, optional): '
                   'shader_id (str)<br>prefer_original (boolean, optional): prefer_original (bool, '
                   '可选, 默认 true): 优先返回原始源码（若可得）<br>event_id (integer, optional): Replay event; '
                   'omitted uses the owning session current event.<br>stage (string, optional): '
                   'See input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {source, files[{filename, contents}], source_available, '
                 'source_encoding, entry_point, compile_flags, source_debug_information, fallback_tool?, '
                 'fallback_args?, edit_plan, failure_stage?, failure_reason?, shader_id, stage, resolved_event_id}. '
                 'files preserve native order and text; source is the first entry; no host files are read. '
                 'Source debugging is independent; unknown encoding, entry or flags are null. '
                 'If source is unavailable, ok=true, source_available=false and fallback is format-aware: '
                 "SPIR-V may offer `shader.get_disassembly` target='SPIR-V ASM', source_encoding='spirvasm'; "
                 "DXIL may offer target='DXIL ASM', source_encoding='dxilasm'; inspect its edit_plan. Native DXIL/DXBC disassembly is read-only; `shader.extract_binary` returns "
                 'the container. edit_plan.full_source_replacement separately reports support for supplied '
                 'HLSL/GLSL; it does not imply editable disassembly or matching semantics. '
                 'Missing metadata: shader_source_metadata_unavailable; native read failure: '
                 'shader_source_lookup_failed.<br>artifacts (list)<br>error (dict|null): invalid_shader_stage is '
                 'rejected before replay with effects_attempted=false and context_preserved=true. An unbound '
                 'shader returns shader_binding_lookup_failed; replay_state_restored/restored_event_id are '
                 'reported only after native restoration succeeds; failure returns shader_inspection_recovery_failed.'
                 '<br>meta (dict)<br>projections '
                 '(dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'shader_id', 'prefer_original', 'event_id', 'stage'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_id': {'description': 'shader_id (str)', 'type': 'string'},
                                  'prefer_original': {'description': 'prefer_original (bool, 可选, '
                                                                     '默认 true): 优先返回原始源码（若可得）',
                                                      'type': 'boolean'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'stage': {'type': 'string',
                                            'description': 'Use canonical shader stage: vs, hs, ds, gs, ps, cs, ms, or as. Pixel shader is ps.',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader.list_entry_points',
  'description': '列出 shader 容器中的 entry points（适用于 DXIL library/多 entry SPIR-V）。',
  'parameter_raw': 'session_id (string): session_id (str)<br>shader_id (string, optional): '
                   'shader_id (str)<br>event_id (integer, optional): Replay event; omitted uses '
                   'the owning session current event.<br>stage (string, optional): See '
                   'input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {entry_points, shader_id, resolved_event_id}<br>artifacts (list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'shader_id', 'event_id', 'stage'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'shader_id': {'description': 'shader_id (str)', 'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'},
                                  'stage': {'type': 'string',
                                            'enum': ['vs', 'hs', 'ds', 'gs', 'ps', 'cs', 'ms', 'as']}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'shader.list_replacements',
  'description': '列出当前 session 中已生效的 shader 替换。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer, optional): Replay '
                   'event; omitted uses the owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {replacements}<br>artifacts (list)<br>error '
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
  {'name': 'shader.revert_replacement',
  'description': '撤销 shader 替换，恢复捕获中的原始 shader。',
  'parameter_raw': 'session_id (string): session_id (str)<br>replacement_id (string): '
                   'replacement_id (str)<br>event_id (integer, optional): Replay event; omitted '
                   'uses the owning session current event.',
  'returns_raw': 'ok (bool)<br>data (dict): {replacement_id, reverted}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'replacement_id', 'event_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'replacement_id': {'description': 'replacement_id (str)',
                                                     'type': 'string'},
                                  'event_id': {'type': 'integer',
                                               'minimum': 0,
                                               'description': 'Replay event; omitted uses the '
                                                              'owning session current event.'}},
                   'required': ['session_id', 'replacement_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['shader_replacement', 'replay_position'],
  'evidence_kind': 'rollback',
  'path_inputs': []},
]
