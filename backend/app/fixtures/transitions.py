"""状态变化只修改本批指定字段。保留其他样本原值，再与独立渲染的整批预期比较。"""
from copy import deepcopy


def transition(batch, recipe, status):
    result = deepcopy(batch.rows)
    changes = recipe.pending if status == "interrupted" else recipe.completed
    for index, modifications in changes.items():
        row = result[index]
        for field, value in modifications.items():
            if field.endswith("_ref") and value:
                value = f"LAB-{batch.id}-{value}"
            row["fields"][field] = value
    return result


def differences(batch, recipe):
    if batch.status not in ("changed", "interrupted"):
        return []
    initial = recipe.render(batch.id, "ready")
    return [
        {"id": row["id"], "field": key, "before": start["fields"].get(key), "after": value}
        for start, row in zip(initial, batch.rows, strict=True)
        for key, value in row["fields"].items()
        if value != start["fields"].get(key)
    ]
