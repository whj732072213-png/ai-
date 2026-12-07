# -*- coding: utf-8 -*-
"""金标人工标注精简包（docs/plans/25 · 产品拍板：≤1 人日 / 约 100 条）。

精简口径（按用户确认的优先级）：
- 关键冲突/歧义确认 40 条：open 澄清（inconsistency/conflict 优先，ambiguity 补充），
  同需求同类去重后跨文档轮转抽样；逐条确认「真伪 + 歧义类型」；
- 信息不足需求确认 30 条：unknown + needs_review，跨文档轮转抽样；
  确认「是否关键需求 + 补充明确依据或判定不可测」；
- 关键规则与应有测试场景 30 条：从冲突/歧义、信息不足、P0/P1 明确需求中取
  explicit 且未确认的规则（每需求至多 2 条），跨需求轮转抽样。

需求召回对照的金标「关键需求」来源：信息不足 sheet 30 条 + 规则 sheet 30 条所属需求（规则行带需求标题）。

预计耗时：40×2min + 30×3min + 30×5min = 320min ≈ 5.3h；争议仲裁/收尾缓冲约 2.5h；合计 ≈ 7.8h ≤ 8h 上限。
未人工确认的预标注不计入金标；golden-prestudy.xlsx 仅作候选池，不要求标完。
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


def balanced(rows: list, key: int, quota: int) -> list:
    """按 key 分组轮转抽样，返回元素列表（跨文档/跨需求均衡）。"""
    by_key = defaultdict(list)
    for row in rows:
        by_key[row[key]].append(row)
    picked = []
    while len(picked) < quota and by_key:
        for k in list(by_key):
            if len(picked) >= quota:
                break
            if by_key[k]:
                picked.append(by_key[k].pop(0))
            else:
                by_key.pop(k)
    return picked


def main():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row

    # ---- 1. 冲突/歧义 40 条 ----
    conflicts = [
        dict(row) for row in q(
            con,
            "SELECT c.id, c.requirement_id, c.kind, c.question, c.reason, c.status, r.document_id, r.title AS req_title "
            "FROM clarification c JOIN requirement r ON r.id=c.requirement_id AND r.deleted_at IS NULL "
            "WHERE c.kind IN ('inconsistency','conflict','ambiguity') AND (c.status IS NULL OR c.status='open') "
            "ORDER BY CASE c.kind WHEN 'inconsistency' THEN 0 WHEN 'conflict' THEN 1 ELSE 2 END, c.id",
        )
    ]
    seen = set()
    conflict_uniq = []
    for item in conflicts:
        key = (item["requirement_id"], item["kind"])
        if key in seen:
            continue
        seen.add(key)
        conflict_uniq.append(item)
    conflict_pick = [r for _, r in balanced([(i["document_id"], i) for i in conflict_uniq], 0, 40)]

    # ---- 2. 信息不足需求 30 条 ----
    unknown_rows = [
        dict(row) for row in q(
            con,
            "SELECT id, document_id, module_name, title, description, confidence "
            "FROM requirement WHERE reasoning_type='unknown' AND review_status='needs_review' AND deleted_at IS NULL",
        )
    ]
    unknown_pick = [r for _, r in balanced([(i["document_id"], i) for i in unknown_rows], 0, 30)]

    # ---- 3. 关键规则 30 条（来源需求 = 冲突/歧义 + 信息不足 + P0/P1 明确）----
    source_req_ids = [i["requirement_id"] for i in conflict_pick] + [i["id"] for i in unknown_pick]
    explicit_top = [
        dict(row) for row in q(
            con,
            "SELECT id, document_id FROM requirement WHERE reasoning_type='explicit' AND priority IN ('P0','P1') "
            "AND deleted_at IS NULL AND EXISTS(SELECT 1 FROM business_rule b WHERE b.requirement_id=requirement.id AND b.stale=0)",
        )
    ]
    explicit_pick_ids = [i["id"] for _, i in balanced([(i["document_id"], i) for i in explicit_top], 0, 200)]
    rule_source_ids = list(dict.fromkeys(source_req_ids + explicit_pick_ids))
    if not rule_source_ids:
        raise SystemExit("无可用规则来源")
    rules = [
        dict(row) for row in q(
            con,
            f"SELECT b.id, b.requirement_id, b.name, b.description, b.rule_type FROM business_rule b "
            f"WHERE b.stale=0 AND b.is_explicit=1 AND b.needs_confirmation=0 "
            f"AND b.requirement_id IN ({','.join('?' * len(rule_source_ids))})",
            rule_source_ids,
        )
    ]
    # 每需求至多 2 条，再跨需求轮转抽样
    per_req = defaultdict(list)
    for item in rules:
        if len(per_req[item["requirement_id"]]) < 2:
            per_req[item["requirement_id"]].append(item)
    flat = [item for items in per_req.values() for item in items]
    rule_pick = [r for _, r in balanced([(i["requirement_id"], i) for i in flat], 0, 30)]

    rule_evidence = defaultdict(list)
    rule_ids = [i["id"] for i in rule_pick]
    for row in q(con, f"SELECT target_id, quote FROM evidence WHERE target_type='business_rule' AND target_id IN ({','.join('?'*len(rule_ids))})", rule_ids):
        rule_evidence[row["target_id"]].append(row["quote"])
    # 旧资产兼容：生产库规则级证据当前为 0 行（规则证据机制上线前的存量），
    # 回退到所属需求的需求级证据引文，供人工确认规则时参考（标注说明中已注明来源）。
    req_evidence = defaultdict(list)
    rule_req_ids = list(dict.fromkeys(i["requirement_id"] for i in rule_pick))
    for row in q(
        con,
        f"SELECT target_id, quote FROM evidence WHERE target_type='requirement' AND target_id IN ({','.join('?' * len(rule_req_ids))})",
        rule_req_ids,
    ):
        req_evidence[row["target_id"]].append(row["quote"])

    def rule_evidence_payload(rule) -> tuple[str, str]:
        if rule_evidence.get(rule["id"]):
            return " | ".join(rule_evidence[rule["id"]][:2])[:200], "规则级"
        if req_evidence.get(rule["requirement_id"]):
            return " | ".join(req_evidence[rule["requirement_id"]][:2])[:200], "需求级回退"
        return "", "无（待人工补）"

    doc_names = {row["id"]: row["name"] for row in q(con, "SELECT id, name FROM document")}
    rule_req_ids = list(dict.fromkeys(i["requirement_id"] for i in rule_pick))
    req_titles = {row["id"]: row["title"] for row in q(
        con,
        f"SELECT id, title FROM requirement WHERE id IN ({','.join('?' * len(rule_req_ids))})",
        rule_req_ids,
    )}

    wb = Workbook()
    readme = wb.active
    readme.title = "标注说明"
    readme.append(["金标人工标注精简包（100 条 · 上限 1 人日）"])
    readme.append(["流程", "AI 预标注（本表已填列）→ 业务负责人确认（关键项/真伪/正确性）→ 测试人员复核测试口径（应有场景/可判定）→ 争议项第二人仲裁"])
    readme.append(["类别与数量", "①关键冲突/歧义确认 40 条（2min/条 = 80min）｜②信息不足需求 30 条（3min/条 = 90min）｜③关键规则+应有测试场景 30 条（5min/条 = 150min）"])
    readme.append(["证据说明", "旧资产规则级证据为空（生产库当前 0 行），③ 的「证据引文」已回退为所属需求的需求级引文（列「证据级」标注规则级/需求级回退/待人工补）；规则级证据需重新分析补齐，按用户要求不批量重分析历史资产。"])
    readme.append(["预计耗时", "合计 320 分钟（约 5.3 小时）+ 争议仲裁/收尾缓冲约 2.5 小时 ≈ 7.8 小时 ≤ 8 小时上限"])
    readme.append(["口径", "golden-prestudy.xlsx 仅作候选池，本表为最终标注范围；未人工确认的预标注不计入金标；争议项由第二人仲裁后定稿；超过 8h 先收缩到「①冲突/歧义 + ②信息不足」共 70 条"])
    readme.append(["需求召回金标来源", "②信息不足 sheet 的 30 条需求 + ③规则 sheet 的 30 条所属需求（规则行已带需求标题）"])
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

    s1 = wb.create_sheet("1-关键冲突与歧义")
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

    s3 = wb.create_sheet("3-关键规则与测试场景")
    fill(s3,
         ["规则ID", "需求ID", "需求标题", "规则名", "规则描述(AI预标注)", "证据引文(AI预标注)", "证据级", "人工:是否关键规则(是/否/争议)", "人工:规则是否正确(是/否/需改)", "人工:应有测试场景(正/反/边界/状态/权限/幂等)", "人工:备注", "仲裁:备注"],
         [[i["id"], i["requirement_id"], req_titles.get(i["requirement_id"], "")[:40], i["name"] or "",
           (i["description"] or "")[:200], rule_evidence_payload(i)[0], rule_evidence_payload(i)[1], "", "", "", "", ""] for i in rule_pick],
         widths=[8, 8, 30, 24, 40, 40, 12, 16, 16, 30, 22, 22])

    wb.save(OUT)
    con.close()
    print(f"精简包已生成：{OUT}")
    print(f"冲突/歧义 {len(conflict_pick)} ｜ 信息不足 {len(unknown_pick)} ｜ 关键规则 {len(rule_pick)}")
    print(f"合计 {len(conflict_pick) + len(unknown_pick) + len(rule_pick)} 条；预计 320min（5.3h）+ 仲裁缓冲 ≈ 7.8h ≤ 8h")


if __name__ == "__main__":
    main()
