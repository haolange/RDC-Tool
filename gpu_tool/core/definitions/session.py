"""Definitions of the session.* operations."""

OPERATIONS = [
  {'name': 'session.clear_context',
  'description': 'Clear an isolated CLI daemon context namespace and its runtime state.',
  'parameter_raw': 'target_context_id (string, optional): target_context_id (str, '
                   'optional)<br>context_id (string, optional): context_id (str, optional): '
                   'current daemon context when omitted',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, backend, runtime, remote, focus, notes, '
                 'current_session_id, sessions, recovery, limits, updated_at_ms}<br>artifacts '
                 '(list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, optional)',
  'param_names': ['target_context_id', 'context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'target_context_id': {'description': 'target_context_id (str, '
                                                                       'optional)',
                                                        'type': 'string'},
                                  'context_id': {'description': 'context_id (str, optional): '
                                                                'current daemon context when '
                                                                'omitted',
                                                 'type': 'string'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'context',
  'backends': [],
  'effects': ['lifecycle'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.close_preview',
  'description': 'Close the preview window for the selected context.',
  'parameter_raw': 'context_id (string, optional): context_id (str, optional): current daemon '
                   'context when omitted',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, '
                 'preview{enabled,state,view_mode,bound_session_id,bound_capture_file_id,bound_event_id,backend,recovered_from_session_id,rebind_count,last_error,display,updated_at_ms}}<br>artifacts '
                 '(list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, optional)',
  'param_names': ['context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'context_id': {'description': 'context_id (str, optional): '
                                                                'current daemon context when '
                                                                'omitted',
                                                 'type': 'string'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'context',
  'effects': ['desktop_window'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.create_context',
  'description': 'Create or initialize an isolated CLI daemon context namespace.',
  'parameter_raw': 'new_context_id (string): new_context_id (str)<br>context_id (string, '
                   'optional): context_id (str, optional): current daemon context when omitted',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, backend, runtime, remote, focus, notes, '
                 'last_artifacts, current_session_id, sessions, recovery, limits, '
                 'updated_at_ms}<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, optional)',
  'param_names': ['new_context_id', 'context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'new_context_id': {'description': 'new_context_id (str)',
                                                     'type': 'string'},
                                  'context_id': {'description': 'context_id (str, optional): '
                                                                'current daemon context when '
                                                                'omitted',
                                                 'type': 'string'}},
                   'required': ['new_context_id'],
                   'additionalProperties': False},
  'scope': 'context',
  'backends': [],
  'effects': ['lifecycle'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.get_context',
  'description': '读取当前 context 快照与持久化状态索引，返回 runtime、remote、focus、session 表、恢复信息、最近操作与限制配置。',
  'parameter_raw': 'context_id (string, optional): Must identify the current daemon context. session_id (string, optional): Same-context replay session.',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, backend, session_locator, runtime, '
                 'remote, focus, notes, last_artifacts, '
                 'preview{enabled,state,view_mode,bound_session_id,bound_capture_file_id,bound_event_id,backend,recovered_from_session_id,rebind_count,last_error,display{output_slot,texture_id,texture_format,framebuffer_extent,viewport_rect,scissor_rect,effective_region_rect,region_marker_mode,window_rect,fit_mode,screen_cap_ratio},updated_at_ms}, '
                 'current_session_id, sessions, recovery, limits, active_operation, process_identity, '
                 'recent_operations, updated_at_ms, remote_capability_matrix, '
                 'remote_context_locality, remote_handle_origin_context, '
                 'remote_handle_reuse_policy}; remote_capability_matrix is state-first for '
                 'get_context and may report not_currently_probed for live shader/debug/replace '
                 'capability probes; process_identity reports actual daemon/worker pid and OS '
                 'start_generation when available, otherwise an explicit unavailable reason. '
                 'Equal logical IDs do not establish process continuity.<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, optional)',
  'param_names': ['context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'context_id': {'type': 'string',
                                                 'description': 'Must identify the current daemon '
                                                                'context.'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'context',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.get_replay_events',
  'description': 'Read the complete discrete action event index of the selected live context '
                 'without changing its event. Events include parent_chain and nullable marker_path. An explicit session_id must belong to the same daemon context.',
  'parameter_raw': 'context_id (string, optional): Must identify the current daemon context.',
  'returns_raw': 'ok (bool)<br>data (dict): {data, error}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['context_id', 'session_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_replay'],
                     'reason': 'Requires an open replay'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'type': 'string', 'description': 'Optional replay session owned by this daemon context; defaults to selected session.'}, 'context_id': {'type': 'string',
                                                 'description': 'Must identify the current daemon '
                                                                'context.'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'context',
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.list_contexts',
  'description': 'List known isolated CLI daemon context namespaces.',
  'parameter_raw': 'context_id (string, optional): context_id (str, optional): current daemon '
                   'context when omitted',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, contexts: [{context_id, backend, '
                 'session_locator, current_session_id, current_capture_file_id, session_count, '
                 'capture_count, updated_at_ms}]}<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, optional)',
  'param_names': ['context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'context_id': {'description': 'context_id (str, optional): '
                                                                'current daemon context when '
                                                                'omitted',
                                                 'type': 'string'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'context',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.list_sessions',
  'description': '列出当前 context 下的持久化 session 表、当前选中 session 与恢复摘要。',
  'parameter_raw': 'context_id (string, optional): Must identify the current daemon context.',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, backend, current_session_id, sessions, '
                 'recovery, limits}<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, 可选)',
  'param_names': ['context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'context_id': {'type': 'string',
                                                 'description': 'Must identify the current daemon '
                                                                'context.'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'context',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.observe',
  'description': 'Atomically apply an event and export its color output without a desktop window; '
                 'missing event observes the current state. Remote device presentation is reported '
                 'separately from PNG export, using a fresh native acknowledgement for the applied event '
                 'and selected texture. No color target clears the native output. Missing native '
                 'capability is unsupported; surface and presentation failures are unavailable.',
  'parameter_raw': 'out_path (string): out_path (str): fresh absolute PNG path<br>event_id '
                   '(integer, optional): event_id (int, optional)<br>final_output (boolean, '
                   'optional): final_output (bool, optional): explicit Present resource selection, '
                   'cannot combine with event_id or target<br>target (object, optional): See '
                   'input_schema for constraints.<br>context_id (string, optional): Must identify '
                   'the current daemon context.',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, session_id, revision, event_id, image_event_id, '
                 'image_path, target, targets, image_error, remote_display{status: presented|unavailable|'
                 'unsupported|not_applicable, event_id, texture_id, sequence, reason}}. Presented requires '
                 'successful native GPU presentation and a fresh positive sequence. No-color output '
                 'is unavailable with a successful clear sequence when the surface was cleared; '
                 'failures never reuse a prior receipt.<br>artifacts (list)<br>error (dict|null)<br>meta (dict)'
                 '<br>Missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['out_path', 'event_id', 'final_output', 'target', 'context_id'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_replay'],
                     'reason': 'Requires an open replay'}],
  'input_schema': {'type': 'object',
                   'properties': {'out_path': {'description': 'out_path (str): fresh absolute PNG '
                                                              'path',
                                               'type': 'string'},
                                  'event_id': {'description': 'event_id (int, optional)',
                                               'type': 'integer',
                                               'minimum': 0},
                                  'final_output': {'description': 'final_output (bool, optional): '
                                                                  'explicit Present resource '
                                                                  'selection, cannot combine with '
                                                                  'event_id or target',
                                                   'type': 'boolean'},
                                  'target': {'type': 'object',
                                             'properties': {'texture_id': {'type': 'string'},
                                                            'rt_index': {'type': 'integer',
                                                                         'minimum': 0}},
                                             'additionalProperties': False},
                                  'context_id': {'type': 'string',
                                                 'description': 'Must identify the current daemon '
                                                                'context.'}},
                   'required': ['out_path'],
                   'additionalProperties': False},
  'scope': 'context',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'out_path', 'access': 'write'}]},
  {'name': 'session.open_preview',
  'description': 'Open or rebind the native preview window for the selected context session. Hosts without a '
                 'native preview window (see `system.get_capabilities` `preview_window`) return the capability '
                 'error `preview_unsupported_platform`; headless `session.observe` remains available.',
  'parameter_raw': 'session_id (string, optional): session_id (str, optional): must match the '
                   'current context session; otherwise select it first via '
                   '`session.select_session`<br>context_id (string, optional): context_id (str, '
                   'optional): current daemon context when omitted',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, '
                 'preview{enabled,state,view_mode,bound_session_id,bound_capture_file_id,bound_event_id,backend,recovered_from_session_id,rebind_count,last_error,display{output_slot,texture_id,texture_format,framebuffer_extent,viewport_rect,scissor_rect,effective_region_rect,region_marker_mode,window_rect,fit_mode,screen_cap_ratio},updated_at_ms}}<br>artifacts '
                 '(list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, optional)',
  'param_names': ['session_id', 'context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str, optional): must '
                                                                'match the current context '
                                                                'session; otherwise select it '
                                                                'first via '
                                                                '`session.select_session`',
                                                 'type': 'string'},
                                  'context_id': {'description': 'context_id (str, optional): '
                                                                'current daemon context when '
                                                                'omitted',
                                                 'type': 'string'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'context',
  'effects': ['desktop_window'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.resume',
  'description': '基于持久化状态尝试恢复当前 context 的本地 `.rdc` session；可选仅校验指定 session 的恢复结果。',
  'parameter_raw': 'session_id (string, optional): session_id (str, 可选): 若给定则在恢复完成后校验该 session '
                   '是否已恢复为 live<br>context_id (string, optional): Must identify the current daemon '
                   'context.',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, runtime, remote, focus, '
                 'current_session_id, sessions, recovery, limits, recent_operations, '
                 'updated_at_ms}<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str, 可选): '
                                                                '若给定则在恢复完成后校验该 session 是否已恢复为 live',
                                                 'type': 'string'},
                                  'context_id': {'type': 'string',
                                                 'description': 'Must identify the current daemon '
                                                                'context.'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'context',
  'effects': ['lifecycle'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.select_session',
  'description': '切换当前 context 的 current session 指针，而不销毁其他已持有的 session。',
  'parameter_raw': 'session_id (string): session_id (str)<br>context_id (string, optional): Must '
                   'identify the current daemon context.',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, runtime, remote, focus, '
                 'current_session_id, sessions, recovery, limits, recent_operations, '
                 'updated_at_ms}<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str)',
                                                 'type': 'string'},
                                  'context_id': {'type': 'string',
                                                 'description': 'Must identify the current daemon '
                                                                'context.'}},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'context',
  'effects': ['lifecycle'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'session.update_context',
  'description': '更新当前 context 的 user-owned 字段，例如 focus_pixel、focus_resource_id、focus_shader_id 与 '
                 'notes。',
  'parameter_raw': 'key (string): key (str)<br>value (any, optional): value (json, 可选): 传 null '
                   '表示清除对应 user-owned 字段<br>context_id (string, optional): Must identify the '
                   'current daemon context.',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, runtime, remote, focus, notes, '
                 'last_artifacts, updated_at_ms}<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, 可选)',
  'param_names': ['key', 'value', 'context_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'key': {'description': 'key (str)', 'type': 'string'},
                                  'value': {'description': 'value (json, 可选): 传 null 表示清除对应 '
                                                           'user-owned 字段'},
                                  'context_id': {'type': 'string',
                                                 'description': 'Must identify the current daemon '
                                                                'context.'}},
                   'required': ['key'],
                   'additionalProperties': False},
  'scope': 'context',
  'backends': [],
  'effects': ['context_metadata'],
  'evidence_kind': None,
  'path_inputs': []},
]
