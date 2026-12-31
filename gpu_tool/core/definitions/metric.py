"""Definitions of the metric.* operations."""

_SESSION = {'description': '已打开的回放', 'type': 'string', 'minLength': 1}
_DEVICE = {'description': 'device.list 返回的 Android 设备', 'type': 'string', 'minLength': 1}
_NEEDS_SESSION = [{'requires': 'session_id',
                   'via_tools': ['capture.open_file', 'capture.open_replay'],
                   'reason': 'This tool operates on a live replay session.'}]
_EVENT_RANGE = {'type': 'object',
                'properties': {'start_event_id': {'type': 'integer', 'minimum': 0},
                               'end_event_id': {'type': 'integer', 'minimum': 0}},
                'required': ['start_event_id', 'end_event_id'],
                'additionalProperties': False}
_SAMPLES = {'description': '保留的采样次数；每次采样都完整回放一遍', 'type': 'integer', 'minimum': 1, 'maximum': 16}
_WARMUP = {'description': '采样前丢弃的回放次数', 'type': 'integer', 'minimum': 0, 'maximum': 4}
_MEASUREMENT_SET = {'type': 'object',
                    'properties': {'conditions': {'type': 'object', 'required': ['backend', 'device', 'workload']},
                                   'measurements': {'type': 'array', 'minItems': 1,
                                                    'items': {'type': 'object', 'required': ['metric', 'scope', 'method']}}},
                    'required': ['conditions', 'measurements']}
_CONDITIONS = ('conditions 为 {backend, device, api, workload, warmup, clock_state}，读不到的条件写 unknown；'
               'workload 含捕获的 sha256 与当时生效的 shader 替换。')

OPERATIONS = [
    {'name': 'metric.list',
     'description': '列出一次回放或一台 Android 设备能测量的指标，可按分类、来源或关键字筛选。',
     'parameter_raw': 'session_id (string, optional): 已打开的回放<br>device_id (string, optional): device.list 返回的 Android 设备；'
                      '列出它的驱动注册的 counter，供 trace.collect 使用。两者给且只给一个<br>category (string, optional): compute、memory、occupancy、latency、bandwidth、'
                      'rasterization<br>source (string, optional): 数据来源，例如 gpu_timestamp、pipeline_statistics、nvperf、gpuperfapi、'
                      'vk_khr_performance_query、perfetto<br>query (string, optional): 匹配名称、原生类别与说明<br>offset / limit '
                      '(integer, optional): 分页，默认 0 / 200',
     'returns_raw': 'ok (bool)<br>data (dict): {session_id 或 device_id, metrics, pagination, unusable_sources}；每项指标为 {metric_id, name, unified, category, '
                    'unit, source, native_category, mapping}。unified 是跨厂商统一名称；mapping 为 equivalent（各家定义相同）、approximate'
                    '（只在类别上可比）、native_only（只对该厂商有意义）。unusable_sources 列出识别到 GPU 但没能启用的厂商计数库及原因，'
                    '解锁步骤见 device.get_capabilities。<br>artifacts (list)<br>error (dict|null): 本机 GPU 的指标只有打开捕获后才知道，此时返回 '
                    'metrics_need_replay<br>meta (dict)',
     'param_names': ['session_id', 'device_id', 'category', 'source', 'query', 'offset', 'limit'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'session_id': _SESSION,
                                     'device_id': _DEVICE,
                                     'category': {'type': 'string', 'enum': ['compute', 'memory', 'occupancy', 'latency', 'bandwidth',
                                                                             'rasterization']},
                                     'source': {'description': '数据来源', 'type': 'string', 'minLength': 1},
                                     'query': {'description': '匹配名称、原生类别与说明的关键字', 'type': 'string'},
                                     'offset': {'type': 'integer', 'minimum': 0},
                                     'limit': {'type': 'integer', 'minimum': 1, 'maximum': 2000}},
                      'required': [],
                      'oneOf': [{'required': ['session_id']}, {'required': ['device_id']}],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['renderdoc', 'android'],
     'effects': [],
     'evidence_kind': None,
     'path_inputs': []},
    {'name': 'metric.describe',
     'description': '返回一个指标的完整说明：原生 id、原生类别、单位、来源和跨厂商映射。',
     'parameter_raw': 'session_id (string, optional): 已打开的回放<br>device_id (string, optional): device.list 返回的 Android 设备。两者给且只给一个'
                      '<br>metric_id (string): metric.list 返回的 metric_id，回放中也可用 unified 名称',
     'returns_raw': 'ok (bool)<br>data (dict): {metric}<br>artifacts (list)<br>error (dict|null): 没有这个指标时返回 '
                    'metric_not_found<br>meta (dict)',
     'param_names': ['session_id', 'device_id', 'metric_id'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'session_id': _SESSION,
                                     'device_id': _DEVICE,
                                     'metric_id': {'description': 'metric_id 或 unified 名称', 'type': 'string', 'minLength': 1}},
                      'required': ['metric_id'],
                      'oneOf': [{'required': ['session_id']}, {'required': ['device_id']}],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['renderdoc', 'android'],
     'effects': [],
     'evidence_kind': None,
     'path_inputs': []},
    {'name': 'metric.sample',
     'description': '在回放中逐事件测量一组指标。',
     'parameter_raw': 'session_id (string): 已打开的回放<br>metric_ids (array): metric_id 或 unified 名称<br>event_range (object, optional): '
                      '{start_event_id, end_event_id}，默认整帧<br>samples (integer, optional): 默认 1；要比较两次测量时至少 2<br>'
                      'warmup (integer, optional): 默认 0',
     'returns_raw': 'ok (bool)<br>data (dict): {session_id, conditions, measurements, restored_event_id, replay_state_restored}；'
                    + _CONDITIONS +
                    '每项 measurement 为 {metric, scope: event, method, passes, summary, events:[{event_id, samples}]}，数值用原生单位；'
                    '百分比或比率在该事件上无定义时为 null。passes 是采集所需的回放遍数，厂商库不报告时为 unknown。'
                    '整个 measurements 与 conditions 可直接交给 metric.compare。<br>artifacts (list)<br>error (dict|null): '
                    'metric_not_found；metric_sample_failed（读取失败或两次采样测到的事件不同）<br>meta (dict)',
     'param_names': ['session_id', 'metric_ids', 'event_range', 'samples', 'warmup'],
     'prerequisites': _NEEDS_SESSION,
     'input_schema': {'type': 'object',
                      'properties': {'session_id': _SESSION,
                                     'metric_ids': {'type': 'array', 'minItems': 1, 'maxItems': 64,
                                                    'items': {'type': 'string', 'minLength': 1}},
                                     'event_range': _EVENT_RANGE,
                                     'samples': _SAMPLES,
                                     'warmup': _WARMUP},
                      'required': ['session_id', 'metric_ids'],
                      'additionalProperties': False},
     'scope': 'replay',
     'effects': ['replay_position_temporary'],
     'evidence_kind': 'measurement',
     'path_inputs': []},
    {'name': 'metric.get_event_durations',
     'description': '测量每个事件的 GPU 耗时，最慢的在前。',
     'parameter_raw': 'session_id (string): 已打开的回放<br>event_range (object, optional): {start_event_id, end_event_id}，默认整帧<br>'
                      'samples (integer, optional): 默认 1；要比较两次测量时至少 2<br>warmup (integer, optional): 默认 0<br>'
                      'max_events (integer, optional): 默认 200；结果要交给 metric.compare 时不能少于实际测量的事件数',
     'returns_raw': 'ok (bool)<br>data (dict): {session_id, conditions, measurements, restored_event_id, replay_state_restored}，与 metric.sample 相同，只含 gpu_duration 一项指标（单位秒），events 按耗时降序并截到 '
                    'max_events，summary 仍覆盖全部事件。事件在 GPU 上会重叠执行，耗时之和不是整帧耗时；整帧用 '
                    'metric.get_frame_timing。<br>artifacts (list)<br>error (dict|null): 驱动没有 GPU timestamp 时返回 '
                    'event_timing_unavailable<br>meta (dict)',
     'param_names': ['session_id', 'event_range', 'samples', 'warmup', 'max_events'],
     'prerequisites': _NEEDS_SESSION,
     'input_schema': {'type': 'object',
                      'properties': {'session_id': _SESSION,
                                     'event_range': _EVENT_RANGE,
                                     'samples': _SAMPLES,
                                     'warmup': _WARMUP,
                                     'max_events': {'type': 'integer', 'minimum': 1, 'maximum': 100000}},
                      'required': ['session_id'],
                      'additionalProperties': False},
     'scope': 'replay',
     'effects': ['replay_position_temporary'],
     'evidence_kind': 'measurement',
     'path_inputs': []},
    {'name': 'metric.get_frame_timing',
     'description': '用原生 GPU timestamp 测量整帧回放的耗时。',
     'parameter_raw': 'session_id (string): 已打开的回放<br>samples (integer, optional): 默认 3<br>warmup (integer, optional): 默认 1',
     'returns_raw': 'ok (bool)<br>data (dict): {session_id, conditions, measurements, restored_event_id, replay_state_restored}；'
                    + _CONDITIONS +
                    'measurements 只有一项 {metric: frame_gpu_duration, scope: frame, method: whole_replay_timestamps, range, samples}，单位秒。'
                    '范围是单队列完整回放：不含初始内容恢复，含回放自身的调度间隙，不是原应用的帧时间。<br>artifacts (list)<br>'
                    'error (dict|null): 运行时没有 FrameGPUDuration 或当前回放未枚举它时返回 frame_timing_unavailable；'
                    '采样失败、不完整或时间戳无效返回 frame_timing_sample_failed。从不用事件耗时之和或 CPU 时间代替。<br>meta (dict)',
     'param_names': ['session_id', 'samples', 'warmup'],
     'prerequisites': _NEEDS_SESSION,
     'input_schema': {'type': 'object',
                      'properties': {'session_id': _SESSION, 'samples': _SAMPLES, 'warmup': _WARMUP},
                      'required': ['session_id'],
                      'additionalProperties': False},
     'scope': 'replay',
     'effects': ['replay_position_temporary'],
     'evidence_kind': 'measurement',
     'path_inputs': []},
    {'name': 'metric.compare',
     'description': '判断两次测量的差异是否超过噪声。测量条件不一致时拒绝比较。',
     'parameter_raw': 'baseline (object): metric.sample、metric.get_event_durations 或 metric.get_frame_timing 的 {conditions, measurements}<br>'
                      'candidate (object): 改动后的同类结果<br>restored (object, optional): 撤销改动后再测的结果，用来估计机器自身的漂移<br>'
                      'event_pairs (array, optional): [{baseline_event_id, candidate_event_id}]；比较两个捕获的逐事件指标时必填<br>'
                      'limit (integer, optional): 逐事件差异最多返回多少条，默认 50',
     'returns_raw': 'ok (bool)<br>data (dict): {confidence, comparisons, metrics_not_in_every_set, unverified_conditions, workloads}；'
                    '每项比较为 {metric, scope, baseline, candidate, restored?, difference, relative, interval, drift?, verdict}，'
                    'difference 是 candidate 减 baseline，interval 是它的 Welch 置信区间，verdict 为 lower、higher、within_noise 或 '
                    'undetermined（每侧至少要 2 次采样）；区间必须整个超出 drift 才判定有变化。逐事件指标给出变化最大的 events，'
                    '可相加的单位另给 total。unverified_conditions 列出两侧都读不到的条件（例如时钟状态），结论在这些条件不变的前提下成立。'
                    '<br>artifacts (list)<br>error (dict|null): measurement_conditions_differ（details.differences 列出不同的条件）；'
                    'event_pairs_required<br>meta (dict)',
     'param_names': ['baseline', 'candidate', 'restored', 'event_pairs', 'limit'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'baseline': _MEASUREMENT_SET,
                                     'candidate': _MEASUREMENT_SET,
                                     'restored': _MEASUREMENT_SET,
                                     'event_pairs': {'type': 'array', 'minItems': 1,
                                                     'items': {'type': 'object',
                                                               'properties': {'baseline_event_id': {'type': 'integer', 'minimum': 0},
                                                                              'candidate_event_id': {'type': 'integer', 'minimum': 0}},
                                                               'required': ['baseline_event_id', 'candidate_event_id'],
                                                               'additionalProperties': False}},
                                     'limit': {'type': 'integer', 'minimum': 1, 'maximum': 1000}},
                      'required': ['baseline', 'candidate'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': [],
     'effects': [],
     'evidence_kind': None,
     'path_inputs': []},
]
