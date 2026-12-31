"""Definitions of the artifact.* operations."""

OPERATIONS = [
  {'name': 'artifact.cleanup',
  'description': '根据指定条件（如会话、前缀、时间或大小阈值）清理 artifacts。',
  'parameter_raw': 'session_id (string, optional): session_id (str, 可选): 会话 ID<br>older_than_ms '
                   '(integer, optional): older_than_ms (int, 可选): 清理早于指定毫秒数的 artifacts<br>prefix '
                   '(string, optional): prefix (str, 可选): 用于过滤 artifacts 路径的前缀<br>max_total_bytes '
                   '(integer, optional): max_total_bytes (int, 可选): 清理 artifacts 直到总大小低于指定字节数',
  'returns_raw': 'ok (bool)<br>data (dict): {deleted, freed_bytes}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'older_than_ms', 'prefix', 'max_total_bytes'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str, 可选): 会话 ID',
                                                 'type': 'string'},
                                  'older_than_ms': {'description': 'older_than_ms (int, 可选): '
                                                                   '清理早于指定毫秒数的 artifacts',
                                                    'type': 'integer'},
                                  'prefix': {'description': 'prefix (str, 可选): 用于过滤 artifacts '
                                                            '路径的前缀',
                                             'type': 'string'},
                                  'max_total_bytes': {'description': 'max_total_bytes (int, 可选): '
                                                                     '清理 artifacts 直到总大小低于指定字节数',
                                                      'type': 'integer'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': ['artifact_delete'],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'artifact.diff_images',
  'description': 'Compare Pillow-decodable images (including PNG/JPEG) as normalized RGBA. Honor requested metrics; defaults are mse/max_abs/psnr. Optional SSIM averages valid 11x11 Gaussian windows (sigma 1.5, population covariance) over RGBA, requiring both dimensions >=11. Identical PSNR is null with infinite status. Diff images are opaque RGB; alpha differences are shown as gray. Optional region {x,y,width,height} compares the same in-bounds pixel rectangle in both images and exports that rectangle; no clamping, alignment or resize. Results report source_size and effective region. Metrics do not establish repair acceptance.',
  'parameter_raw': 'image_a_path (string): image_a_path (str): 第一张图片的文件路径<br>image_b_path '
                   '(string): image_b_path (str): 第二张图片的文件路径<br>metrics (array, optional): metrics '
                   "(list[str], 可选): 需要计算的指标列表，例如 ['psnr', 'ssim', 'max_abs', "
                   "'mse']; unsupported metrics fail before file reads<br>output_path (string, optional): output_path (str, 可选): 差异图的输出路径",
  'returns_raw': 'ok (bool)<br>data (dict): {metrics: {identical, source_size, region, mse, max_abs, psnr, psnr_status, ssim (when requested), diff_path (with output_path)}}<br>artifacts '
                 '(list)<br>error (dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['image_a_path', 'image_b_path', 'metrics', 'output_path', 'region'],
  'prerequisites': [],
  'input_schema': {'type': 'object',
                   'properties': {'image_a_path': {'description': 'image_a_path (str): 第一张图片的文件路径',
                                                   'type': 'string'},
                                  'image_b_path': {'description': 'image_b_path (str): 第二张图片的文件路径',
                                                   'type': 'string'},
                                  'metrics': {'description': 'metrics (list[str], 可选): '
                                                             "需要计算的指标列表，例如 ['psnr', 'ssim', "
                                                             "'max_abs', 'mse']",
                                              'type': 'array',
                                              'items': {'type': 'string', 'enum': ['mse', 'max_abs', 'psnr', 'ssim']}, 'minItems': 1},
                                  'region': {'type': 'object', 'properties': {'x': {'type': 'integer', 'minimum': 0}, 'y': {'type': 'integer', 'minimum': 0}, 'width': {'type': 'integer', 'minimum': 1}, 'height': {'type': 'integer', 'minimum': 1}}, 'required': ['x', 'y', 'width', 'height'], 'additionalProperties': False, 'description': 'Same pixel rectangle in both images; out-of-bounds is an error. Output diff has this region size.'},
                                  'output_path': {'description': 'output_path (str, 可选): 差异图的输出路径',
                                                  'type': 'string'}},
                   'required': ['image_a_path', 'image_b_path'],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': ['artifact_write'],
  'evidence_kind': None,
  'path_inputs': [{'name': 'image_a_path', 'access': 'read'},
                  {'name': 'image_b_path', 'access': 'read'},
                  {'name': 'output_path', 'access': 'write'}]},
  {'name': 'artifact.list',
  'description': '列出当前会话生成的所有 artifacts，便于后续清理或归档。',
  'parameter_raw': 'session_id (string, optional): session_id (str, 可选): 会话 ID，缺省时列出全局 '
                   'artifacts<br>prefix (string, optional): prefix (str, 可选): 用于过滤 artifacts 路径的前缀',
  'returns_raw': 'ok (bool)<br>data (dict): {artifacts}<br>artifacts (list)<br>error '
                 '(dict|null)<br>meta (dict)<br>projections (dict, 可选)',
  'param_names': ['session_id', 'prefix'],
  'prerequisites': [{'requires': 'session_id',
                     'via_tools': ['capture.open_file', 'capture.open_replay'],
                     'reason': 'This tool operates on a live replay session.'}],
  'input_schema': {'type': 'object',
                   'properties': {'session_id': {'description': 'session_id (str, 可选): 会话 '
                                                                'ID，缺省时列出全局 artifacts',
                                                 'type': 'string'},
                                  'prefix': {'description': 'prefix (str, 可选): 用于过滤 artifacts '
                                                            '路径的前缀',
                                             'type': 'string'}},
                   'required': [],
                   'additionalProperties': False},
  'scope': 'global',
  'backends': [],
  'effects': [],
  'evidence_kind': None,
  'path_inputs': []},
  {'name': 'artifact.read_table',
   'description': '读取厂商工具导出的分隔文本表格（.xls、.csv、.tsv），列名和单元格原样返回，不作解释。',
   'parameter_raw': 'path (string): 表格文件的绝对路径<br>offset / limit (integer, optional): 按行分页，默认 0 / 200',
   'returns_raw': 'ok (bool)<br>data (dict): {table, path, columns, row_count, rows, pagination}；第一行作为 columns，rows 的单元格都是'
                  '字符串。<br>artifacts (list)<br>error (dict|null): 不是分隔文本或超过 64 MiB 时返回 unrecognized_format<br>meta (dict)',
   'param_names': ['path', 'offset', 'limit'],
   'prerequisites': [],
   'input_schema': {'type': 'object',
                    'properties': {'path': {'description': '表格文件的绝对路径', 'type': 'string', 'minLength': 1},
                                   'offset': {'type': 'integer', 'minimum': 0},
                                   'limit': {'type': 'integer', 'minimum': 1, 'maximum': 5000}},
                    'required': ['path'],
                    'additionalProperties': False},
   'scope': 'global',
   'backends': [],
   'effects': [],
   'evidence_kind': None,
   'path_inputs': [{'name': 'path', 'access': 'read'}]},
]
