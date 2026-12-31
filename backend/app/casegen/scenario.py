"""从明确原文推导的演练。输入值仅供隔离演练，判断和开放问题分开呈现。"""
from typing import NamedTuple


JUDGEMENT = "本项判定　"
QUESTION = "待确认　"


def local_outcome(steps: list[str]) -> str:
    """只供已核对原文的本地设计调用，不从外部模型或任意编辑中提取结论。"""
    matches = [step.removeprefix(JUDGEMENT) for step in steps if step.startswith(JUDGEMENT)]
    return matches[0] if len(matches) == 1 else ""


class Example(NamedTuple):
    title: str
    kind: str
    setup: str
    data: dict
    steps: list[str]
    basis: str = ""
    outcome: str = ""
    question: str = ""

    @property
    def exploratory(self) -> bool:
        return bool(self.question and not self.outcome)

    def instructions(self) -> list[str]:
        steps = list(self.steps)
        if self.outcome:
            steps.append(JUDGEMENT + self.outcome)
        if self.question:
            steps.append(QUESTION + self.question)
        return steps

    def case(self, quote: str, name: str) -> dict:
        # 仍用整句走证据与语义复核。局部检查不得替换原文，也不改变人工决策。
        return dict(title=self.title, scenario_type=self.kind, preconditions=[self.setup],
                    steps=self.instructions(), test_data=self.data, expected_result=quote, covered_rules=[name],
                    needs_confirmation=self.exploratory,
                    confirmation_notes=[self.question] if self.exploratory else [])


class ScenarioPlan(NamedTuple):
    items: list[Example]
    unmapped: list[str]
