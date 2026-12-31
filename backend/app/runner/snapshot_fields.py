"""只在 SQL 中抽取核对所需的执行快照字段，保留 SQLite 的原始 JSON 类型。"""
from sqlalchemy import case, func

from app.runner.outcomes import MESSAGES


def integer_field(snapshot, path):
    # json_extract 本身会把 true / false 转成 1 / 0。诊断编号、步骤和版本不可混用。
    return case((func.json_type(snapshot, path) == "integer", func.json_extract(snapshot, path)))


def saved_outcome(snapshot):
    # 没有标记兼容旧记录。显式空值或未知标记统一要求复核，不回传保存的任意文本。
    key = "$.outcome_code"
    value = func.json_extract(snapshot, key)
    return case(
        (func.json_type(snapshot, key).is_(None), None),
        (value.in_(tuple(MESSAGES)), value),
        else_="UNKNOWN_OUTCOME",
    )
