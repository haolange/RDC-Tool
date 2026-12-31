"""Definitions of the graph.* operations."""

_SESSION = [{'requires': 'session_id',
             'via_tools': ['capture.open_file', 'capture.open_replay'],
             'reason': 'This tool operates on a live replay session.'}]
_CERTAINTY = (
    'certainty 从强到弱：exact（API 记录的操作，如 copy、index fetch、load op、深度写入关闭）、derived（由绑定状态或 shader 代码推出，'
    '但不保证实际生效）、inferred（记录允许的最大范围，实际可能更少，如未解析方向的读写绑定、部分覆盖后可能残留的旧内容）、unresolved。')
_STATE_EVENTS = (
    '捕获记录不区分读写绑定的方向，也不说明深度目标是否被写入；最多在这么多个事件上读取管线状态和 shader 代码来判定，默认 256，0 表示只用记录。'
    '判定结果随 session 缓存，再次调用会继续处理剩余部分；尚未判定的数量见 unresolved_accesses')
_TAIL = '读取后恢复原事件。<br>artifacts (list)<br>error (dict|null)<br>meta (dict)'
_PROPERTIES = {
    'session_id': {'description': 'session_id (str)', 'type': 'string'},
    'resource_id': {'description': '纹理或 buffer 的 resource_id', 'type': 'string'},
    'max_state_events': {'description': _STATE_EVENTS, 'type': 'integer', 'minimum': 0, 'maximum': 100000},
    'offset': {'description': '分页起点，默认 0', 'type': 'integer', 'minimum': 0},
}


def _limit(meaning: str, default: int, maximum: int) -> dict:
    return {'description': f'{meaning}，默认 {default}', 'type': 'integer', 'minimum': 1, 'maximum': maximum}


OPERATIONS = [
  {'name': 'graph.get_render_graph',
  'description': '返回 Pass 与资源版本之间的依赖图：谁产生、谁消费、哪些输出没有人读。',
  'parameter_raw': 'session_id (string)<br>offset / limit (integer, optional): 按 Pass 分页，边归属其消费者所在页，默认 0 / 100'
                   f'<br>max_state_events (integer, optional): {_STATE_EVENTS}',
  'returns_raw': 'ok (bool)<br>data (dict): {session_id, granularity, passes, edges, inputs_from_before_frame, unread_outputs, resources, totals, '
                 'pagination, unresolved_accesses}。edges[] 为 {from, to, resource_id, version, kind, usages, certainty}，from/to 是 '
                 'event.list_passes 的 index；kind=read 是读取，load 是 load op 载入，persist 表示后一次写入可能只覆盖了一部分、旧内容可能仍在。'
                 'inputs_from_before_frame 是帧开始前就有、帧内又会被改写的内容（例如 TAA history）。unread_outputs 是帧内无人读取的版本：'
                 'overwritten_unread、discarded 或 frame_end（帧结束时仍在，可能供呈现、回读或下一帧使用，不能直接当作冗余）。'
                 f'依赖按整个资源计算，单个资源的 mip/slice 级依赖用 graph.get_resource_versions。{_CERTAINTY}{_TAIL}',
  'param_names': ['session_id', 'offset', 'limit', 'max_state_events'],
  'prerequisites': _SESSION,
  'input_schema': {'type': 'object',
                   'properties': {'session_id': _PROPERTIES['session_id'],
                                  'offset': _PROPERTIES['offset'],
                                  'limit': _limit('返回的 Pass 数量', 100, 1000),
                                  'max_state_events': _PROPERTIES['max_state_events']},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position_temporary'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'graph.get_resource_versions',
  'description': '返回资源在帧内的写版本：每个版本由哪个 Pass 写出、被谁读取、旧内容是否保留。不给 resource_id 时列出所有被写资源的生命周期。',
  'parameter_raw': 'session_id (string)<br>resource_id (string, optional)<br>granularity (string, optional): resource（默认）或 '
                   'subresource；后者逐 mip/slice 计算，需要 resource_id<br>offset / limit (integer, optional): 对生命周期列表或 '
                   f'subresource 分页，默认 0 / 100（subresource 为 64）<br>max_state_events (integer, optional): {_STATE_EVENTS}',
  'returns_raw': 'ok (bool)<br>data (dict): 都含 session_id、granularity、unresolved_accesses。无 resource_id：{lifetimes, pagination}，每项含 version_count、first_pass、last_pass、'
                 'read_before_first_write、producers、last_outcome；有 resource_id：{resource, versions} 或 {resource, subresources, '
                 'pagination, accesses_covering_all_subresources_by_default}。版本 0 是帧开始前的内容。'
                 'previous_content 说明写入时旧内容的去向：replaced（先被清除或丢弃）、loaded（load op 载入）、may_persist（可能只覆盖了一部分）。'
                 'outcome：consumed、carried（无人直接读取，但可能残留到下一版本）、overwritten_unread、discarded、frame_end。'
                 'accesses_covering_all_subresources_by_default 是记录没有给出范围、按覆盖全部 mip/slice 处理的访问数。'
                 f'{_CERTAINTY}{_TAIL}',
  'param_names': ['session_id', 'resource_id', 'granularity', 'offset', 'limit', 'max_state_events'],
  'prerequisites': _SESSION,
  'input_schema': {'type': 'object',
                   'properties': {'session_id': _PROPERTIES['session_id'],
                                  'resource_id': _PROPERTIES['resource_id'],
                                  'granularity': {'description': 'resource（默认）或 subresource', 'type': 'string',
                                                  'enum': ['resource', 'subresource']},
                                  'offset': _PROPERTIES['offset'],
                                  'limit': _limit('返回数量', 100, 1000),
                                  'max_state_events': _PROPERTIES['max_state_events']},
                   'required': ['session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position_temporary'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'graph.trace_provenance',
  'description': '从某个资源（可限定事件和像素）反向追踪它的内容依赖哪些资源版本、由哪些事件写出。',
  'parameter_raw': 'session_id (string)<br>resource_id (string)<br>event_id (integer, optional): 追踪该事件执行后的内容，默认帧结束<br>'
                   'pixel (object, optional): {x, y, mip?, slice?, sample?}，用 pixel history 把第一步限定到真正写入该像素的事件<br>'
                   'max_depth (integer, optional): 默认 8<br>max_nodes (integer, optional): 默认 200<br>'
                   f'max_state_events (integer, optional): {_STATE_EVENTS}',
  'returns_raw': 'ok (bool)<br>data (dict): {session_id, root, nodes, edges, frontier, resources, pixel_writer_events, unresolved_accesses}。'
                 '节点是资源版本（resource_id@version），边从来源指向结果。只计入写出该版本的事件自己的输入，同一 Pass 内无关的 draw 不会混入。'
                 'frontier 列出追踪停止的位置：before_frame（帧开始前的内容，如静态贴图、上一帧结果）、cpu_write、untracked_inputs（加速结构构建）、'
                 'max_depth、max_nodes。像素级限定只作用于起点，更早的来源仍按整个资源计算。'
                 f'{_CERTAINTY}{_TAIL}',
  'param_names': ['session_id', 'resource_id', 'event_id', 'pixel', 'max_depth', 'max_nodes', 'max_state_events'],
  'prerequisites': _SESSION,
  'input_schema': {'type': 'object',
                   'properties': {'session_id': _PROPERTIES['session_id'],
                                  'resource_id': _PROPERTIES['resource_id'],
                                  'event_id': {'description': '追踪该事件执行后的内容，默认帧结束', 'type': 'integer', 'minimum': 1},
                                  'pixel': {'description': '把第一步限定到写入该像素的事件',
                                            'type': 'object',
                                            'properties': {name: {'type': 'integer', 'minimum': 0}
                                                           for name in ('x', 'y', 'mip', 'slice', 'sample')},
                                            'required': ['x', 'y'],
                                            'additionalProperties': False},
                                  'max_depth': _limit('追踪层数', 8, 64),
                                  'max_nodes': _limit('节点上限', 200, 2000),
                                  'max_state_events': _PROPERTIES['max_state_events']},
                   'required': ['session_id', 'resource_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position_temporary'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'graph.diff_captures',
  'description': '对齐两个已打开的捕获并列出结构差异：Pass、action、资源、绑定、shader 和管线状态。',
  'parameter_raw': 'session_id (string): 基准捕获<br>other_session_id (string): 对比捕获，须在同一 context 中打开<br>'
                   'offset / limit (integer, optional): 对 differences 分页，默认 0 / 100<br>'
                   'max_state_events (integer, optional): 两个捕获合计最多在这么多个事件上读取管线状态，默认 256；'
                   '每个 Pass 的第一个 action 优先',
  'returns_raw': 'ok (bool)<br>data (dict): {identical, passes:{aligned, only_left, only_right}, unmatched_actions, '
                 'resources:{aligned_by, changed, only_left, only_right}, differences, pagination, coverage}；left 是 session_id，right 是 '
                 'other_session_id。每个对齐都给出 basis：Pass 为 marker、structure、attachments、order；资源为 name、name_only（同名但规格不同）、'
                 'output、usage、binding、first_use（名字与规格相同、数量也相同的资源按首次使用的顺序配对）。differences 按基准捕获的执行顺序排列，'
                 'kind 为 count（顶点、实例或 group 数）、start（依次为起始 index、base vertex、起始 vertex、起始 instance）、access（资源使用）、'
                 'shader（equal_at 给出仍相同的指纹级别，见 shader.get_fingerprint）、state（绑定、push constant、顶点输入和固定管线状态）；同一差异出现在多个事件时合并，events 最多列 16 个。'
                 'coverage 给出需要比较状态的 draw/dispatch 数与实际比较数，全部比较过后 identical 才可能为 true，且不比较资源内容：buffer 或贴图数据不同不会出现在这里。'
                 f'最先出现的差异不一定是根因。两个 session 都在{_TAIL}',
  'param_names': ['session_id', 'other_session_id', 'offset', 'limit', 'max_state_events'],
  'prerequisites': _SESSION,
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': '基准捕获的 session_id', 'type': 'string'},
                                  'other_session_id': {'description': '对比捕获的 session_id', 'type': 'string'},
                                  'offset': _PROPERTIES['offset'],
                                  'limit': _limit('返回的差异数量', 100, 1000),
                                  'max_state_events': {'description': '两个捕获合计读取管线状态的事件上限，默认 256',
                                                       'type': 'integer', 'minimum': 0, 'maximum': 100000}},
                   'required': ['session_id', 'other_session_id'],
                   'additionalProperties': False},
  'scope': 'replay',
  'effects': ['replay_position_temporary'],
  'evidence_kind': None,
  'path_inputs': []},
]
