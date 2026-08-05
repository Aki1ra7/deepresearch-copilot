"""Windows GBK 日志流的 Unicode 回归测试。"""

import io

from app.utils.console import configure_utf8_stream


def test_utf8_stream_accepts_emoji_after_reconfigure() -> None:
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="gbk", errors="strict")

    configure_utf8_stream(stream)
    stream.write("检索 🔍")
    stream.flush()

    assert raw.getvalue().decode("utf-8") == "检索 🔍"
