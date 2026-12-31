"""Definitions of the vfs.* operations."""

OPERATIONS = [
  {'name': 'vfs.cat',
  'description': '读取 read-only VFS 节点的 JSON 表示，用于路径式浏览与导航；需要精确调试、导出或状态切换时仍应回到 canonical `<领域>.<动作>` '
                 'tools。',
  'parameter_raw': 'path (string): path (str): VFS 路径<br>session_id (string, optional): session_id '
                   '(str, 可选): 当 path 指向 replay 相关域时用于解析当前 session',
  'returns_raw': 'ok (bool)<br>data (dict): {path, node}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict) /draws node.pagination preserves the canonical '
                 'action-tree pagination unchanged; its truncated flag qualifies node.data and entries.'
                 '<br>For an explicit /draws/<event> path, missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['path', 'session_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'path': {'description': 'path (str): VFS 路径', 'type': 'string'},
                                  'session_id': {'description': 'session_id (str, 可选): 当 path 指向 '
                                                                'replay 相关域时用于解析当前 session',
                                                 'type': 'string'}},
                   'required': ['path'],
                   'additionalProperties': False},
  'scope': 'global',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'vfs.ls',
  'description': '以 JSON-first 方式列出 read-only VFS 节点，用于浏览 '
                 'draws/passes/resources/pipeline/context/artifacts 结构；它是导航辅助层，不是第二套调试真相。',
  'parameter_raw': "path (string, optional): path (str, 可选, 默认 '/'): VFS 路径<br>session_id (string, "
                   'optional): session_id (str, 可选): 当 path 指向 replay 相关域时用于解析当前 '
                   'session<br>projection (object, optional): See input_schema for constraints.',
  'returns_raw': 'ok (bool)<br>data (dict): {path, node, entries}<br>projections.tabular (dict, '
                 '可选): {format_version, columns, rows, row_count, tsv_text?} as a tabular summary '
                 'for scan/readability only, not semantic ranking<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict) /draws node.pagination preserves the canonical '
                 'action-tree pagination unchanged; its truncated flag qualifies node.data, entries and tabular rows.'
                 '<br>For an explicit /draws/<event> path, missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['path', 'session_id', 'projection'],
  'prerequisites': [],
  'supports_projection': {'tabular': True},
  'input_schema': {'type': 'object',
                   'properties': {'path': {'description': "path (str, 可选, 默认 '/'): VFS 路径",
                                           'type': 'string'},
                                  'session_id': {'description': 'session_id (str, 可选): 当 path 指向 '
                                                                'replay 相关域时用于解析当前 session',
                                                 'type': 'string'},
                                  'projection': {'type': 'object',
                                                 'properties': {'kind': {'type': 'string',
                                                                         'enum': ['tabular']},
                                                                'include_tsv_text': {'type': 'boolean'}},
                                                 'required': ['kind'],
                                                 'additionalProperties': False}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'vfs.resolve',
  'description': '解析 VFS 路径到对应节点元数据，用于判断 path 是否存在、是否需要 session 以及当前可用的 browse-only 视图，不代替 '
                 'canonical debug/export/state APIs。',
  'parameter_raw': 'path (string): path (str): VFS 路径<br>session_id (string, optional): session_id '
                   '(str, 可选): 当 path 指向 replay 相关域时用于解析当前 session',
  'returns_raw': 'ok (bool)<br>data (dict): {path, node}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict) /draws node.pagination preserves the canonical '
                 'action-tree pagination unchanged; its truncated flag qualifies node.data and entries.'
                 '<br>For an explicit /draws/<event> path, missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['path', 'session_id'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'path': {'description': 'path (str): VFS 路径', 'type': 'string'},
                                  'session_id': {'description': 'session_id (str, 可选): 当 path 指向 '
                                                                'replay 相关域时用于解析当前 session',
                                                 'type': 'string'}},
                   'required': ['path'],
                   'additionalProperties': False},
  'scope': 'global',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'vfs.tree',
  'description': '按 VFS 路径返回树形 read-only 视图，适合初步浏览 session 结构或向人展示层级视图；它是 browse-only 辅助层，不代替 '
                 'canonical inspection tools。',
  'parameter_raw': "path (string, optional): path (str, 可选, 默认 '/')<br>session_id (string, "
                   'optional): session_id (str, 可选)<br>depth (integer, optional): depth (int, 可选, '
                   '默认 1)<br>max_nodes (integer, optional): max_nodes (int, 可选, 默认 2000): maximum '
                   'emitted nodes before truncation',
  'returns_raw': 'ok (bool)<br>data (dict): {path, tree, max_nodes, emitted_nodes, truncated, '
                 'truncation_reason}; broad /draws tree nodes defer per-event details with '
                 "detail_deferred=true and recommended_next_tool='event.get_action_details' "
                 'instead of embedding full action subtrees. Broad resource domains are bounded '
                 "and truncated with truncation_reason='max_nodes_exceeded'. Use vfs.ls or "
                 'targeted vfs.cat for large /resources, /textures, and /buffers '
                 'exploration. /draws nodes retain canonical action-tree pagination unchanged. '
                 'Tree truncated includes upstream pagination truncation even at depth=0, with '
                 "truncation_reason='upstream_pagination_truncated' unless the VFS node budget "
                 "also truncates, when the existing 'max_nodes_exceeded' reason takes precedence. "
                 'Source pagination remains visible in either case; requested VFS depth alone '
                 'does not mark truncation.<br>artifacts (list)<br>error (dict|null)<br>meta (dict)'
                 '<br>For an explicit /draws/<event> path, missing-event rejection includes failure_stage=validate_event, effects_attempted=false and context_preserved=true with category validation only when no native effects were attempted and the entry replay, event, replacements and affected records are unchanged; otherwise category runtime and no such proof. event_not_found names the nearest valid events before and after and the last event id; an API-call event id inside an action resolves to that action and is reported as resolved_from_event_id and event_resolutions.',
  'param_names': ['path', 'session_id', 'depth', 'max_nodes'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'path': {'description': "path (str, 可选, 默认 '/')",
                                           'type': 'string'},
                                  'session_id': {'description': 'session_id (str, 可选)',
                                                 'type': 'string'},
                                  'depth': {'description': 'depth (int, 可选, 默认 1)',
                                            'type': 'integer'},
                                  'max_nodes': {'description': 'max_nodes (int, 可选, 默认 2000): '
                                                               'maximum emitted nodes before '
                                                               'truncation',
                                                'type': 'integer'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'effects': ['replay_position', 'artifact_write'],
  'evidence_kind': None,
  'path_inputs': []},
]
