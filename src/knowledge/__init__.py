"""本地结构化知识库的公共接口。"""

from .loader import KnowledgeError, load_knowledge
from .query import KnowledgeBase, Match

__all__ = ["KnowledgeBase", "KnowledgeError", "Match", "load_knowledge"]
