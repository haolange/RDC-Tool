"""Definitions of the nvidia.* operations: Nsight Graphics in its own terms."""

OPERATIONS = [
    {'name': 'nvidia.collect_gpu_trace',
     'description': '用 Nsight GPU Trace 记录一个应用或一次回放，返回原始 trace 与导出的表格。统一采集用 trace.collect；需要指定 metric set、'
                    'shader profiler 或直接记录原应用时用这个。',
     'parameter_raw': 'session_id (string, optional): 已打开的回放；由独立进程按原始捕获循环回放并被记录<br>application (object, optional): '
                      '{executable, arguments?, working_dir, environment?}，直接启动并记录这个应用。两者给且只给一个<br>frames (integer, optional): '
                      '记录几帧，默认 1<br>max_duration_ms (integer, optional): 最长记录多久，默认 1000<br>start_after_ms (integer, optional): '
                      '应用启动后多久开始记录，默认 5000<br>gpu_clocks (string, optional): base（锁基准频率，默认）、boost、unaltered<br>'
                      'architecture / metric_set_name (string, optional): Nsight 列出的名称<br>multi_pass_metrics (boolean, optional): 多遍采集更多指标，'
                      '要求每遍画面相同<br>real_time_shader_profiler (boolean, optional)<br>timeout_s (number, optional): 默认 240<br>output_dir '
                      '(string, optional): 产物目录，绝对路径，默认新建一个',
     'returns_raw': 'ok (bool)<br>data (dict): {tables, output_dir, saved_paths, saved_file_count}，session_id 方式还有 {session_id, replay}；tables '
                    '每项为 {table, path, columns, row_count}，内容用 artifact.read_table 读取；output_dir 可交给 trace.load 按事件归因。'
                    '<br>artifacts (list)<br>error (dict|null): native_tool_unavailable；external_tool_failed；external_tool_timeout；'
                    'replacements_not_traced；replay_workload_failed<br>meta (dict)',
     'param_names': ['session_id', 'application', 'frames', 'max_duration_ms', 'start_after_ms', 'gpu_clocks', 'architecture', 'metric_set_name',
                     'multi_pass_metrics', 'real_time_shader_profiler', 'timeout_s', 'output_dir'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'session_id': {'description': '已打开的回放', 'type': 'string', 'minLength': 1},
                                     'application': {'type': 'object',
                                                     'properties': {'executable': {'type': 'string', 'minLength': 1},
                                                                    'arguments': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 1000},
                                                                    'working_dir': {'type': 'string', 'minLength': 1},
                                                                    'environment': {'type': 'object', 'additionalProperties': {'type': 'string'}}},
                                                     'required': ['executable', 'working_dir'],
                                                     'additionalProperties': False},
                                     'frames': {'type': 'integer', 'minimum': 1, 'maximum': 15},
                                     'max_duration_ms': {'type': 'integer', 'minimum': 1, 'maximum': 60000},
                                     'start_after_ms': {'type': 'integer', 'minimum': 0, 'maximum': 600000},
                                     'gpu_clocks': {'type': 'string', 'enum': ['base', 'boost', 'unaltered']},
                                     'architecture': {'type': 'string', 'minLength': 1},
                                     'metric_set_name': {'type': 'string', 'minLength': 1},
                                     'multi_pass_metrics': {'type': 'boolean'},
                                     'real_time_shader_profiler': {'type': 'boolean'},
                                     'timeout_s': {'type': 'number', 'minimum': 1, 'maximum': 3600},
                                     'output_dir': {'description': '产物目录，绝对路径', 'type': 'string', 'minLength': 1}},
                      'required': [],
                      'oneOf': [{'required': ['session_id']}, {'required': ['application']}],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['renderdoc', 'nvidia'],
     'effects': ['external_tool', 'artifact_write'],
     'evidence_kind': None,
     'path_inputs': [{'name': 'output_dir', 'access': 'write'}]},
]
