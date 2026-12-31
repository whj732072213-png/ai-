"""Safe, execution-time assertion diagnostics. Default deny values.

Only server-controlled, exact operation + path + type/unit declarations can
disclose scalars. This module never performs requests or changes verdicts.
"""
from __future__ import annotations
import math
import re
from typing import Any

MAX_ITEMS = 5
KEY = "assertion_diagnostics_v1"
_ALLOWED_REASONS = {"VALUE_MISMATCH","TYPE_MISMATCH","PATH_MISSING","NON_JSON",
                    "STATUS_MISMATCH","CONTAINS_MISSING","SCHEMA_MISMATCH",
                    "DETAIL_UNAVAILABLE"}
_SENSITIVE = re.compile(r"token|password|secret|credential|auth|cookie|signature|(?:ticket|order)[_.-]?(?:id|no|number|code)|(?:^|[._-])ticket$|身份证|邮箱|e[_-]?mail|(?:phone|mobile|idcard|identity|user.?name)|票号|订单号|姓名|手机号|证件",re.I)
_SAFE_PATH = re.compile(r"^\$?(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
_SAFE_LABEL = re.compile(r"^[\u4e00-\u9fffA-Za-z0-9 _-]{1,40}$")
_SAFE_UNITS = {"fen","yuan","count","ms","s","status_code","percent","none"}
_MAX_NUMBER = 2**53-1


def sensitive_field(key):
    return bool(_SENSITIVE.search(str(key)))


def identifier_field(key):
    # In a business payload even a plain "id" can be a ticket number.
    # Keep this separate from inline URL policy: masking an ordinary id must
    # not by itself prevent dispatch.
    return str(key).casefold().replace("_", "").replace("-", "") in {
        "id", "oldid", "newid", "mapping", "mappings",
    }


def sensitive_path(path):
    text = str(path or "")
    return bool(_SENSITIVE.search(text) or re.search(r"(?:^|[.])name$", text, re.I)
                or any(identifier_field(part.partition("[")[0]) for part in text.split(".")))


def stored_diagnostics(payload, secrets):
    """Redact older snapshots on read without changing their assertion or step numbers."""
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        return None
    items = []
    for item in payload["items"]:
        if not isinstance(item, dict):
            return None
        row = dict(item)
        if sensitive_path(row.get("path")) or any(
            _sensitive_value(row.get(side), secrets) for side in ("expected", "actual", "delta")
        ):
            row.update(expected={"state":"hidden"}, actual={"state":"hidden"})
            row.pop("delta", None)
            row.pop("path", None)
        if any(_sensitive_value(row.get(field), secrets) for field in ("field", "path")):
            row.pop("path", None)
            row["field"] = "响应字段"
        items.append(row)
    return {**payload, "items":items}


def redact_known_values(value, forbidden):
    """Mask the newly discovered sensitive mismatch, including echoes. Never
    reuse the redacted comparison for the assertion verdict."""
    if isinstance(value,dict):
        return {k:redact_known_values(v,forbidden) for k,v in value.items()}
    if isinstance(value,list):
        return [redact_known_values(v,forbidden) for v in value]
    if type(value) in (int,float,bool) and any(str(v) == str(value) for v in forbidden):
        return "***"
    if isinstance(value,str):
        for v in sorted(set(str(x) for x in forbidden if x is not None and str(x)),key=len,reverse=True):
            value=value.replace(v,"***")
    return value


def value_type(value):
    if value is None: return "null"
    if type(value) is bool: return "boolean"
    if type(value) is int: return "integer"
    if type(value) is float: return "number"
    if type(value) is str: return "string"
    if type(value) is dict: return "object"
    if type(value) is list: return "array"
    return "unknown"


def _sensitive_value(value, secrets):
    text = str(value)
    return any(secret and str(secret) in text for secret in secrets)


def _visible(value, declared, secrets, enum=None):
    if _sensitive_value(value,secrets):
        return False
    if declared=="integer":
        return type(value) is int and abs(value)<=_MAX_NUMBER
    if declared=="number":
        return type(value) is float and math.isfinite(value) and abs(value)<=_MAX_NUMBER
    if declared=="boolean":
        return type(value) is bool
    if declared=="enum":
        return (type(value) is str and isinstance(enum,list) and value in enum
                and len(value)<=40 and bool(_SAFE_LABEL.fullmatch(value)))
    if declared=="status_code":
        return type(value) is int and 100<=value<=599
    return False


def safe_item(index, comparison, *, request, base_url, policy, secrets, dynamic=False):
    kind=comparison["kind"]
    reason=comparison["reason"]
    if reason not in _ALLOWED_REASONS:
        reason="DETAIL_UNAVAILABLE"
    path=comparison.get("path","")
    expected=comparison.get("expected")
    actual=comparison.get("actual")
    found=comparison.get("found",False)
    item={"assertion":index,"kind":kind,"operator":comparison.get("operator","equals"),
          "field":"响应字段" if kind=="jsonpath" else "HTTP 状态码" if kind in ("status_code","status_not_in") else "响应校验",
          "reason":reason,"expected":{"state":"hidden"},"actual":{"state":"hidden"}}
    if kind in ("status_code","status_not_in"):
        vals=expected if type(expected) is list else [expected]
        if vals and len(vals)<=10 and all(_visible(v,"status_code",secrets) for v in vals):
            item["expected"]={"state":"visible","type":"status_code_set" if type(expected) is list else "integer","value":expected}
        if _visible(actual,"status_code",secrets):
            item["actual"]={"state":"visible","type":"integer","value":actual}
        return item
    if kind!="jsonpath" or dynamic or sensitive_path(path) or not _SAFE_PATH.fullmatch(str(path)):
        return item
    method=(request.get("method") or "GET").upper()
    template=request.get("path_template") or request.get("path")
    # The approved template must match the executed static path. Dynamic
    # segments are intentionally not supported by this first safe policy.
    if not isinstance(template,str) or template != request.get("path",template) or any(x in template for x in ("{","}","?","#")):
        return item
    matching = [p for p in policy if type(p) is dict and
        p.get("base_url")==base_url and p.get("method")==method and
        p.get("path_template")==template and p.get("path")==path]
    if len(matching)!=1:
        return item
    rule=matching[0]
    label,unit,declared=rule.get("label"),rule.get("unit"),rule.get("type")
    if (not isinstance(label,str) or not _SAFE_LABEL.fullmatch(label) or _SENSITIVE.search(label) or
            unit not in _SAFE_UNITS or declared not in ("integer","number","boolean","enum")):
        return item
    # Either side containing a known secret masks both, including enum labels.
    if _sensitive_value(expected,secrets) or (found and _sensitive_value(actual,secrets)):
        return item
    item.update(field=label,path=path,unit=unit)
    if _visible(expected,declared,secrets,rule.get("values")):
        item["expected"]={"state":"visible","type":value_type(expected),"value":expected}
    else:
        item["expected"]={"state":"hidden","type":value_type(expected)}
    if not found:
        item["actual"]={"state":"missing"} if reason=="PATH_MISSING" else {"state":"unavailable"}
    elif actual is None:
        item["actual"]={"state":"null","type":"null"}
    elif _visible(actual,declared,secrets,rule.get("values")):
        item["actual"]={"state":"visible","type":value_type(actual),"value":actual}
    else:
        item["actual"]={"state":"hidden","type":value_type(actual)}
    if (item["actual"]["state"]==item["expected"]["state"]=="visible"
        and type(actual) is type(expected) and type(actual) in (int,float)):
        delta=actual-expected
        if math.isfinite(delta) and abs(delta)<=_MAX_NUMBER:
            item["delta"]=delta
    return item


def envelope(items, failed_total):
    return {"version":1,"failed_total":failed_total,"items":items[:MAX_ITEMS]}
