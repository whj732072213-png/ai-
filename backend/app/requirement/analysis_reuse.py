"""一次同步本地分析内，复用纯函数对原句的处理。结束、失败后都不保留原文。"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import TypeVar


_T = TypeVar("_T")
_LIMIT = 1024


class _Results(dict):
    closed = False


_active: ContextVar[_Results | None] = ContextVar("analysis_lines", default=None)


@contextmanager
def analysis_pass() -> Iterator[None]:
    current = _active.get()
    if current is not None and not current.closed:
        yield
        return
    results = _Results()
    token = _active.set(results)
    try:
        yield
    finally:
        # 即使调用方复制过上下文，结束后也不能再从中读写原句。
        results.closed = True
        results.clear()
        _active.reset(token)


def pure_line(function: Callable[[str], _T]) -> Callable[[str], _T]:
    """仅修饰单字符串输入、不可变返回值的纯函数。不要复用引用位置、数据库或外部状态。"""
    @wraps(function)
    def read(*args, **kwargs):
        cache = _active.get()
        if (cache is None or cache.closed or kwargs or len(args) != 1
                or type(args[0]) is not str or len(args[0]) > 1000):
            return function(*args, **kwargs)
        key = (function, args[0])
        if key in cache:
            return cache[key]
        value = function(args[0])
        if len(cache) < _LIMIT and not cache.closed:
            cache[key] = value
        return value

    return read
