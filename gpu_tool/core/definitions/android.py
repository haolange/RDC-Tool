"""Definitions of the android.* operations: the tracing service on an Android device, in Perfetto's terms."""

_DEVICE = {'description': 'device.list 返回的 Android 设备', 'type': 'string', 'minLength': 1}

OPERATIONS = [
    {'name': 'android.list_gpu_data_sources',
     'description': '列出设备的 GPU 驱动向 Perfetto 注册的数据源及其 counter。用来判断这台设备能不能采集，不需要 root。',
     'parameter_raw': 'device_id (string): device.list 返回的 Android 设备',
     'returns_raw': 'ok (bool)<br>data (dict): {device_id, counters, render_stages, others}；counters 每项为 {data_source, metrics}，'
                    'render_stages 与 others 是数据源名称。三者都为空说明驱动没有注册任何 GPU 数据源。<br>artifacts (list)<br>'
                    'error (dict|null): adb_command_failed<br>meta (dict)',
     'param_names': ['device_id'],
     'prerequisites': [],
     'input_schema': {'type': 'object', 'properties': {'device_id': _DEVICE}, 'required': ['device_id'], 'additionalProperties': False},
     'scope': 'global',
     'backends': ['android'],
     'effects': [],
     'evidence_kind': None,
     'path_inputs': []},
    {'name': 'android.collect_perfetto',
     'description': '用你自己的 Perfetto 配置在设备上录制，返回原始 trace。统一采集用 trace.collect；需要 ftrace、功耗等其他数据源时用这个。',
     'parameter_raw': 'device_id (string): device.list 返回的 Android 设备<br>config (string): protobuf 文本格式的 TraceConfig，必须自带 '
                      'duration_ms<br>timeout_s (number, optional): 最长等待多久，默认 120<br>output_dir (string, optional): 产物目录，'
                      '绝对路径，默认新建一个',
     'returns_raw': 'ok (bool)<br>data (dict): {device_id, trace_path, output_dir, saved_paths, saved_file_count}；trace_path 可交给 '
                    'trace.load，或在 https://ui.perfetto.dev 打开。<br>artifacts (list)<br>error (dict|null): perfetto_failed；'
                    'external_tool_timeout<br>meta (dict)',
     'param_names': ['device_id', 'config', 'timeout_s', 'output_dir'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'device_id': _DEVICE,
                                     'config': {'description': 'protobuf 文本格式的 TraceConfig', 'type': 'string', 'minLength': 1,
                                                'maxLength': 262144},
                                     'timeout_s': {'type': 'number', 'minimum': 1, 'maximum': 3600},
                                     'output_dir': {'description': '产物目录，绝对路径', 'type': 'string', 'minLength': 1}},
                      'required': ['device_id', 'config'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['android'],
     'effects': ['artifact_write'],
     'evidence_kind': None,
     'path_inputs': [{'name': 'output_dir', 'access': 'write'}]},
]
