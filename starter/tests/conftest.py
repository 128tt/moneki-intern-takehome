"""测试夹具。

检索这块在测试里整个换成固定返回，这样接口冒烟测试就不用跟着知识库一起改，
跑起来也快。要看真实检索效果直接起服务问两句就行。

注意：这里替换的是**服务实例上的 retriever.search**，不是 `Retriever` 类方法。
第一轮原来直接改类方法，会把这个进程里所有新建的 Retriever 一起改掉，
检索相关的回归测试（tests/test_round2.py）就全被它带偏了。
"""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAKE_TEXT = "退款政策 v2 > 三、时限：外卖订单在订单送达后 24 小时内可以申请退款。"


@pytest.fixture(scope="session")
def client(tmp_path_factory):
    os.environ["VAR_DIR"] = str(tmp_path_factory.mktemp("var"))
    for key in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        os.environ.pop(key, None)

    from fastapi.testclient import TestClient

    from kbqa import retriever as retriever_module
    from kbqa import server

    def fake_search(self, query, top_k=5, **kwargs):
        hit = retriever_module.Hit(
            doc_id="KB-013",
            chunk_id="KB-013#1",
            score=42.0,
            text=FAKE_TEXT,
            source_text=FAKE_TEXT,
            meta={"title": "退款政策 v2", "status": "现行"},
        )
        return retriever_module.SearchResult(
            hits=[hit][:top_k],
            query=query,
            terms=[],
            expansions=[],
            filtered=[],
            coverage=1.0,
        )

    service = server.service()
    service.retriever.search = types.MethodType(fake_search, service.retriever)
    return TestClient(server.app)
