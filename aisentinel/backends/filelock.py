"""跨平台独占文件锁。

POSIX 用 ``fcntl.flock``；Windows 用 ``msvcrt.locking`` 锁住文件首字节。
抽这一层的原因是：原方案直接 ``import fcntl`` 在非 POSIX 平台会在导入期
崩溃，导致 guard / CLI 这类"只需要读写状态文件"的路径也无法使用。

提供两个能力：
* ``exclusive_lock(path)`` — 阻塞式互斥，用于状态写操作串行化；
* ``InstanceLock(path)`` — 非阻塞单实例锁，用于保证只有一个监听进程。

注意：这是**建议锁**（advisory lock），只对同样遵守该锁的写入者有效；
本项目的所有写路径都走这里，因此足够。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

try:
    import fcntl  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]


@contextmanager
def exclusive_lock(path: Path) -> Iterator[None]:
    """对 path 加独占锁，退出上下文时自动释放。

    Args:
        path: 锁文件路径，父目录不存在时自动创建。

    Yields:
        None。

    Raises:
        OSError: 锁文件无法打开或加锁失败。
    """
    path.parent.mkdir(parents=True, exist_ok=True)

    if fcntl is not None:
        with open(path, "w") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return

    # ---- Windows -----------------------------------------------------
    import msvcrt

    mode = "r+b" if path.exists() else "w+b"
    with open(path, mode) as fh:
        # msvcrt.locking 需要至少 1 字节可锁区域；空文件先补一个占位字节。
        if fh.seek(0, os.SEEK_END) == 0:
            fh.write(b"\0")
            fh.flush()
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


class InstanceLock:
    """进程级单实例锁：非阻塞获取，持有到 ``release()`` 或进程退出。

    Usage:
        lock = InstanceLock(path)
        if not lock.acquire():
            ...  # 已有实例在运行
        try:
            ...
        finally:
            lock.release()
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._fh: IO[bytes] | None = None

    @property
    def held(self) -> bool:
        """当前对象是否持有锁。"""
        return self._fh is not None

    def acquire(self) -> bool:
        """尝试非阻塞获取锁。

        Returns:
            True 表示获取成功；False 表示已被其他进程持有。
        """
        if self._fh is not None:
            return True
        self._path.parent.mkdir(parents=True, exist_ok=True)

        if fcntl is not None:
            fh = open(self._path, "a+b")  # noqa: SIM115 - 句柄需跨 acquire/release 持有
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fh.close()
                return False
            self._fh = fh
            return True

        # ---- Windows -------------------------------------------------
        import msvcrt

        mode = "r+b" if self._path.exists() else "w+b"
        fh = open(self._path, mode)  # noqa: SIM115 - 句柄需跨 acquire/release 持有
        if fh.seek(0, os.SEEK_END) == 0:
            fh.write(b"\0")
            fh.flush()
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        """释放锁；未持有时无操作。"""
        fh = self._fh
        self._fh = None
        if fh is None:
            return
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            else:
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            fh.close()

    def __enter__(self) -> bool:
        """支持 ``with`` 用法：返回是否获取成功。"""
        return self.acquire()

    def __exit__(self, *_exc: object) -> None:
        """退出上下文时释放锁。"""
        self.release()
