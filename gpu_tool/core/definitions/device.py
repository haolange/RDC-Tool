"""Definitions of the device.* operations."""

OPERATIONS = [
    {'name': 'device.list',
     'description': '列出可以在其上回放或测量的 GPU：本机的，以及 adb 已连接的 Android 设备。',
     'parameter_raw': '无',
     'returns_raw': 'ok (bool)<br>data (dict): {devices, unusable_backends}；devices 的每一项是 {device_id, vendor, name, driver, '
                    'backend, location, apis, pci_device_id, architecture}，读不到的字段写 unknown。本机 GPU 的 device_id '
                    '可用于 capture.open_replay 的 options.device_id，Android 设备的可用于 trace.collect。unusable_backends 说明哪个 backend 没能参与枚举及原因，'
                    '因此空列表不等于没有 GPU。<br>artifacts (list)<br>error (dict|null)<br>meta (dict)',
     'param_names': [],
     'prerequisites': [],
     'input_schema': {'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False},
     'scope': 'global',
     'backends': ['renderdoc', 'android', 'apple'],
     'effects': [],
     'evidence_kind': None,
     'path_inputs': []},
    {'name': 'device.get_capabilities',
     'description': '列出一个 GPU 能提供的观测能力、缺失原因和解锁步骤。优化前先查它，再决定用哪类度量。',
     'parameter_raw': 'device_id (string, optional): device.list 返回的 GPU<br>session_id (string, optional): '
                      '已打开的回放；能力从这次回放实际读取。两者给且只给一个',
     'returns_raw': 'ok (bool)<br>data (dict): {device, capabilities}；每项能力为 {name, state, backend, source, operations, reason, '
                    'unlock}。name 为 event_timing、frame_timing、pipeline_statistics、hardware_counters、hardware_trace、shader_debug、'
                    'pixel_history、native_isa。state 为 available（现在可用）、locked（做完 unlock 里的步骤后可用）、unverified'
                    '（须在设备上打开捕获才能判断）、unsupported（这个设备、驱动或 API 不提供）。同一能力可以由多个 '
                    'backend 提供，各占一项。同厂商有多个 GPU 且未指定 '
                    'device_id 时，device.name 为 unknown。<br>artifacts (list)<br>error (dict|null)<br>meta (dict)',
     'param_names': ['device_id', 'session_id'],
     'prerequisites': [],
     'input_schema': {'type': 'object',
                      'properties': {'device_id': {'description': 'device.list 返回的 GPU', 'type': 'string', 'minLength': 1},
                                     'session_id': {'description': '已打开的回放', 'type': 'string', 'minLength': 1}},
                      'required': [],
                      'oneOf': [{'required': ['device_id']}, {'required': ['session_id']}],
                      'additionalProperties': False},
     'scope': 'global',
     'backends': ['renderdoc', 'android', 'apple'],
     'effects': [],
     'evidence_kind': None,
     'path_inputs': []},
]
