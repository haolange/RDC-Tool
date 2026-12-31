"""Definitions of the mesh.* operations."""

OPERATIONS = [
  {'name': 'mesh.decode_index_data',
 'description': '解码 Index Buffer（16/32-bit）为 index 列表。',
 'parameter_raw': 'session_id (string): session_id (str)<br>index_buffer_id (string): '
                  'index_buffer_id (str)<br>format (string): format (str): '
                  "'R16_UINT'|'R32_UINT'<br>index_offset (integer, optional): Byte offset into "
                  'index buffer, not an index ordinal; default 0<br>index_count (integer, '
                  'optional): index_count (int, 可选, 默认 256)<br>base_vertex (integer, optional): '
                  'base_vertex (int, 可选, 默认 0)',
 'returns_raw': 'ok (bool)<br>data (dict): {indices}<br>artifacts (list)<br>error '
                '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
 'param_names': ['session_id',
                 'index_buffer_id',
                 'format',
                 'index_offset',
                 'index_count',
                 'base_vertex'],
 'prerequisites': [{'requires': 'session_id',
                    'via_tools': ['capture.open_file', 'capture.open_replay'],
                    'reason': 'This tool operates on a live replay session.'}],
 'input_schema': {'type': 'object',
                  'properties': {'session_id': {'description': 'session_id (str)',
                                                'type': 'string'},
                                 'index_buffer_id': {'description': 'index_buffer_id (str)',
                                                     'type': 'string'},
                                 'format': {'description': "format (str): 'R16_UINT'|'R32_UINT'",
                                            'type': 'string',
                                            'enum': ['u16', 'u32']},
                                 'index_offset': {'description': 'Byte offset into the original '
                                                                 'index buffer, not an index '
                                                                 'ordinal; default 0.',
                                                  'type': 'integer'},
                                 'index_count': {'description': 'index_count (int, 可选, 默认 256)',
                                                 'type': 'integer'},
                                 'base_vertex': {'description': 'base_vertex (int, 可选, 默认 0)',
                                                 'type': 'integer'}},
                  'required': ['session_id', 'index_buffer_id', 'format'],
                  'additionalProperties': False},
 'scope': 'replay',
 'effects': ['replay_position'],
 'evidence_kind': None,
 'path_inputs': []},
  {'name': 'mesh.get_drawcall_mesh_config',
  'description': '获取当前 drawcall 的 mesh 配置：使用哪些 VB/IB、topology、baseVertex、indexOffset、instanceCount '
                 '等。',
  'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer, optional): '
                   'event_id (int, 可选); instance (integer, default 0); max_vertices (integer, default 128; 0 reads full draw)',
  'returns_raw': 'ok (bool)<br>data (dict): {mesh_config: {event_id, topology, bindings, vertex_input}}; vertex_input includes source=vs_input, vertex_rows with draw/vertex indices and typed semantic values, attributes position/normal/uv status, layout, index_binding, truncated. Values are shader inputs in original coordinate space; packed normal encoding is not interpreted as a geometric normal<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['session_id', 'event_id', 'instance', 'max_vertices'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'instance': {'type': 'integer', 'minimum': 0, 'default': 0}, 'max_vertices': {'type': 'integer', 'minimum': 0, 'default': 128}, 'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'event_id': {'description': 'event_id (int, 可选); instance (integer, default 0); max_vertices (integer, default 128; 0 reads full draw)',
                                               'type': 'integer',
                                               'minimum': 0}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'mesh.get_post_transform_data',
 'description': 'Read post-transform vertex data from VS or GS at a replay event. view_index '
                'selects an integer multiview/VR view; unbound GS is reported explicitly. Optional '
                'VS index windows read native post-transform indices and only their referenced '
                'output rows.',
 'parameter_raw': 'session_id (string): session_id (str)<br>event_id (integer, optional): event_id '
                  '(int, 可选): 缺省使用当前 active event<br>instance (integer, optional): instance (int, '
                  '可选, 默认 0)<br>view_index (integer, optional): Integer multiview/VR view '
                  'index.<br>max_vertices (integer, optional): max_vertices (int, 可选): '
                  '限制导出顶点数<br>stage (string): See input_schema for constraints.<br>first_index '
                  '(integer, optional): Native index ordinal, in elements; default 0 with '
                  'index_count.<br>index_count (integer, optional): 1..4096 indices; VS only; '
                  'explicit max_vertices 1..256 is required.',
 'returns_raw': 'vertex_rows retain raw bytes and nullable typed position. attributes explicitly '
                'reports position/normal/uv present or unsupported; outputs exposes verified '
                'D3D11/12 stream-zero float signature packing and Vulkan VS per-vertex stream-zero '
                'float32 std430 packing, checked against native stride. Vulkan layout reports '
                'API/stage, explicit location, system_value, variable_name, native component_mask '
                '(null if unavailable), scalar_type, byte_offset and components; a mask is not a '
                'proved raster component/interpolation mapping; per-row keys are location:N or '
                'builtin:Name. Ambiguous/missing locations, non-leading Position, unsupported '
                'types/rates/streams/stages and stride mismatch remain unsupported. Incomplete '
                'readback is an error; nonfinite values are null. These are vertex outputs, not '
                'raster interpolation, primitive coverage or fragment operands; TEXCOORD is never '
                'guessed to be normal. source=post_transform; no input values are substituted. No '
                'attribute layout is guessed. truncated is null when an unbounded native buffer '
                'view prevents proving total size.<br>ok (bool)<br>data (dict): '
                '{mesh_data}<br>artifacts (list)<br>error (dict|null)<br>meta '
                '(dict)<br>projections (dict, 可选) Index-window mode reads only native MeshFormat '
                'resource objects, never arbitrary ID lookup or input substitution. index_window '
                'includes original index bytes, native index byte offset/stride, element ordinals, '
                'base_vertex, index-to-output-row mapping and nullable finite native view bounds. '
                'vertex_rows retain absolute output vertex_index and source_byte_offset; raw bytes '
                'and typed outputs refer to those rows. Unique referenced rows are bounded by '
                'max_vertices (1..256), with combined index/vertex readback at most 1 MiB; short '
                'reads fail without zero filling or prefix fallback. complete refers only to the '
                'requested index window; truncated remains true for a partial draw or incomplete '
                'vertex mapping. Primitive-restart matches are explicitly restart_candidate with '
                'null vertex_index and vertex_mapping_complete=false; they do not establish raster '
                'primitive association. Non-indexed windows use explicit implicit row ordinals and '
                'no index bytes. Native topology_name/base_vertex/allow_restart/restart_index are '
                'reported without inferring pixel coverage. Invalid window arguments are rejected '
                'before replay access with effects_attempted=false/context_preserved=true; native '
                'or post-effect read failures do not carry that proof.'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
 'param_names': ['session_id',
                 'event_id',
                 'instance',
                 'view_index',
                 'max_vertices',
                 'stage',
                 'first_index',
                 'index_count'],
 'prerequisites': [{'requires': 'session_id',
                    'via_tools': ['capture.open_file', 'capture.open_replay'],
                    'reason': 'This tool operates on a live replay session.'}],
 'input_schema': {'type': 'object',
                  'properties': {'session_id': {'description': 'session_id (str)',
                                                'type': 'string'},
                                 'event_id': {'description': 'event_id (int, 可选): 缺省使用当前 active '
                                                             'event',
                                              'type': 'integer',
                                              'minimum': 0},
                                 'instance': {'description': 'instance (int, 可选, 默认 0)',
                                              'type': 'integer',
                                              'minimum': 0},
                                 'view_index': {'type': 'integer',
                                                'minimum': 0,
                                                'default': 0,
                                                'description': 'Integer multiview/VR view index.'},
                                 'max_vertices': {'description': 'max_vertices (int, 可选): 限制导出顶点数',
                                                  'type': 'integer',
                                                  'minimum': 0},
                                 'stage': {'type': 'string', 'enum': ['vs', 'gs']},
                                 'first_index': {'type': 'integer',
                                                 'minimum': 0,
                                                 'maximum': 4294967295,
                                                 'description': 'First native post-transform index '
                                                                'ordinal (elements, not bytes); '
                                                                'default 0 when index_count is '
                                                                'supplied.'},
                                 'index_count': {'type': 'integer',
                                                 'minimum': 1,
                                                 'maximum': 4096,
                                                 'description': 'Explicit native index window '
                                                                'length; requires stage=vs and '
                                                                'explicit max_vertices between 1 '
                                                                'and 256.'}},
                  'required': ['session_id', 'stage'],
                  'additionalProperties': False},
 'scope': 'replay',
 'effects': ['replay_position'],
 'evidence_kind': None,
 'path_inputs': []},
]
