"""有限顺序业务链：声明式变量，运行内存作用域，不执行用户脚本。"""
from copy import deepcopy
import json
import re
import secrets
import string
import time
import uuid
from urllib.parse import quote, quote_plus

NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,63}$')
TEMPLATE = re.compile(r'\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}')
JSON_PATH = re.compile(r'^\$(?:\.[A-Za-z_][A-Za-z0-9_-]*|\[\d+\])*$')
KINDS = {'value', 'uuid', 'random_string', 'random_int', 'timestamp'}


class VariableError(ValueError):
    pass


def _entries(request, key):
    rows = request.get(key) or []
    if not isinstance(rows, list) or len(rows) > 50:
        raise VariableError(f'{key} 必须是最多50条的配置列表')
    names = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('name'), str) or not NAME.fullmatch(row['name']):
            raise VariableError(f'{key} 的变量名需为字母或下划线开头，最多64字符')
        if row['name'] in names:
            raise VariableError(f'{key} 中变量名重复：{row["name"]}')
        names.add(row['name'])
        if 'sensitive' in row and type(row['sensitive']) is not bool:
            raise VariableError('变量敏感标记必须为布尔值')
    return rows


def validate_config(request):
    if not isinstance(request, dict):
        raise VariableError('接口请求必须为对象')
    for row in _entries(request, 'variables'):
        kind = row.get('type', 'value')
        if kind not in KINDS:
            raise VariableError('不支持的变量生成方式')
        if kind == 'value' and (not isinstance(row.get('value'), (str, int, float, bool)) or row.get('value') is None):
            raise VariableError('固定变量值需为字符串、数字或布尔值')
        if kind == 'random_string' and (type(row.get('length', 12)) is not int or not 1 <= row.get('length', 12) <= 128):
            raise VariableError('随机字符串长度需在1至128之间')
        if kind == 'random_int':
            low, high = row.get('min', 1), row.get('max', 1000000)
            if type(low) is not int or type(high) is not int or not -2147483648 <= low <= high <= 2147483647:
                raise VariableError('随机整数范围无效')
    for row in _entries(request, 'extract'):
        source, path = row.get('source', 'json'), row.get('path', '')
        if source not in ('json', 'header') or not isinstance(path, str):
            raise VariableError('提取来源仅支持JSON或响应头')
        if source == 'json' and not JSON_PATH.fullmatch(path):
            raise VariableError('JSON提取路径应为 $.field 或 $.items[0].id，不支持脚本或通配符')
        if source == 'header' and not re.fullmatch(r'[A-Za-z0-9-]{1,128}', path):
            raise VariableError('响应头名称无效')
        if 'required' in row and type(row['required']) is not bool:
            raise VariableError('提取必需标记必须为布尔值')


def _json_closing_braces(text):
    """原始文本里的相邻对象可以有两个右括号，字符串里的错误引用仍须拦截。"""
    if not text.lstrip().startswith(('{', '[')):
        return False

    def valid(item):
        if isinstance(item, list):
            return all(valid(child) for child in item)
        return not isinstance(item, str) or '}}' not in item

    try:
        # 只检查括号位置，包含所有键和重复字段。原始请求不重新编码。
        return valid(json.loads(text, object_pairs_hook=lambda pairs: [x for pair in pairs for x in pair]))
    except (ValueError, RecursionError):
        return False


def referenced_names(value):
    if isinstance(value, str):
        remaining = TEMPLATE.sub('0', value)
        if '{{' in remaining or ('}}' in remaining and not _json_closing_braces(remaining)):
            raise VariableError('变量引用格式无效，请使用 {{variable_name}}')
        return set(TEMPLATE.findall(value))
    if isinstance(value, dict):
        return set().union(*(referenced_names(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(referenced_names(v) for v in value)) if value else set()
    return set()


def validate_dependencies(cases, token='', *, sequence=False):
    available = {'token'} if token else set()
    for index, case in enumerate(cases, 1):
        request = case.request or {}
        validate_config(request)
        if not sequence:
            available = {'token'}  # 保留旧独立用例无静态Token时按未鉴权执行的行为。
        for row in _entries(request, 'variables'):
            missing = referenced_names(row.get('value')) - available
            if missing:
                raise VariableError(f'第{index}步固定变量引用尚未定义：{", ".join(sorted(missing))}')
            available.add(row['name'])
        payload = {k: v for k, v in request.items() if k not in ('variables', 'extract')}
        missing = (referenced_names(payload) | referenced_names(case.assertions or [])) - available
        if missing:
            raise VariableError(f'第{index}步引用尚未定义：{", ".join(sorted(missing))}；请配置前置提取或变量')
        available.update(row['name'] for row in _entries(request, 'extract') if row.get('required', True))


class SequenceContext:
    def __init__(self, token=''):
        self.values = {'token': token} if token else {}
        self.secrets = [token] if token else []
        self.failed = False
        self.failed_step = None

    def render(self, value):
        if isinstance(value, dict):
            return {k: self.render(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.render(v) for v in value]
        if not isinstance(value, str):
            return value
        referenced_names(value)  # 未闭合或非法引用也必须在发请求前报错。
        def lookup(match):
            name = match.group(1)
            if name not in self.values:
                raise VariableError(f'变量 {name} 未定义，未发送请求')
            return self.values[name]
        exact = TEMPLATE.fullmatch(value)
        if exact:
            return deepcopy(lookup(exact))
        return TEMPLATE.sub(lambda match: str(lookup(match)), value)

    def _remember_secret(self, value):
        if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value):
            self.secrets.append(str(value))

    def prepare(self, request, assertions):
        from app.runner.executor import _is_sensitive_param
        validate_config(request)
        for row in _entries(request, 'variables'):
            kind = row.get('type', 'value')
            if kind == 'uuid': value = str(uuid.uuid4())
            elif kind == 'timestamp': value = int(time.time() * 1000)
            elif kind == 'random_string': value = ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(row.get('length', 12)))
            elif kind == 'random_int': value = row.get('min', 1) + secrets.randbelow(row.get('max', 1000000) - row.get('min', 1) + 1)
            else: value = self.render(row['value'])
            self.values[row['name']] = value
            if row.get('sensitive', True) or _is_sensitive_param(row['name']): self._remember_secret(value)
        return self.render({k: v for k, v in request.items() if k not in ('variables', 'extract')}), self.render(assertions)

    def extract(self, request, response):
        from app.runner.executor import _extract_found, _is_sensitive_param
        from app.runner.assertion_diagnostics import sensitive_path
        values = {}
        errors = []
        for row in _entries(request, 'extract'):
            if row.get('source', 'json') == 'header':
                value = response.headers.get(row['path']); found = value is not None
            else:
                try: value, found = _extract_found(response.json(), row['path'])
                except ValueError: value, found = None, False
            valid = found and value is not None and isinstance(value, (str, int, float, bool)) and value != ''
            if not valid:
                if row.get('required', True): errors.append(row['name'])
                continue
            values[row['name']] = value
            if (row.get('sensitive', True) or _is_sensitive_param(row['name']) or _is_sensitive_param(row['path'])
                    or sensitive_path(row['name']) or sensitive_path(row['path'])):
                self._remember_secret(value)
        if errors:
            raise VariableError('必需响应变量提取失败：' + ', '.join(errors))
        return values

    def sanitize(self, value):
        if isinstance(value, dict): return {k: self.sanitize(v) for k, v in value.items()}
        if isinstance(value, list): return [self.sanitize(v) for v in value]
        if isinstance(value, (int, float)) and str(value) in self.secrets: return '***'
        if isinstance(value, str):
            variants = {variant for secret in self.secrets for variant in (secret, quote(secret, safe=''), quote_plus(secret, safe=''))}
            for secret in sorted(variants, key=len, reverse=True):
                value = value.replace(secret, '***')
        return value
