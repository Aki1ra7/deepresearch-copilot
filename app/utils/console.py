"""Windows 控制台与后台日志的 Unicode 输出配置。"""

import sys
from typing import TextIO


def configure_utf8_stream(stream: TextIO | None) -> None:
    """将可重配置文本流切换为 UTF-8，避免 emoji 导致 GBK 编码异常。"""
    if stream is None or not hasattr(stream, "reconfigure"):
        return

    try:
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    except (AttributeError, OSError, ValueError):
        # pytest 捕获流、已关闭流等对象可能不允许 reconfigure；这不应阻塞应用启动。
        return


def configure_utf8_stdio() -> None:
    """统一配置当前进程的标准输出与错误输出。"""
    configure_utf8_stream(sys.stdout)
    configure_utf8_stream(sys.stderr)
