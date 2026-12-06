# -*- coding: utf-8 -*-
"""金标人工标注子集构建（docs/plans/25 · 产品拍板：≤1 人日 / 约 100 条 / 关键冲突歧义·信息不足·关键规则优先）。

抽样口径：
- 冲突与歧义确认 35 条：open 澄清（inconsistency/conflict 优先，ambiguity 补充），按需求去重后逐条确认真伪/类型；
- 信息不足需求 25 条：unknown+needs_review，跨文档轮转抽样；
- 关键需求复核 15 条：P0/P1 + 明确依据 + 有规则，跨文档轮转抽样；
- 关键规则与应有测试场景 25 条：取自上述选中需求下 explicit 且未确认的规则。

预计耗时：35×2min + 25×3min + 15×4min + 25×5min = 330min ≈ 5.5h；争议仲裁与收尾缓冲约 2h；合计 ≈ 7.5h ≤ 8h 上限。
未人工确认的预标注不计入金标。
"""
import sqlite3
from collections import defaultdict
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Font

DB = "backend/storage/autotest.db"
OUT = "backend/storage/pilot/golden-v1-subset.xlsx"


def q(con, sql, args=()):
    return con.execute(sql, args).fetchall()


def balanced(rows: list, key, quota: int) -> list:
    """按文档轮转均衡抽样。rows 为 (doc_id, ...) 元组，key 取 doc_id 的索引。"""
    by_doc = defaultdict(list)
    for row in rows:
        by_doc[row[key]].append(row)
    picked = []
    while len(picked) < quota and by_doc:
        for doc_id in list(by_doc):
            if len(picked) >= quota:
                break
            if by_doc[doc_id]:
                picked.append(by_doc[doc_id].pop(0))
            else:
                by_doc.pop(doc_id)
    return picked


def main():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row

    conflicts = [
        dict(row) for row in q(
            con,
            "SELECT c.id, c.requirement_id, c.kind, c.question, c.reason, c.status, r.document_id, r.title AS req_title "
            "FROM clarification c JOIN requirement r ON r.id=c.requirement_id AND r.deleted_at IS NULL "
            "WHERE c.kind IN ('inconsistency','conflict','ambiguity') AND (c.status IS NULL OR c.status='open') "
            "ORDER BY CASE c.kind WHEN 'inconsistency' THEN 0 WHEN 'conflict' THEN 1 ELSE 2 END, c.id",
        )
    ]
    # 同需求同类只保留一条，跨需求轮转均衡
    seen_req_kind = set()
    conflict_uniq = []
    for item in conflicts:
        key = (item["requirement_id"], item["kind"])
        if key in seen_req_kind:
            continue
        seen_req_kind.add(key)
        conflict_uniq.append(item)
    conflict_pick = [r for _, r in balanced([(i["document_id"], i) for i in conflict_uniq], 0, 35)]

    unknown_rows = [
        dict(row) for row in q(
            con,
            "SELECT id, document_id, module_name, title, description, confidence, clarifications, meta "
            "FROM requirement WHERE reasoning_type='unknown' AND review_status='needs_review' AND deleted_at IS NULL",
        )
    ]
    unknown_pick = [r for _, r in balanced([(i["document_id"], i) for i in unknown_rows], 0, 25)]

    explicit_rows = [
        dict(row) for row in q(
            con,
            "SELECT r.id, r.document_id, r.module_name, r.title, r.description, r.priority, r.review_status "
            "FROM requirement r WHERE r.reasoning_type='explicit' AND r.priority IN ('P0','P1') "
            "AND r.deleted_at IS NULL AND EXISTS(SELECT 1 FROM business_rule b WHERE b.requirement_id=r.id AND b.stale=0)",
        )
    ]
    req_pick = [r for _, r in balanced([(i["document_id"], i) for i in explicit_rows], 0, 15)]

    req_ids = [i["id"] for i in conflict_pick + unknown_pick + req_pick]
    rules = [
        dict(row) for row in q(
            con,
            f"SELECT b.id, b.requirement_id, b.name, b.description, b.is_explicit, b.needs_confirmation, "
            f"b.reasoning_type, b.rule_type FROM business_rule b "
            f"WHERE b.stale=0 AND b.requirement_id IN ({','.join('?' * len(req_ids))}) "
            f"AND b.is_explicit=1 AND b.needs_confirmation=0",
            req_ids,
        )
    ]
    rule_pick = [r for _, r in balanced([(i["requirement_id"], i) for i in rules], 0, 25)]
    rule_evidence = defaultdict(list)
    rule_ids = [i["id"] for i in rule_pick]
    for row in q(con, f"SELECT target_id, quote FROM evidence WHERE target_type='business_rule' AND target_id IN ({','.join('?'*len(rule_ids))})", rule_ids):
        rule_evidence[row["target_id"]].append(row["quote"])

    doc_names = {row["id"]: row["name"] for row in q(con, "SELECT id, name FROM document")}
    req_titles = {row["id"]: row["title"] for row in q(con, f"SELECT id, title FROM requirement WHERE id IN ({','.join('?'*len(req_ids))})", req_ids)}

    wb = Workbook()
    readme = wb.active
    readme.title = "标注说明"
    readme.append(["金标人工标注子集（约 100 条 · 上限 1 人日）"])
    readme.append(["流程", "AI 预标注（本表已填列）→ 业务负责人确认（关键项/真伪/正确性）→ 测试人员复核测试口径（应有场景/可判定）→ 争议项第二人仲裁"])
    readme.append(["类别与数量", "关键冲突/歧义 35 条（2min/条=70min）｜信息不足需求 25 条（3min/条=75min）｜关键需求复核 15 条（4min/条=60min）｜关键规则+应有测试场景 25 条（5min/条=125min）"])
    readme.append(["预计耗时", "合计 330 分钟（5.5 小时）+ 争议仲裁/收尾缓冲约 2 小时 ≈ 7.5 小时 ≤ 8 小时上限"])
    readme.append(["口径", "未人工确认的预标注不计入金标；争议项只由第二人仲裁后定稿；超过上限先收缩到「冲突/歧义 + 信息不足」子集（约 60 条）"])
    readme.append(["生成", f"由 docs/tools/build_golden_subset.py 生成于 {datetime.now().strftime('%Y-%m-%d %H:%M')}"])

    def fill(sheet, headers, rows, widths=None):
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        if widths:
            for idx, width in enumerate(widths, start=1):
                sheet.column_dimensions[chr(64 + idx)].width = width

    s1 = wb.create_sheet("1-冲突与歧义确认")
    fill(s1,
         ["澄清ID", "需求ID", "需求标题", "文档", "类型", "问题", "原因(AI预标注)", "人工:是否真冲突/歧义(是/否/误报)", "人工:歧义类型(矛盾/边界口径/接口数量/其他)", "人工:备注", "仲裁:备注"],
         [[i["id"], i["requirement_id"], i["req_title"][:40], doc_names.get(i["document_id"], ""), i["kind"],
           (i["question"] or "")[:200], (i["reason"] or "")[:200], "", "", "", ""] for i in conflict_pick],
         widths=[8, 8, 30, 20, 12, 40, 30, 22, 26, 22, 22])

    s2 = wb.create_sheet("2-信息不足需求")
    fill(s2,
         ["需求ID", "文档", "模块", "标题", "描述(AI预标注)", "置信度", "人工:是否关键需求(是/否/争议)", "人工:补充明确依据或判定不可测", "人工:备注", "仲裁:备注"],
         [[i["id"], doc_names.get(i["document_id"], ""), i["module_name"] or "", i["title"][:60], (i["description"] or "")[:200],
           i["confidence"], "", "", "", ""] for i in unknown_pick],
         widths=[8, 20, 14, 40, 40, 8, 16, 30, 22, 22])

    s3 = wb.create_sheet("3-关键需求复核")
    fill(s3,
         ["需求ID", "文档", "模块", "标题", "优先级", "审核状态", "人工:是否关键需求(是/否/争议)", "人工:表述是否正确(是/否/需改)", "人工:是否过细需合并(是/否)", "人工:备注", "仲裁:备注"],
         [[i["id"], doc_names.get(i["document_id"], ""), i["module_name"] or "", i["title"][:60], i["priority"],
           i["review_status"], "", "", "", "", ""] for i in req_pick],
         widths=[8, 20, 14, 40, 8, 10, 16, 16, 16, 22, 22])

    s4 = wb.create_sheet("4-关键规则与测试场景")
    fill(s4,
         ["规则ID", "需求ID", "需求标题", "规则名", "规则描述(AI预标注)", "证据引文(AI预标注)", "人工:是否关键规则(是/否/争议)", "人工:规则是否正确(是/否/需改)", "人工:应有测试场景(正/反/边界/状态/权限/幂等)", "人工:备注", "仲裁:备注"],
         [[i["id"], i["requirement_id"], req_titles.get(i["requirement_id"], "")[:40], i["name"] or "",
           (i["description"] or "")[:200], " | ".join(rule_evidence.get(i["id"], [])[:2])[:200], "", "", "", "", ""] for i in rule_pick],
         widths=[8, 8, 30, 24, 40, 40, 16, 16, 30, 22, 22])

    wb.save(OUT)
    con.close()
    print(f"子集已生成：{OUT}")
    print(f"冲突/歧义 {len(conflict_pick)} ｜ 信息不足 {len(unknown_pick)} ｜ 关键需求 {len(req_pick)} ｜ 关键规则 {len(rule_pick)}")
    print(f"合计 {len(conflict_pick) + len(unknown_pick) + len(req_pick) + len(rule_pick)} 条；预计 330min（5.5h）+ 仲裁缓冲 2h ≈ 7.5h ≤ 8h")


if __name__ == "__main__":
    main()
