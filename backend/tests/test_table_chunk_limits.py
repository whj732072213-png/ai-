from app.requirement.chunker import MAX_TABLE_CHARS, MAX_TABLE_ROWS, _table_chunks, _table_to_markdown


def test_scenario_a_chars_over_limit_rows_under_limit():
    rows = [["字段", "说明"]] + [[f"字段{i}", "内容" * 250] for i in range(1, 11)]
    parts = _table_chunks(rows)
    assert len(parts) > 1
    for part in parts:
        assert "| 字段 | 说明 |" in part
        assert len(part) <= MAX_TABLE_CHARS


def test_scenario_b_rows_over_limit():
    rows = [["id", "name"]] + [[str(i), f"n{i}"] for i in range(1, 61)]
    parts = _table_chunks(rows)
    assert len(parts) > 1
    for part in parts:
        assert "| id | name |" in part
        lines = part.splitlines()
        assert len(lines) <= MAX_TABLE_ROWS + 1
    joined_cells = sum(len(part) for part in parts)
    total_md = _table_to_markdown(rows)
    assert joined_cells >= len(total_md) - 1


def test_scenario_c_single_oversized_row_not_truncated():
    long_text = "x" * 4500
    rows = [["字段"], [long_text]]
    parts = _table_chunks(rows)
    assert any(long_text in part for part in parts)
    oversized = [part for part in parts if long_text in part]
    assert len(oversized) == 1
    assert len(oversized[0]) > MAX_TABLE_CHARS


def test_scenario_d_empty_cells_positions_preserved():
    rows = [["a", "b", "c"], [None, "x", ""], ["1", None, "3"]]
    parts = _table_chunks(rows)
    assert len(parts) == 1
    md = parts[0]
    assert "|  | x |  |" in md
    assert "| 1 |  | 3 |" in md


def test_scenario_e_header_only_table():
    parts = _table_chunks([["a", "b"]])
    assert len(parts) == 1
    assert "| a | b |" in parts[0]


def test_scenario_f_header_only_with_empty_cells():
    parts = _table_chunks([[None, "b"]])
    assert len(parts) == 1
    assert "|  | b |" in parts[0]
