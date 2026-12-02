"""通用重复检查：标准化 key + dict 一次遍历，O(n)，避免两两比较。"""


def find_duplicates(items: list, key_fn) -> list[dict]:
    """返回重复组明细：[{index, primary_index, key}]；首见者为主记录。"""
    first: dict[str, int] = {}
    duplicates: list[dict] = []
    for index, item in enumerate(items):
        key = key_fn(item)
        if not key:
            continue
        if key in first:
            duplicates.append({"index": index, "primary_index": first[key], "key": key})
        else:
            first[key] = index
    return duplicates
