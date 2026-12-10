"""第二轮的四个问题：先构造用例复现，再修。

这组用例全部用临时目录自造数据，不依赖 data/ 与 knowledge_base/，
换材料之后照样能跑。
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from kbqa.cleaning import build_clean_db
from kbqa.index import load_index
from kbqa.loader import load_knowledge_base
from kbqa.retriever import Retriever
from kbqa.tools import DataTools

TODAY = date(2026, 9, 1)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# -- 1. 门店别名 + 只声明适用门店的通知 ---------------------------------------

ALIAS_DOC = """---
doc_id: KB-003
title: 商品与门店别名词典
type: 参考资料
status: 现行
effective_from: 2026-03-01
---

# 商品与门店别名词典

## 二、门店

| 数据库写法 | 门店编号 | 常见别名 |
|---|---|---|
| Super Souper | S01 | SS、汤面店 |
| Arigato Sando | S04 | 阿里嘎多、AS、三明治店 |
"""

S04_NOTICE = """---
doc_id: KB-090
title: S04 营业时间调整通知
type: 通知
status: 现行
effective_from: 2026-08-22
stores: [S04]
---

# S04 营业时间调整通知

发布部门：总部运营部

自 2026-08-22 起，周五、周六营业至 22:00，其余日期不变。
"""


@pytest.fixture()
def kb_store_alias(tmp_path: Path) -> Path:
    kb = tmp_path / "kb"
    _write(kb / "handbook/KB-003_别名词典.md", ALIAS_DOC)
    _write(kb / "notices/KB-090_S04_营业时间调整通知.md", S04_NOTICE)
    return kb


def test_store_alias_expands_to_store_code(kb_store_alias: Path):
    """问的是“三明治店”，别名表里它对应的门店编号是 S04。"""
    index = load_index(kb_store_alias, kb_store_alias / "index.json", rebuild=True)
    variants = index.aliases.variants("Arigato Sando")
    assert "S04" in variants, variants


def test_notice_that_only_declares_stores_is_retrievable(kb_store_alias: Path):
    """通知正文没写 S04，只在 YAML 头里声明适用门店，也要能被 S04 的问题搜到。"""
    index = load_index(kb_store_alias, kb_store_alias / "index.json", rebuild=True)
    retriever = Retriever(index, TODAY)
    result = retriever.search("三明治店周五开到几点", top_k=5)
    doc_ids = [hit.doc_id for hit in result.ranked]
    assert "KB-090" in doc_ids, doc_ids


# -- 2. 金额为 0 的明细 --------------------------------------------------------


@pytest.fixture()
def zero_amount_db(tmp_path: Path) -> Path:
    path = tmp_path / "pos.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE stores (store_id TEXT, store_name TEXT, category TEXT, district TEXT);
        CREATE TABLE products (product_id TEXT, product_name TEXT,
                               product_category TEXT, unit_price REAL);
        CREATE TABLE sales (order_id TEXT, date TEXT, store_id TEXT,
                            product_id TEXT, qty TEXT, amount TEXT, payment TEXT);
        INSERT INTO stores VALUES ('S01','一号店','poke','A');
        INSERT INTO products VALUES ('P01','三文鱼','poke',20);
        INSERT INTO sales VALUES
          ('A1','2026-06-01','S01','P01','1','20.00','现金'),
          ('A2','2026-06-01','S01','P01','1','0.00','现金'),
          ('A3','2026-06-01','S01','P01','1','¥0.00','现金'),
          ('A4','2026-06-02','S01','P01','2','0','现金'),
          ('A5','2026-06-02','S01','P01','1','-5.00','现金');
        """
    )
    conn.commit()
    conn.close()
    return path


def test_zero_amount_rows_are_not_valid_sales(zero_amount_db: Path, tmp_path: Path):
    clean = tmp_path / "clean.db"
    build_clean_db(zero_amount_db, clean)
    tools = DataTools(clean)
    # 只有 20.00 的销售行和 -5.00 的退款行算数
    assert tools.valid_sales_rows() == 2


def test_zero_amount_rows_do_not_create_orders(zero_amount_db: Path, tmp_path: Path):
    clean = tmp_path / "clean.db"
    build_clean_db(zero_amount_db, clean)
    tools = DataTools(clean)
    summary = tools.query_metrics("2026-06-01", "2026-06-02")
    assert summary["orders"] == 1
    # 销量 = 销售 qty 1 - 退款 qty 1 = 0
    assert summary["qty"] == 0
    # 6-02 只有 0 元行和一笔退款：不应算成有订单
    daily = tools.daily_metrics("2026-06-02", "2026-06-02")["days"][0]
    assert daily["orders"] == 0
    assert daily["aov"] is None


# -- 3. doc_id 以文件名为准 ----------------------------------------------------


def test_doc_id_comes_from_filename(tmp_path: Path):
    kb = tmp_path / "kb"
    _write(
        kb / "notices/KB-074_新版通知.md",
        "---\ndoc_id: KB-047\ntitle: 被写错编号的通知\ntype: 通知\n---\n\n正文。\n",
    )
    documents, _ = load_knowledge_base(kb)
    assert [doc.doc_id for doc in documents] == ["KB-074"]


# -- 4. 问“当时有效”的规定 ------------------------------------------------------


def _policy(doc_id: str, title: str, effective: str, body: str, superseded: str = "") -> str:
    head = "---\ndoc_id: %s\ntitle: %s\ntype: 政策\nstatus: %s\neffective_from: %s\n" % (
        doc_id,
        title,
        "已废止" if superseded else "现行",
        effective,
    )
    if superseded:
        head += "superseded_by: %s\n" % superseded
    head += "---\n\n# %s\n\n%s\n" % (title, body)
    return head


@pytest.fixture()
def kb_versions(tmp_path: Path) -> Path:
    kb = tmp_path / "kb"
    _write(
        kb / "policies/KB-012_退款政策_v1.md",
        _policy("KB-012", "退款政策 v1", "2025-10-01", "外卖订单在订单送达后 48 小时内可以申请退款。", "KB-013"),
    )
    _write(
        kb / "policies/KB-013_退款政策_v2.md",
        _policy("KB-013", "退款政策 v2", "2026-06-15", "外卖订单在订单送达后 24 小时内可以申请退款。"),
    )
    return kb


def test_query_about_may_returns_v1(kb_versions: Path):
    index = load_index(kb_versions, kb_versions / "index.json", rebuild=True)
    retriever = Retriever(index, TODAY)
    result = retriever.search("2026年5月的时候外卖订单的退款期限是多久", top_k=5)
    doc_ids = [hit.doc_id for hit in result.ranked]
    assert "KB-012" in doc_ids, doc_ids


def test_query_about_july_returns_v2(kb_versions: Path):
    index = load_index(kb_versions, kb_versions / "index.json", rebuild=True)
    retriever = Retriever(index, TODAY)
    result = retriever.search("2026年7月的时候外卖订单的退款期限是多久", top_k=5)
    doc_ids = [hit.doc_id for hit in result.ranked]
    assert "KB-013" in doc_ids, doc_ids
    assert doc_ids[0] == "KB-013", doc_ids


def test_query_about_july_still_returns_superseded_version(tmp_path: Path):
    """再出一版之后，问 7 月仍然应该出 KB-013，而不是最新版。"""
    kb = tmp_path / "kb"
    _write(
        kb / "policies/KB-012_退款政策_v1.md",
        _policy("KB-012", "退款政策 v1", "2025-10-01", "外卖订单在订单送达后 48 小时内可以申请退款。", "KB-013"),
    )
    _write(
        kb / "policies/KB-013_退款政策_v2.md",
        _policy("KB-013", "退款政策 v2", "2026-06-15", "外卖订单在订单送达后 24 小时内可以申请退款。", "KB-014"),
    )
    _write(
        kb / "policies/KB-014_退款政策_v3.md",
        _policy("KB-014", "退款政策 v3", "2026-08-01", "外卖订单在订单送达后 12 小时内可以申请退款。"),
    )
    index = load_index(kb, kb / "index.json", rebuild=True)
    retriever = Retriever(index, TODAY)
    result = retriever.search("今年7月的时候外卖订单多久内可以退款", top_k=5)
    doc_ids = [hit.doc_id for hit in result.ranked]
    assert "KB-013" in doc_ids, doc_ids
    assert doc_ids[0] == "KB-013", doc_ids