"""一次本地分析内复用短句。并行、异常退出、子上下文和在线建议均不携带上一份内容。"""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

import pytest

from app.requirement import analysis_reuse as reuse
from app.requirement import preparation
from app.requirement import source_scope
from app.requirement.preparation_rules import review_source


def test_named_functions_empty_values_and_unmodified_input_are_distinct():
    calls = []

    @reuse.pure_line
    def label(text):
        calls.append(("label", text))
        return text.strip()

    @reuse.pure_line
    def flag(text):
        calls.append(("flag", text))
        return False

    with reuse.analysis_pass():
        for _ in range(2):
            assert label(" ") == ""
            assert flag(" ") is False
            assert label("a") == label(" a ") == "a"
        with reuse.analysis_pass():
            assert not flag(" ")
            assert not label(" ")
        assert len(calls) == 4
    with reuse.analysis_pass():
        assert not flag(" ")
    assert len(calls) == 5
    assert label(text=" a ") == "a" and label(text=" ") == ""
    assert len(calls) == 7


def test_discard_on_exception_even_if_a_context_was_copied():
    marker = "仅在本次存在的示例原文"
    with pytest.raises(ValueError):
        with reuse.analysis_pass():
            assert source_scope.compact(marker) == marker
            child = copy_context()
            assert reuse._active.get()
            raise ValueError()
    assert reuse._active.get() is None
    assert not child.run(reuse._active.get)
    assert child.run(source_scope.compact, marker) == marker
    assert not child.run(reuse._active.get)


def test_bound_entries_and_skip_oversized_lines(monkeypatch):
    monkeypatch.setattr(reuse, "_LIMIT", 4)
    with reuse.analysis_pass():
        source_scope.compact("字" * 2048)
        assert not reuse._active.get()
        for i in range(75):
            assert source_scope.compact(f" 样 本{i}。") == "样本" + str(i)
        assert len(reuse._active.get()) == 4


def test_two_simultaneous_analyses_do_not_share_an_answer():
    from threading import Barrier, get_ident
    start = Barrier(2)

    @reuse.pure_line
    def origin(_):
        return str(get_ident())

    def work():
        with reuse.analysis_pass():
            start.wait(timeout=10)
            answer = origin("同一段")
            start.wait(timeout=10)
            assert answer == str(get_ident()) == origin("同一段")
        return answer

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(work), pool.submit(work)
        assert first.result() != second.result()


def test_no_reuse_of_corrected_or_unrelated_source_and_no_retention_by_assist(monkeypatch):
    source = "申请提交后必须锁定金额。"
    changed = "本期不做：" + source
    expected = preparation.preview_text(source, False, with_actions=True)
    assert expected["action_preview"]["planned"] == 1
    assert not preparation.preview_text(changed, False, with_actions=True)["action_preview"]["planned"]
    assert preparation.preview_text(source, False, with_actions=True) == expected
    assert not review_source(changed).eligible and review_source(source).eligible
    requests = []

    def inspect(text):
        requests.append((text, reuse._active.get() is None))
        raise ValueError("no external suggestions during test")

    monkeypatch.setattr(preparation, "_suggest", inspect)
    preparation.preview_text(source, True, with_actions=True)
    assert requests == [(source, True)]
    assert reuse._active.get() is None
