"""Definitions of the apple.* operations: Xcode's Metal command line tools in their own terms."""

_TIMEOUT = {'description': '最长运行时间，秒', 'type': 'number', 'minimum': 1, 'maximum': 14400}

OPERATIONS = [
    {'name': 'apple.inspect_gputrace',
     'description': '用 gpudebug 查看 .gputrace：命令、资源、性能数据。trace 只能在同型号、同系统的 Mac 上回放。',
     'parameter_raw': 'trace_path (string): .gputrace 的绝对路径<br>commands (array): 依次交给 gpudebug 的命令，例如 list、go performance、info、fetch；'
                      '先用 list 看当前层级<br>timeout_s (number, optional): 默认 300',
     'returns_raw': 'ok (bool)<br>data (dict): {trace_path, commands, output, output_truncated, output_dir, saved_paths, saved_file_count}；'
                    'output 是 gpudebug 的原文，最多末尾 256 KiB，完整内容在 saved_paths 里。<br>artifacts (list)<br>error (dict|null): '
                    'native_tool_unavailable；external_tool_failed<br>meta (dict)',
     'param_names': ['trace_path', 'commands', 'timeout_s'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'trace_path': {'description': '.gputrace 的绝对路径', 'type': 'string', 'minLength': 1},
                                     'commands': {'type': 'array', 'minItems': 1, 'maxItems': 100,
                                                  'items': {'type': 'string', 'minLength': 1}},
                                     'timeout_s': _TIMEOUT},
                      'required': ['trace_path', 'commands'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['apple'],
     'effects': ['artifact_write'],
     'evidence_kind': None,
     'path_inputs': [{'name': 'trace_path', 'access': 'read'}]},
    {'name': 'apple.collect_performance',
     'description': '用 metalperftrace 取回 macOS 最近一段时间保存的 Metal 性能记录，并给出它自己的汇总。',
     'parameter_raw': 'last (string): 多久以内，例如 5m、2h<br>timeout_s (number, optional): 默认 300<br>output_dir (string, optional): 产物目录，'
                      '绝对路径，默认新建一个',
     'returns_raw': 'ok (bool)<br>data (dict): {last, records, output_dir, saved_paths, saved_file_count}；records 每项为 {record_path, overview}，'
                    'overview 是 metalperftrace overview --json 的原样内容。没有记录时 records 为空。<br>artifacts (list)<br>'
                    'error (dict|null): native_tool_unavailable；external_tool_failed；unrecognized_format<br>meta (dict)',
     'param_names': ['last', 'timeout_s', 'output_dir'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'last': {'description': '例如 5m、2h', 'type': 'string', 'pattern': '^[1-9][0-9]*[smhd]$'},
                                     'timeout_s': _TIMEOUT,
                                     'output_dir': {'description': '产物目录，绝对路径', 'type': 'string', 'minLength': 1}},
                      'required': ['last'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['apple'],
     'effects': ['artifact_write'],
     'evidence_kind': None,
     'path_inputs': [{'name': 'output_dir', 'access': 'write'}]},
]
