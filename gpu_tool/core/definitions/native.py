"""Definitions of the native.* operations: the vendors' own programs, unchanged."""

OPERATIONS = [
    {'name': 'native.list_tools',
     'description': '列出 GPU Tool 认识的厂商命令行程序，以及它们在本机上的位置、版本和缺失原因。',
     'parameter_raw': '无',
     'returns_raw': 'ok (bool)<br>data (dict): {tools}；每项为 {tool, vendor, purpose, available, path, source, version, reason, override, '
                    'documentation, mcp?}。source 为 explicit（由 override 环境变量指定）、path（在 PATH 中）、installed（厂商默认安装目录）、'
                    'bundled（随 GPU Tool 安装）。厂商没有公开版本参数时 version 为空。带 mcp 的是厂商自己的 MCP 服务，'
                    '应在 MCP 客户端里连接，不能用 native.run 运行。<br>artifacts (list)<br>error (dict|null)<br>meta (dict)',
     'param_names': [],
     'prerequisites': [],
     'input_schema': {'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False},
     'scope': 'global',
     'backends': [],
     'effects': [],
     'evidence_kind': None,
     'path_inputs': []},
    {'name': 'native.run',
     'description': '用厂商自己的参数运行它的命令行程序，直到它结束。没有对应统一操作的能力从这里使用。',
     'parameter_raw': 'tool (string): native.list_tools 列出的 tool<br>arguments (array): 原样传给程序的参数，不经过 shell<br>'
                      'output_dir (string, optional): 程序的产物目录，默认新建一个；目录必须是绝对路径<br>'
                      'working_dir (string, optional): 程序的工作目录，默认 output_dir，因此相对路径的产物会落在产物目录里<br>'
                      'timeout_s (number, optional): 程序最长运行多久，超时即终止，默认 300',
     'returns_raw': 'ok (bool)<br>data (dict): {tool, command, exit_code, duration_s, stdout, stdout_truncated, stderr, stderr_truncated, '
                    'stdout_path, stderr_path, output_dir, saved_paths, saved_file_count}。stdout 与 stderr 只含末尾 32 KiB，完整内容在对应'
                    '文件里。saved_paths 是程序在产物目录里新建或改写的文件，最多列 500 个。<br>artifacts (list)<br>error (dict|null): '
                    'native_tool_unknown；native_tool_unavailable；native_tool_is_server（厂商的 MCP 服务）；external_tool_failed'
                    '（退出码非 0，details 含退出码与输出）；external_tool_timeout<br>meta (dict)',
     'param_names': ['tool', 'arguments', 'output_dir', 'working_dir', 'timeout_s'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'tool': {'description': 'native.list_tools 列出的 tool', 'type': 'string', 'minLength': 1},
                                     'arguments': {'description': '原样传给程序的参数，不经过 shell', 'type': 'array',
                                                   'items': {'type': 'string'}, 'maxItems': 1000},
                                     'output_dir': {'description': '产物目录，绝对路径', 'type': 'string', 'minLength': 1},
                                     'working_dir': {'description': '工作目录，绝对路径', 'type': 'string', 'minLength': 1},
                                     'timeout_s': {'description': '最长运行时间，秒', 'type': 'number', 'minimum': 1, 'maximum': 14400}},
                      'required': ['tool', 'arguments'],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': [],
     'effects': ['external_tool', 'artifact_write'],
     'evidence_kind': None,
     'path_inputs': [{'name': 'output_dir', 'access': 'write'}, {'name': 'working_dir', 'access': 'read'}]},
]
