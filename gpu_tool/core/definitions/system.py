"""Definitions of the system.* operations."""

OPERATIONS = [
  {'name': 'system.get_capabilities',
   'description': '获取当前环境能力详情；除 replay/remote/debug 基础项外，还会暴露当前 context/session/backend 视角下的 remote '
                  'capability matrix。事件绑定检查只针对当前 active event；若当前是无 shader 的 Present，'
                  'not_currently_probed 不表示目标 draw 不可取证，应在目标事件使用直接 shader 工具及 edit_plan 复验。'
                  'summary 不恢复或探测 controller；full 经既有恢复路径只核验当前选中 session，在 replay 线程读取能力。'
                  'current_session_probe 区分 verified / unavailable / not_currently_probed；失败或延迟加载不等于 unsupported。',
  'parameter_raw': "detail_level (string, optional): detail_level (str, 可选, 默认 'summary'): "
                   "'summary' | 'full'",
  'returns_raw': 'ok (bool)<br>data (dict): {capabilities}; `capabilities` 至少包含 replay / remote / '
                 'shader_debug / shader_replace / shader_compile / counters / preview_window（本主机是否提供原生 preview 窗口及 host_target）/ artifact_dir / '
                 'context_id / current_session_id / current_backend，并在 remote 相关场景下附带 '
                 '`remote_capability_matrix`。current_session_probe 记录当前会话探测状态及失败原因；full 的 sessions / capture_files / remote_connections 是当前进程已加载数量，不是持久登记总数。<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, 可选)',
  'param_names': ['detail_level'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'detail_level': {'description': 'detail_level (str, 可选, 默认 '
                                                                  "'summary'): 'summary' | 'full'",
                                                   'type': 'string'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.get_config',
  'description': '读取当前运行时配置。',
  'parameter_raw': '',
  'returns_raw': 'ok (bool)<br>data (dict): {config}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': [],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.get_logs',
  'description': '读取内部日志（可按时间/级别过滤）。',
  'parameter_raw': 'since_ms (integer, optional): since_ms (int, 可选): 仅返回该时间戳之后的日志<br>level_min '
                   '(string, optional): level_min (str, 可选): 最低级别过滤<br>max_lines (integer, '
                   'optional): max_lines (int, 可选, 默认 500)',
  'returns_raw': 'ok (bool)<br>data (dict): {logs}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['since_ms', 'level_min', 'max_lines'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'since_ms': {'description': 'since_ms (int, 可选): 仅返回该时间戳之后的日志',
                                               'type': 'integer'},
                                  'level_min': {'description': 'level_min (str, 可选): 最低级别过滤',
                                                'type': 'string'},
                                  'max_lines': {'description': 'max_lines (int, 可选, 默认 500)',
                                                'type': 'integer'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.get_operation_history',
  'description': '读取当前 context 最近的 trace-linked 操作历史，可按时间、状态与操作名过滤。',
  'parameter_raw': 'since_ms (integer, optional): since_ms (int, 可选): 仅返回该时间戳之后更新过的操作<br>operation '
                   '(string, optional): operation (str, 可选): 按操作名子串过滤<br>status (string, '
                   'optional): status (str, 可选): 按 running/completed/failed 过滤<br>max_items '
                   '(integer, optional): max_items (int, 可选, 默认 32)',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, operations}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['since_ms', 'operation', 'status', 'max_items'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'since_ms': {'description': 'since_ms (int, 可选): 仅返回该时间戳之后更新过的操作',
                                               'type': 'integer'},
                                  'operation': {'description': 'operation (str, 可选): 按操作名子串过滤',
                                                'type': 'string'},
                                  'status': {'description': 'status (str, 可选): 按 '
                                                            'running/completed/failed 过滤',
                                             'type': 'string'},
                                  'max_items': {'description': 'max_items (int, 可选, 默认 32)',
                                                'type': 'integer'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.get_runtime_metrics',
  'description': '读取当前 context 的自监控指标、限制配置、恢复摘要与最近操作统计。',
  'parameter_raw': '',
  'returns_raw': 'ok (bool)<br>data (dict): {context_id, limits, metrics, recovery, '
                 'recent_operations}<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, 可选)',
  'param_names': [],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.get_tool_graph',
  'description': '返回 tool 之间的 prerequisite 与 macro-to-canonical 依赖图，图中 nodes 沿用 discovery summary '
                 '与默认排序，帮助 Agent 先看 canonical 主接口，再看 macro 和 navigation 辅助层。',
  'parameter_raw': 'query (string, optional): query (str, 可选)<br>namespace (string, optional): '
                   'namespace (str, 可选)<br>capability (string, optional): capability (str, '
                   '可选)<br>role (string, optional): role (str, 可选): '
                   'canonical|macro|navigation<br>intent (string, optional): intent (str, 可选)',
  'returns_raw': 'ok (bool)<br>data (dict): {tools: discovery summaries with name, namespace, '
                 'group, description, role, discovery_rank, capabilities, intents, prerequisites, '
                 'supports_projection?, recommended_for?, not_primary_for?, edges}<br>artifacts '
                 '(list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['query', 'namespace', 'capability', 'role', 'intent'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'query': {'description': 'query (str, 可选)', 'type': 'string'},
                                  'namespace': {'description': 'namespace (str, 可选)',
                                                'type': 'string'},
                                  'capability': {'description': 'capability (str, 可选)',
                                                 'type': 'string'},
                                  'role': {'description': 'role (str, 可选): '
                                                          'canonical|macro|navigation',
                                           'type': 'string'},
                                  'intent': {'description': 'intent (str, 可选)', 'type': 'string'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.get_version',
  'description': '获取 RenderDoc 运行时版本与构建信息。',
  'parameter_raw': '',
  'returns_raw': 'ok (bool)<br>data (dict): {version, commit_hash, build_date}<br>artifacts '
                 '(list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': [],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.healthcheck',
  'description': '执行自检：验证 RenderDoc 库加载、临时目录写入、（可选）创建最小 Replay/Remote 连接等。',
  'parameter_raw': 'check_remote (boolean, optional): check_remote (bool, 可选, 默认 '
                   'false)<br>check_replay (boolean, optional): check_replay (bool, 可选, 默认 true)',
  'returns_raw': 'ok (bool)<br>data (dict): {checks}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['check_remote', 'check_replay'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'check_remote': {'description': 'check_remote (bool, 可选, 默认 '
                                                                  'false)',
                                                   'type': 'boolean'},
                                  'check_replay': {'description': 'check_replay (bool, 可选, 默认 '
                                                                  'true)',
                                                   'type': 'boolean'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.init',
  'description': '初始化 RenderDoc Replay/Remote 运行时；建立对象池与临时目录；必须在首次使用前调用一次。',
  'parameter_raw': 'global_env (object, optional): global_env (dict, 可选): 全局配置，例如 {temp_dir, '
                   'artifact_dir, log_level, replay_cache_size_mb}<br>enable_remote (boolean, '
                   'optional): enable_remote (bool, 可选, 默认 true): 是否启用 renderdoc.*',
  'returns_raw': 'ok (bool)<br>data (dict): {api_version, capabilities}<br>artifacts '
                 '(list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['global_env', 'enable_remote'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'global_env': {'description': 'global_env (dict, 可选): 全局配置，例如 '
                                                                '{temp_dir, artifact_dir, '
                                                                'log_level, replay_cache_size_mb}',
                                                 'type': 'object'},
                                  'enable_remote': {'description': 'enable_remote (bool, 可选, 默认 '
                                                                   'true): 是否启用 renderdoc.*',
                                                    'type': 'boolean'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'effects': ['global_config'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.list_tools',
  'description': '按 namespace、group、capability、role、intent 等结构化条件列出可用 tool，默认仍以 canonical `<领域>.<动作>` '
                 '主接口优先，其后才是 macro、session/context/core 元信息层与 navigation 辅助层。',
  'parameter_raw': 'namespace (string, optional): namespace (str, 可选)<br>group (string, optional): '
                   'group (str, 可选)<br>capability (string, optional): capability (str, 可选)<br>role '
                   '(string, optional): role (str, 可选): canonical|macro|navigation<br>intent '
                   '(string, optional): intent (str, 可选)<br>mutates_state (boolean, optional): '
                   'mutates_state (bool, 可选)<br>detail_level (string, optional): detail_level '
                   "(str, 可选, 默认 'summary'): summary|full<br>query (string, optional): Filter "
                   'names and descriptions.',
  'returns_raw': 'ok (bool)<br>data (dict): {tool_count, tools: discovery summaries with name, '
                 'namespace, group, description, role, discovery_rank, capabilities, intents, '
                 'prerequisites, supports_projection?, recommended_for?, '
                 'not_primary_for?}<br>artifacts (list)<br>error (dict|null)<br>meta '
                 '(dict)<br>projections (dict, 可选)',
  'param_names': ['namespace',
                  'group',
                  'capability',
                  'role',
                  'intent',
                  'mutates_state',
                  'detail_level',
                  'query'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'namespace': {'description': 'namespace (str, 可选)',
                                                'type': 'string'},
                                  'group': {'description': 'group (str, 可选)', 'type': 'string'},
                                  'capability': {'description': 'capability (str, 可选)',
                                                 'type': 'string'},
                                  'role': {'description': 'role (str, 可选): '
                                                          'canonical|macro|navigation',
                                           'type': 'string'},
                                  'intent': {'description': 'intent (str, 可选)', 'type': 'string'},
                                  'mutates_state': {'description': 'mutates_state (bool, 可选)',
                                                    'type': 'boolean'},
                                  'detail_level': {'description': 'detail_level (str, 可选, 默认 '
                                                                  "'summary'): summary|full",
                                                   'type': 'string'},
                                  'query': {'type': 'string',
                                            'description': 'Filter names and descriptions.'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.set_config',
  'description': '设置运行时配置（对后续调用生效）。',
  'parameter_raw': 'config (object): config (dict): {artifact_dir?, log_level?, '
                   'snapshot_retention{total_limit?, per_type_limit?}?, runtime_limits{max_contexts?, '
                   'max_sessions_per_context?, max_capture_files?, max_capture_size_bytes?, '
                   'max_estimated_replay_memory_bytes?, replay_memory_multiplier?, max_recent_operations?}?}；'
                   '其他键返回 validation_error',
  'returns_raw': 'ok (bool)<br>data (dict): {applied}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['config'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'config': {'description': 'config (dict): {artifact_dir?, '
                                                            'log_level?, snapshot_retention?, '
                                                            'runtime_limits?}; other keys are rejected',
                                             'type': 'object'}},
                   'required': ['config'],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': ['global_config'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.set_log_level',
  'description': '设置内部日志等级，便于定位 CLI runtime 与 RenderDoc 侧错误。',
  'parameter_raw': "level (string): level (str): 'trace'|'debug'|'info'|'warn'|'error'",
  'returns_raw': 'ok (bool)<br>data (dict): tool-specific payload<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['level'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'level': {'description': 'level (str): '
                                                           "'trace'|'debug'|'info'|'warn'|'error'",
                                            'type': 'string'}},
                   'required': ['level'],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': ['global_config'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'system.shutdown',
  'description': '关闭运行时并释放所有资源（Replay Session、Remote 连接、临时文件句柄）。',
  'parameter_raw': '',
  'returns_raw': 'ok (bool)<br>data (dict): {released}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': [],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'effects': ['global_config'],
  'evidence_kind': None,
  'path_inputs': []},
]
