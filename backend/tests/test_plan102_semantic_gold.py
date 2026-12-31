"""Frozen synthetic gold cases: calibration set and separate final challenge set."""
import pytest
from app.requirement.semantic_review import assess_expectation

CASES = [
    # holdout_calibration.py
    ('P01', 'permission', '供应商不得下载报价', '供应商禁止下载报价', 'consistent'),
    ('P02', 'permission', '管理员可以结束会话', '管理员有权结束会话', 'consistent'),
    ('P03', 'permission', '运营人员禁止查看财务报表', '运营人员允许查看财务报表', 'conflict'),
    ('P04', 'permission', '用户不允许提交退款', '商家允许提交退款', 'uncertain'),
    ('P05', 'permission', '管理员可审核申请', '管理员允许审核申请', 'consistent'),
    ('P06', 'permission', '用户必须审批后才允许提现', '用户允许提现', 'uncertain'),
    ('M01', 'amount', '退款金额不得超过0.50元', '退款金额不超过50分', 'consistent'),
    ('M02', 'amount', '金额大于等于100元', '金额大于100元', 'conflict'),
    ('M03', 'amount', '费用不得超过15元', '费用不得超过15元；允许另行扣款', 'uncertain'),
    ('M04', 'amount', '余额不得低于100分', '余额不得低于1元', 'consistent'),
    ('M05', 'amount', '退款金额必须大于100元', '退款金额大于100元', 'consistent'),
    ('M06', 'amount', '收费金额最多2元', '退款金额最多2元', 'uncertain'),
    ('F01', 'frequency', '每2小时自动备份一次', '每120分钟自动备份一次', 'consistent'),
    ('F02', 'frequency', '每分钟轮询3次', '每60秒轮询3次', 'consistent'),
    ('F03', 'frequency', '每3分钟刷新一次', '每4分钟刷新一次', 'conflict'),
    ('F04', 'frequency', '每月自动更新一次', '每30天自动更新一次', 'uncertain'),
    ('F05', 'frequency', '每小时清理一次', '每小时清理1次', 'consistent'),
    ('F06', 'frequency', '每小时自动发送报告', '一小时内自动发送报告', 'uncertain'),
    ('S01', 'state', '订单支付成功后自动开票', '订单支付成功后仅人工开票', 'conflict'),
    ('S02', 'state', '提交成功后状态为已提交', '提交成功后状态为草稿', 'conflict'),
    ('S03', 'state', '审批通过后才能创建员工账号', '审批通过后才能创建员工账号', 'consistent'),
    ('S04', 'state', '审批通过后才能创建员工账号', '审批驳回后创建员工账号', 'conflict'),
    ('S05', 'state', '订单支付成功后自动开票', '订单支付成功后自动开票', 'consistent'),
    ('S06', 'state', '应保持未核销状态', '已核销成功', 'conflict'),
    ('C01', 'context', '现状：系统未核销仍允许退款', '现状：系统未核销仍允许退款', 'uncertain'),
    ('C02', 'context', '改造后拒绝未核销退款申请', '改造后拒绝未核销退款申请', 'consistent'),
    ('C03', 'context', '当前应当禁止用户修改编码', '当前应当禁止用户修改编码', 'consistent'),
    ('C04', 'context', '建议失败自动补偿', '建议失败自动补偿', 'uncertain'),
    ('C05', 'context', '退款规则待确认', '退款规则待确认', 'uncertain'),
    ('C06', 'context', '经销商不可主动退款，运营人员审批后可以退款', '运营人员可以退款', 'uncertain'),
    # final_holdout.py
    ('H01', 'permission', '客服不得下载完整报表', '客服不允许下载完整报表', 'consistent'),
    ('H02', 'permission', '访客可以查看公告', '访客不得查看公告', 'conflict'),
    ('H03', 'permission', '财务人员允许导出账单', '员工允许导出账单', 'uncertain'),
    ('H04', 'permission', '管理员只能在审核通过后发布公告', '管理员可以发布公告', 'uncertain'),
    ('H05', 'permission', '员工可查看资料', '员工有权查看资料', 'consistent'),
    ('H06', 'amount', '费用不得高于35分', '费用不超过0.35元', 'consistent'),
    ('H07', 'amount', '退款金额最多100分', '退款金额不超过1元', 'consistent'),
    ('H08', 'amount', '余额必须大于10元', '余额至少10元', 'conflict'),
    ('H09', 'amount', '倍率不超过2%', '倍率不超过3%', 'conflict'),
    ('H10', 'amount', '申请金额不超过100元', '申请金额不超过100元；审核可跳过', 'uncertain'),
    ('H11', 'frequency', '每5分钟同步2次', '每300秒同步2次', 'consistent'),
    ('H12', 'frequency', '每3小时自动刷新一次', '每180分钟自动刷新两次', 'conflict'),
    ('H13', 'frequency', '每天自动清理1次', '每24小时自动清理1次', 'uncertain'),
    ('H14', 'frequency', '每小时刷新一次', '每小时刷新一次，但仅工作日', 'uncertain'),
    ('H15', 'state', '预订完成后自动发送通知', '预订完成后不自动发送通知', 'conflict'),
    ('H16', 'state', '申请完成后状态为已完成', '申请完成后状态为已取消', 'conflict'),
    ('H17', 'state', '核验成功后才能解锁账户', '核验失败后解锁账户', 'conflict'),
    ('H18', 'state', '订单支付成功后自动生成回执', '订单支付成功后自动生成回执', 'consistent'),
    ('H19', 'context', '目前状态为草稿，改造后状态为已提交', '目前状态为草稿', 'uncertain'),
    ('H20', 'context', '建议每两小时同步', '建议每两小时同步', 'uncertain'),
    ('H21', 'permission', '外部访客允许下载公开资料', '外部访客允许下载公开资料', 'consistent'),
    ('H22', 'permission', '用户不允许下载个人资料', '用户允许下载公开资料', 'uncertain'),
]

@pytest.mark.parametrize("ident,kind,source,candidate,truth", CASES, ids=[row[0] for row in CASES])
def test_semantic_gold(ident, kind, source, candidate, truth):
    result = assess_expectation(source, source, candidate)
    assert result["verdict"] == truth
    assert result["eligible"] == (truth == "consistent")
