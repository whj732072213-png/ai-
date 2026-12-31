"""金标始终跟随原用例编号。列表预检、发起对照和回归检查使用同一口径。"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from sqlalchemy.orm import Session, load_only

from app.models import EvaluationDataset, EvaluationDatasetSample, TestCase, TestPoint


@dataclass
class GoldenMatch:
    samples: list[EvaluationDatasetSample]
    pairs: dict[int, EvaluationDatasetSample]
    unmatched: list[EvaluationDatasetSample]
    error: str = ""

    @property
    def note(self) -> str:
        if self.error:
            return self.error
        if self.unmatched:
            return f"{len(self.unmatched)} 条金标没有有效原用例，本次只对照其余 {len(self.pairs)} 条。"
        return ""

    def comparison_note(self, sample: EvaluationDatasetSample) -> str:
        """只标出当前是否参与对照，不返回任何其他项目的原件信息。"""
        if not sample.is_verified:
            return "快照未确认"
        cid = original_id(sample)
        matched = self.pairs.get(cid) if cid is not None else None
        if matched is not None and matched.id == sample.id:
            return ""
        if self.error and not self.unmatched:
            return "基准不可用"
        return "找不到唯一有效的原用例"


def original_id(sample: EvaluationDatasetSample) -> int | None:
    match = re.fullmatch(r"case:([1-9]\d{0,18})", sample.sample_key or "")
    if match:
        value = int(match[1])
        if value < 2**63:
            return value
    return None


def _identity_matches(sample, case_id, dataset, case_type) -> bool:
    snapshot = sample.reference_case_snapshot
    if not isinstance(snapshot, dict) or not snapshot:
        return False
    # 旧版本没有元数据。存在时必须与样本身份一致。
    return all(
        snapshot.get(key, expected) == expected
        for key, expected in (
            ("case_id", case_id),
            ("project_id", dataset.project_id),
            ("case_type", case_type),
        )
    )


def match_datasets(
    db: Session,
    datasets: list[EvaluationDataset],
    *,
    scoped_ids: set[int] | None = None,
) -> dict[int, GoldenMatch]:
    if not datasets:
        return {}
    by_dataset = defaultdict(list)
    samples = (
        db.query(EvaluationDatasetSample)
        .options(
            load_only(
                EvaluationDatasetSample.dataset_id,
                EvaluationDatasetSample.sample_key,
                EvaluationDatasetSample.test_point_id,
                EvaluationDatasetSample.reference_case_snapshot,
            )
        )
        .filter(
            EvaluationDatasetSample.dataset_id.in_([dataset.id for dataset in datasets]),
            EvaluationDatasetSample.is_verified.is_(True),
            EvaluationDatasetSample.deleted_at.is_(None),
        )
        .order_by(EvaluationDatasetSample.id)
        .all()
    )
    for sample in samples:
        by_dataset[sample.dataset_id].append(sample)
    ids = {cid for sample in samples if (cid := original_id(sample)) is not None}
    if scoped_ids is not None:
        ids &= scoped_ids
    live_cases = {
        case.id: (case.project_id, case.case_type)
        for case in db.query(TestCase.id, TestCase.project_id, TestCase.case_type).filter(
            TestCase.id.in_(ids),
            TestCase.deleted_at.is_(None),
            TestCase.stale.is_(False),
        )
    }
    points = dict(
        db.query(TestPoint.id, TestPoint.project_id)
        .filter(
            TestPoint.id.in_({s.test_point_id for s in samples if s.test_point_id}),
            TestPoint.deleted_at.is_(None),
            TestPoint.stale.is_(False),
        )
        .all()
    )
    results = {}
    for dataset in datasets:
        group = by_dataset[dataset.id]
        case_type = "api" if dataset.target_type == "api_testcase" else "functional"
        result = results[dataset.id] = GoldenMatch(group, {}, [])
        if dataset.status == "archived":
            result.error = "金标数据集已归档，请重新选择。"
        elif dataset.target_type not in ("functional_testcase", "api_testcase"):
            result.error = "数据集类型不支持用例对照。"
        elif not group:
            result.error = "金标数据集没有可用样本，请先选取已批准的用例创建金标。"
        elif any(s.test_point_id and points.get(s.test_point_id) != dataset.project_id for s in group):
            result.error = "数据集样本引用的测试点不属于当前项目或已删除、失效，请重新创建金标。"
        if result.error:
            continue
        counts = Counter(original_id(s) for s in group)
        for sample in group:
            cid = original_id(sample)
            if (
                cid is not None
                and counts[cid] == 1
                and live_cases.get(cid) == (dataset.project_id, case_type)
                and _identity_matches(sample, cid, dataset, case_type)
            ):
                result.pairs[cid] = sample
            else:
                result.unmatched.append(sample)
        if not result.pairs:
            result.error = "当前范围没有可对照的有效用例。请检查原用例是否已删除、失效或不在范围内，" "也可用当前已批准的用例重新创建金标。"
    return results


def frozen_reference_error(run) -> str:
    """仅核对创建时已保存的关联，不用今天的用例状态重写历史判断。"""
    if not run.dataset_id:
        return ""
    context = (run.config_snapshot or {}).get("source_context") or {}
    refs = context.get("references") or {}
    for target in run.target_snapshot or []:
        case_id = target.get("case_id")
        ref = refs.get(str(case_id))
        if not case_id or not isinstance(ref, dict) or not ref:
            return "历史记录没有完整的参考答案快照，无法验证用例身份。请按当前有效原用例重新发起对照。"
        if not ref.get("case_id"):
            return f"用例 {case_id} 的历史参考快照缺少原用例编号，无法核实对应关系。请重新发起对照。"
        if (
            ref.get("case_id") != case_id
            or ref.get("project_id", run.project_id) != run.project_id
            or ref.get("case_type", target.get("case_type")) != target.get("case_type")
        ):
            return f"用例 {case_id} 与保存的金标原用例身份不一致。请勿采用这份对照结论，请重新选择有效原用例创建基准。"
    return ""
