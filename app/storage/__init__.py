"""应用持久化基础设施。"""

from app.storage.mysql import get_db_config

__all__ = ["get_db_config"]

