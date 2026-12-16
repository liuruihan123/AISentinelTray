"""AISentinel — 给 AI 桌面代理装一个"急停按钮"。

对 AI 代理暴露的稳定 SDK 是 ``check`` / ``guard`` / ``guarded`` 与异常类；
其它模块（controller / cli / rules / activity / diagnostics / backends）
属于工具自身实现。
"""

__version__ = "0.7.3"

from .guard import (
    LockedError,
    PausedError,
    PolicyBlocked,
    SentinelBlocked,
    check,
    guard,
    guarded,
)

__all__ = [
    "__version__",
    "check",
    "guard",
    "guarded",
    "SentinelBlocked",
    "PausedError",
    "LockedError",
    "PolicyBlocked",
]
