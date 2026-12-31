"""权限表的单元格需要可观察的读写结果，入口是否可见不能代表授权。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.permission_tables import Cell, active_accidents, matrix


def _activity(operation):
    if operation.startswith(("读取", "查看", "查询")):
        state = operation[2:]
        return (f"准备{state}样本甲和内容不同的乙，记下甲的唯一标记。",
                "用当前身份从列表和已知详情地址分别读取甲，检查返回内容和摘要。",
                "能读到甲的唯一标记，返回对象与甲一致。",
                "不得从列表、摘要、详情返回中读到甲的内容。")
    if operation.startswith("导出"):
        return ("准备同一清单内有不同标记的甲和乙。记录甲的标识和当前任务列表，限定导出范围为甲。",
                "用当前身份发起导出。核对直接返回的文件或本次任务的最终结果，按原标识回查甲及范围外的乙。",
                "本次导出可生成文件，内容包含甲的标记且不混入范围外的乙。",
                "不得通过本次导出取得甲的数据，不能产生可用的导出文件。失败记录不算成功。")
    if operation.startswith("下载"):
        return ("准备本次操作所指的已存在文件甲、乙，内容和标识各不相同。用获授权的对照身份确认甲可正常取得。",
                "用当前身份从文件页和切换身份前保留的入口尝试下载甲，核对返回内容、文件标识和实际可读内容。",
                "可以下载甲，实际文件内容与甲的标记一致，没有误取乙。",
                "不得下载甲的实际内容。两个入口的实际返回均不得包含甲的文件内容，入口隐藏本身不能证明已拦截。")
    if operation.startswith("审批"):
        return ("准备同一环节两份待审批申请甲、乙。只操作甲，记录申请编号、当前节点和既有审批记录。",
                "用当前身份对甲提交一次明确的审批意见，再用有权查看的身份重开甲、乙。比对审批人、意见、节点和处理时间。",
                "可以对甲作出审批决定。甲留下与本次人员和意见相符的有效审批记录，乙不变。后续环节另行核对。",
                "不得对甲作出有效审批决定。甲的节点不前进，没有新增的有效审批记录，乙不变。拒绝日志不算审批。")
    if operation.startswith("撤销"):
        return ("准备两笔满足撤销条件、编号不同且状态相同的记录甲和乙，记下提交状态和既有处理记录。",
                "只对甲发起撤销，按甲、乙的原编号分别重开，核对状态、有效撤销记录和原申请的后续流转。",
                "可撤销甲，甲的撤销记录生效，原申请不再按撤销前状态继续流转，乙未被撤销。",
                "不得撤销甲，原申请状态不变，没有生效的撤销记录，乙不变。")
    if operation.startswith("上传"):
        return ("在甲和乙各准备一个附件位置，记录原清单。新文件格式、大小合规，内容含唯一标记。",
                "只在甲上传新文件，核对提交结果。分别重开甲和乙，检查文件标识、内容和绑定对象。",
                "可上传文件，甲的清单可以回查到本次标记，乙未新增该文件。",
                "不得上传文件，甲和乙均未新增此附件，先前的附件不受影响。")
    if operation.startswith(("创建", "新建")):
        return ("准备未使用的标记甲，记录同名对象原始数量。",
                f"填写合法的必填项并执行{operation}，按标记甲从管理端重新查询。",
                "能新建带标记甲的记录，重开后字段与提交值一致。",
                "不得创建记录，按甲的标记查无新增项。")
    if operation.startswith(("修改", "编辑")):
        return ("准备可编辑的目标甲，记录字段原值并保留旧编辑页。",
                "将同一字段从甲改为乙并提交，重开目标，按唯一标识检查持久值。",
                "可保存修改，重开后字段显示乙。",
                "不得写入乙，刷新并重查仍为甲。")
    transitions = {
        "发布": ("草稿", "已发布"), "归档": ("已发布", "已归档"), "重新发布": ("已归档", "已发布"),
        "删除": ("未删除", "已删除"), "恢复": ("已删除且可恢复", "未删除"),
    }
    if operation in transitions:
        old, new = transitions[operation]
        return (f"准备处于「{old}」的独立对象甲，记录其标识、原文和状态。",
                f"执行一次{operation}，在另一会话按原标识查状态、正文及{operation}记录。",
                f"可执行{operation}，甲由「{old}」变为「{new}」，回查为同一对象。",
                f"不得{operation}，甲保持「{old}」，没有生效的{operation}记录。")
    return ("准备满足操作前件的对象甲和同状态的对照对象乙，保存操作前的明细。",
            f"尝试{operation}甲，再由有权身份重开甲、乙，按唯一标记查处理记录和实际结果。",
            f"允许{operation}，甲产生对应的处理结果，乙无变更。",
            f"不得{operation}，甲与乙均保持原状，没有生效的处理记录。")


def _question(cell: Cell, accidents, grants):
    if cell.allow:
        return ""
    role, op = cell.role, cell.operation
    if op == "删除":
        for actor, line in accidents:
            if role.endswith(actor):
                return (f"文中写「{line.rstrip('：:')}」，权限表却禁止{role}删除。误删者的实际身份、可删除的范围"
                        "和恢复权限分别是什么？")
    if op == "读取草稿" and (role, "修改草稿") in grants:
        return f"权限表允许{role}修改草稿，却禁止读取草稿。本人草稿、他人草稿和编辑入口分别能读取哪些内容？"
    return ""


def permission_examples(quote: str, source: str) -> Iterator[Example]:
    cells = matrix(quote)
    if not cells:
        return
    accidents = list(active_accidents(source))
    grants = {(c.role, c.operation) for c in cells if c.allow}
    for cell in cells:
        role, op, allow, row, column = cell
        fixture, action, positive, negative = _activity(op)
        question = _question(cell, accidents, grants)
        login = "使用未登录的新窗口" if role.startswith("匿名") else f"只授予「{role}」身份，重新打开独立会话"
        setup = "在隔离环境中，" + login + "，排除其他角色授权。" + fixture
        method = f"对照「{op}」所在的第 {row-2} 条数据（不含表头）和第 {column} 列，确认当前身份为{role}，操作对象和状态满足前件。"
        if not allow:
            method += "使用已有的合法入口和切换身份前打开的页面分别核对，不能仅看按钮。"
        data = {"角色": role, "操作": op, "数据行": row-2, "表内列": column, "原单元格": "允许" if allow else "禁止"}
        outcome = "" if question else f"{role}执行「{op}」时，" + (positive if allow else negative)
        yield Example(f"{role} · {op} · {'核实范围' if question else data['原单元格']}", "permission", setup,
                      data, [method, action], basis=quote, outcome=outcome, question=question)
