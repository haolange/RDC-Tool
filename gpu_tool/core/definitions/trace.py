"""Definitions of the trace.* operations."""

_GAPS = ('gaps 列出这次记录缺了什么，每项为 {code, message}：no_render_stages、no_counters、no_event_labels、no_durations、undated_events、'
         'data_lost、processes_not_distinguished、driver_message。')
_STORED = ('{trace_id, source, conditions, groupings, duration_s, span_count, labelled_events, metrics, gaps, raw_files, trace_path, saved_paths}；'
           'groupings 是 trace.query 对它可用的 group_by；labelled_events 是能对应到捕获事件的数量；conditions 与 metric.sample 相同，'
           '读不到的写 unknown。' + _GAPS)

OPERATIONS = [
    {'name': 'trace.collect',
     'description': '记录一段 GPU 工作的耗时与硬件指标。回放按事件归因；直接记录设备只看时间线。',
     'parameter_raw': 'session_id (string, optional): 已打开的回放；记录期间由 GPU Tool 反复回放它<br>device_id (string, optional): '
                      'device.list 返回的 Android 设备；记录设备当时正在做的事。两者给且只给一个<br>source (string, optional): renderdoc'
                      '（RenderDoc 逐事件测量）、perfetto（Android 驱动的 counter 与 render stage）、nsight（NVIDIA GPU Trace，需已装 '
                      'Nsight Graphics）。默认：Android 上的回放和设备用 perfetto，其余用 renderdoc<br>metric_ids (array, optional): '
                      'metric.list 返回的 metric_id；nsight 不支持逐个选择<br>duration_s (number, optional): 记录多久，perfetto 默认 2，'
                      'nsight 默认 1；renderdoc 不使用<br>sampling_period_us (integer, optional): perfetto 的 counter 采样间隔，默认 1000<br>per_draw (boolean, optional): '
                      '让 Android 驱动逐 draw 记录；只有较新的系统和驱动支持，开销更大，默认 false',
     'returns_raw': 'ok (bool)<br>data (dict): ' + _STORED + 'session_id 方式还返回 restored_event_id 与 replay_state_restored。<br>'
                    'artifacts (list)<br>error (dict|null): gpu_tracing_unavailable（驱动没有注册 GPU 数据源）；metric_not_found；'
                    'native_tool_unavailable；replacements_not_traced（nsight 回放的是原始捕获，不含当前 shader 替换）；'
                    'replay_workload_failed；unrecognized_format（厂商导出不含可用内容，原始文件保留）<br>meta (dict)',
     'param_names': ['session_id', 'device_id', 'source', 'metric_ids', 'duration_s', 'sampling_period_us', 'per_draw'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'session_id': {'description': '已打开的回放', 'type': 'string', 'minLength': 1},
                                     'device_id': {'description': 'device.list 返回的 Android 设备', 'type': 'string', 'minLength': 1},
                                     'source': {'type': 'string', 'enum': ['renderdoc', 'perfetto', 'nsight']},
                                     'metric_ids': {'type': 'array', 'minItems': 1, 'maxItems': 64,
                                                    'items': {'type': 'string', 'minLength': 1}},
                                     'duration_s': {'description': '记录时长，秒', 'type': 'number', 'minimum': 0.1, 'maximum': 60},
                                     'sampling_period_us': {'description': 'counter 采样间隔，微秒', 'type': 'integer', 'minimum': 50,
                                                            'maximum': 1000000},
                                     'per_draw': {'description': '让 Android 驱动逐 draw 记录', 'type': 'boolean'}},
                      'required': [],
                      'oneOf': [{'required': ['session_id']}, {'required': ['device_id']}],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['renderdoc', 'android', 'nvidia'],
     'effects': ['replay_position_temporary', 'artifact_write'],
     'evidence_kind': 'measurement',
     'path_inputs': []},
    {'name': 'trace.load',
     'description': '读入在别处录制的 Perfetto trace 或 Nsight GPU Trace 导出，使其可用 trace.query 查询。原文件不移动。',
     'parameter_raw': 'path (string): Perfetto trace 文件，或 Nsight auto-export 的目录或其中一个表格；绝对路径<br>session_id (string, optional): '
                      '这段记录对应的捕获的回放；给出后，带 EID 标签的工作可以按 pass 归并',
     'returns_raw': 'ok (bool)<br>data (dict): ' + _STORED + '<br>artifacts (list)<br>error (dict|null): 内容不是已知格式时返回 '
                    'unrecognized_format 与原始文件路径<br>meta (dict)',
     'param_names': ['path', 'session_id'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'path': {'description': 'trace 文件或导出目录的绝对路径', 'type': 'string', 'minLength': 1},
                                     'session_id': {'description': '对应捕获的回放', 'type': 'string', 'minLength': 1}},
                      'required': ['path'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['renderdoc', 'android', 'nvidia'],
     'effects': ['artifact_write'],
     'evidence_kind': None,
     'path_inputs': [{'name': 'path', 'access': 'read'}]},
    {'name': 'trace.query',
     'description': '按事件、pass、时间片段或固定时间间隔汇总一份 trace；各来源的返回结构相同。',
     'parameter_raw': 'trace_id (string): trace.collect 或 trace.load 返回的 trace_id<br>group_by (string): event（捕获事件）、pass（捕获的 '
                      'pass，没有对应关系时为驱动自己的 render pass）、span（来源中同一队列上的同名工作，例如一种渲染阶段）、interval（等长时间段）<br>metric_ids '
                      '(array, optional): 默认全部<br>time_range (object, optional): {start_s, end_s}，只统计这段时间，片段按重叠比例计入<br>'
                      'interval_s (number, optional): group_by=interval 时每段多长，默认把整段分成 100 份<br>order_by (string, optional): '
                      'duration 或某个 metric_id，从大到小；默认按事件或时间顺序<br>offset / limit (integer, optional): 分页，默认 0 / 100',
     'returns_raw': 'ok (bool)<br>data (dict): {trace_id, source, group_by, rows, metrics, gaps, pagination}；每行为 {group, start_s, duration_s, '
                    'occupied_s, occurrences, duration_per_occurrence_s, metrics}。duration_s 是片段时长之和，occupied_s 是去掉重叠后的时间；'
                    'interval 的 duration_s 是这段的长度，occupied_s 是其中 GPU 有工作的时间。来源没有时间线时 start_s 与 occupied_s 为 null。'
                    'metrics 按 metric_id 给出 {value, aggregate, samples, coverage, undersampled}：'
                    'aggregate 为 sum 或 mean；coverage 是有采样覆盖的时间比例；undersampled 表示这组工作短于采样间隔，数值只能当估计。<br>'
                    'artifacts (list)<br>error (dict|null): trace_grouping_unavailable（details.groupings 列出可用的分组）；not_found；'
                    'metric_not_found<br>meta (dict)',
     'param_names': ['trace_id', 'group_by', 'metric_ids', 'time_range', 'interval_s', 'order_by', 'offset', 'limit'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'trace_id': {'type': 'string', 'minLength': 1},
                                     'group_by': {'type': 'string', 'enum': ['event', 'pass', 'span', 'interval']},
                                     'metric_ids': {'type': 'array', 'minItems': 1, 'maxItems': 64,
                                                    'items': {'type': 'string', 'minLength': 1}},
                                     'time_range': {'type': 'object',
                                                    'properties': {'start_s': {'type': 'number', 'minimum': 0},
                                                                   'end_s': {'type': 'number', 'minimum': 0}},
                                                    'required': ['start_s', 'end_s'],
                                                    'additionalProperties': False},
                                     'interval_s': {'type': 'number', 'minimum': 0.000001},
                                     'order_by': {'description': 'duration 或 metric_id', 'type': 'string', 'minLength': 1},
                                     'offset': {'type': 'integer', 'minimum': 0},
                                     'limit': {'type': 'integer', 'minimum': 1, 'maximum': 2000}},
                      'required': ['trace_id', 'group_by'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': [],
     'effects': [],
     'evidence_kind': 'measurement',
     'path_inputs': []},
]
