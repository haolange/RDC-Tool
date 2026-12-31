"""Definitions of the arm.* operations: Streamline in its own terms."""

_TIMEOUT = {'description': '最长运行时间，秒', 'type': 'number', 'minimum': 1, 'maximum': 14400}
_OUTPUT = {'description': '产物目录，绝对路径', 'type': 'string', 'minLength': 1}

OPERATIONS = [
    {'name': 'arm.collect_streamline',
     'description': '用 Streamline 的 headless 模式采集一个 Android 应用，直到该应用退出。应用须为 debuggable，否则需要 root。',
     'parameter_raw': 'device_id (string): device.list 返回的 Android 设备<br>package (string): 应用包名<br>configuration_path (string): 从 '
                      'Streamline 导出的 configuration.xml，决定采集哪些 counter；绝对路径<br>activity (string, optional): 由脚本启动的 '
                      'activity，不给则须自己启动应用<br>activity_arguments (string, optional): 传给 am start 的参数<br>timeout_s '
                      '(number, optional): 默认 300<br>output_dir (string, optional): 产物目录，默认新建一个',
     'returns_raw': 'ok (bool)<br>data (dict): {device_id, capture_path, output_dir, saved_paths, saved_file_count}；capture_path 可交给 '
                    'arm.report_streamline。<br>artifacts (list)<br>error (dict|null): native_tool_unavailable；external_tool_failed；'
                    'external_tool_timeout<br>meta (dict)',
     'param_names': ['device_id', 'package', 'configuration_path', 'activity', 'activity_arguments', 'timeout_s', 'output_dir'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'device_id': {'description': 'device.list 返回的 Android 设备', 'type': 'string', 'minLength': 1},
                                     'package': {'type': 'string', 'pattern': '^[A-Za-z][A-Za-z0-9_]*([.][A-Za-z][A-Za-z0-9_]*)+$'},
                                     'configuration_path': {'description': 'configuration.xml 的绝对路径', 'type': 'string', 'minLength': 1},
                                     'activity': {'type': 'string', 'minLength': 1},
                                     'activity_arguments': {'type': 'string', 'minLength': 1},
                                     'timeout_s': _TIMEOUT,
                                     'output_dir': _OUTPUT},
                      'required': ['device_id', 'package', 'configuration_path'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['arm'],
     'effects': ['external_tool', 'artifact_write'],
     'evidence_kind': None,
     'path_inputs': [{'name': 'configuration_path', 'access': 'read'}, {'name': 'output_dir', 'access': 'write'}]},
    {'name': 'arm.report_streamline',
     'description': '把 Streamline 的 .apc 采集导出为 CSV 表格，列名保持 Streamline 原样。',
     'parameter_raw': 'capture_path (string): .apc 采集或 headless 模式产生的 .apc.zip；绝对路径<br>reports (array, optional): timeline、callpath、'
                      'function、log、opencl、bookmarks，默认 timeline<br>timeout_s (number, optional): 默认 300<br>output_dir '
                      '(string, optional): 产物目录，默认新建一个',
     'returns_raw': 'ok (bool)<br>data (dict): {capture_path, tables, output_dir, saved_paths, saved_file_count}；tables 每项为 {table, path, '
                    'columns, row_count}，内容用 artifact.read_table 读取。<br>artifacts (list)<br>error (dict|null): '
                    'native_tool_unavailable；external_tool_failed；unrecognized_format<br>meta (dict)',
     'param_names': ['capture_path', 'reports', 'timeout_s', 'output_dir'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'capture_path': {'description': '采集的绝对路径', 'type': 'string', 'minLength': 1},
                                     'reports': {'type': 'array', 'minItems': 1, 'maxItems': 6,
                                                 'items': {'type': 'string',
                                                           'enum': ['timeline', 'callpath', 'function', 'log', 'opencl', 'bookmarks']}},
                                     'timeout_s': _TIMEOUT,
                                     'output_dir': _OUTPUT},
                      'required': ['capture_path'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['arm'],
     'effects': ['artifact_write'],
     'evidence_kind': None,
     'path_inputs': [{'name': 'capture_path', 'access': 'read'}, {'name': 'output_dir', 'access': 'write'}]},
]
