"""DeepSearch Agents 应用包初始化。"""

from app.utils.console import configure_utf8_stdio


# 在业务模块导入前配置日志编码，避免 Windows GBK 无法输出模型生成的 emoji。
configure_utf8_stdio()
