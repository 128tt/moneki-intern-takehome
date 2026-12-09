"""回归测试：每一条都对应 DEBUG_LOG.md 里的一个问题。

这些测试不走 `tests/conftest.py` 里的 `client` 夹具——那个夹具把 `Retriever.search`
整个换成了固定返回，检索类的问题在它下面永远是绿的。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from kbqa.cleaning import build_clean_db
from kbqa.index import content_key, load_index
from kbqa.loader import load_knowledge_base
from kbqa.tokenizer import tokenize
from kbqa.tools import DataTools


# -- 1. 中文分词 ---------------------------------------------------------------


def test_chinese_tokenizer_splits_into_bigrams():
    """整句不能被当成一个 token，否则 BM25 一个词都匹配不上。"""
    tokens = tokenize("外卖订单多久内可以申请退款")
    assert len(tokens) > 5, tokens
    assert "订单" in tokens
    assert "退款" in tokens


def test_english_tokenizer_keeps_words():
    tokens = tokenize("Supplier Salmon Incident 2026")
    assert "supplier" in tokens
    assert "salmon" in tokens


# -- 2. 知识库加载：格式与分块 --------------------------------------------------


@pytest.fixture()
def kb_dir(tmp_path: Path) -> Path:
    long_body = "\n\n".join(
        "第%d段：退款时限、营业时间、发票开具与会员储值都属于门店日常口径，需要按手册执行。" % i
        for i in range(1, 13)
    )
    (tmp_path / "KB-001_手册.md").write_text("# 手册\n\n" + long_body + "\n", encoding="utf-8")
    (tmp_path / "KB-002_通知.txt").write_text("营业时间调整通知\n\n周五提前闭店。\n", encoding="utf-8")
    (tmp_path / "KB-003_FAQ.html").write_text(
        "<html><head><title>FAQ</title></head><body><p>发票在收银台开具。</p></body></html>",
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text("这不是文档。\n", encoding="utf-8")
    return tmp_path


def test_txt_and_html_documents_are_indexed(kb_dir: Path):
    documents, _ = load_knowledge_base(kb_dir)
    assert {doc.doc_id for doc in documents} == {"KB-001", "KB-002", "KB-003"}


def test_index_keeps_more_than_one_chunk_per_doc(kb_dir: Path):
    """按 doc_id 去重会让每篇文档只剩最后一个片段。"""
    index = load_index(kb_dir, kb_dir / "index.json", rebuild=True)
    assert len(index.chunks) > len(index.docs_meta)
    assert {chunk.doc_id for chunk in index.chunks} == {"KB-001", "KB-002", "KB-003"}


# -- 3. 索引缓存 ---------------------------------------------------------------


def test_content_key_changes_when_kb_content_changes(kb_dir: Path):
    before = content_key(kb_dir)
    target = kb_dir / "KB-002_通知.txt"
    target.write_text(target.read_text(encoding="utf-8") + "\n新增一段。\n", encoding="utf-8")
    assert content_key(kb_dir) != before


# -- 4. 清洗：重复行与多行订单 --------------------------------------------------


@pytest.fixture()
def source_db(tmp_path: Path) -> Path:
    path = tmp_path / "pos.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE stores (store_id TEXT, store_name TEXT, category TEXT, district TEXT);
        CREATE TABLE products (product_id TEXT, product_name TEXT,
                               product_category TEXT, unit_price REAL);
        CREATE TABLE sales (order_id TEXT, date TEXT, store_id TEXT,
                            product_id TEXT, qty TEXT, amount TEXT, payment TEXT);
        INSERT INTO stores VALUES ('S01', '一号店', 'poke', 'A'), ('S02', '二号店', 'sushi', 'B');
        INSERT INTO products VALUES ('P01', '三文鱼', 'poke', 20), ('P02', '牛肉', 'poke', 25);
        INSERT INTO sales VALUES
          ('ORD1', '2026-06-01', 'S01', 'P01', '1', '20.00', '现金'),
          ('ORD1', '2026-06-01', 'S01', 'P02', '1', '25.00', '现金'),
          ('ORD1', '2026-06-01', 's01 ', 'P01', '1', '20.00', '现金'),
          ('ORD2', '2026-06-02', 'S02', 'P01', '2', '-40.00', '微信'),
          ('ORD3', '2026-13-01', 'S01', 'P01', '1', '20.00', '现金');
        """
    )
    conn.commit()
    conn.close()
    return path


def test_cleaning_keeps_multiline_orders_and_refunds(source_db: Path, tmp_path: Path):
    report = build_clean_db(source_db, tmp_path / "clean.db")
    # 5 行：日期非法 1 行剔除；ORD1 前两行是同一订单的两个商品，必须保留；
    # 第三行是大小写不同的完全重复行，去掉；退款行保留。
    assert report.removed["1_unparseable_date"] == 1
    assert report.removed["6_duplicate_row"] == 1
    assert report.kept_rows == 3
    assert report.kept_refund_rows == 1


# -- 5. 指标口径 ---------------------------------------------------------------


def test_metrics_follow_kb001(source_db: Path, tmp_path: Path):
    clean = tmp_path / "clean.db"
    build_clean_db(source_db, clean)
    tools = DataTools(clean)
    result = tools.query_metrics("2026-06-01", "2026-06-02")

    # 销售 20 + 25 = 45，退款 -40，净营业额 5.00
    assert result["net_revenue"] == 5.0
    # 退款金额取绝对值
    assert result["refund_amount"] == 40.0
    # 有效订单数只数销售行的不同 order_id：ORD1 一张单
    assert result["orders"] == 1
    # 销量 = 销售 2 - 退款 2 = 0
    assert result["qty"] == 0
    # 客单价 = 净营业额 / 有效订单数
    assert result["aov"] == 5.0


def test_metrics_empty_range_returns_null_aov(source_db: Path, tmp_path: Path):
    clean = tmp_path / "clean.db"
    build_clean_db(source_db, clean)
    tools = DataTools(clean)
    result = tools.query_metrics("2026-09-01", "2026-09-02")
    assert result["net_revenue"] == 0
    assert result["orders"] == 0
    assert result["aov"] is None
