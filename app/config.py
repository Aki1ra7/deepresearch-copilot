"""跨模块复用的环境变量配置判定工具。"""


_PLACEHOLDER_MARKERS = (
    "你的",
    "your_",
    "your-",
    "replace-me",
    "change-me",
    "<api",
)


def is_configured_value(value: str | None) -> bool:
    """判断环境变量是否为真实配置，而非空值或模板占位符。"""
    if not value or not value.strip():
        return False

    normalized = value.strip().lower()
    return not any(marker in normalized for marker in _PLACEHOLDER_MARKERS)
