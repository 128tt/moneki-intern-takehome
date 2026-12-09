# 经营看板 + 知识库问答服务（实习作业）

给运营用的问答服务：一条线查 POS 销售数据，一条线查公司知识库。
本次评测只覆盖四个接口，契约见 `docs/API_CONTRACT.md`。

当前的公开评测结果：**22 / 22（100%）**，测试 **25 passed**。
调试过程和每个问题的根因见 [`DEBUG_LOG.md`](DEBUG_LOG.md)。

## 环境

- Python 3.12
- 依赖只有 `fastapi / uvicorn / httpx / pytest`，不需要大模型 Key

## 跑起来

```bash
cd starter
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 从 ../data 与 ../knowledge_base 重建清洗表和检索索引
make rebuild

# 起服务（默认 http://localhost:8000）
make run
```

Windows 下把 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`，其余命令相同；
或者直接：

```powershell
cd starter
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:DATA_DIR = "..\data"; $env:KB_DIR = "..\knowledge_base"
.\.venv\Scripts\python -m kbqa.rebuild
.\.venv\Scripts\python -m uvicorn kbqa.server:app --host 127.0.0.1 --port 8000
```

### 换数据 / 换知识库

```bash
make rebuild DATA_DIR=/path/to/data KB_DIR=/path/to/knowledge_base
```

也可以直接用环境变量：`DATA_DIR`、`KB_DIR`、`VAR_DIR`。
`make run` 与 `make rebuild` 都会把这些变量透传下去。

重建会生成两个产物：

| 产物 | 位置 | 说明 |
|---|---|---|
| 清洗表 | `var/clean.db` | 按 KB-001 §2–§3 清洗后的销售明细 |
| 检索索引 | `.cache/index.json` | 缓存键里包含知识库文件指纹，换库必失效 |

## 验证

```bash
# 单元测试（含 13 条回归用例）
make test

# 公开评测（需要服务已启动，在仓库根目录执行）
python eval/run_eval.py --base-url http://localhost:8000 --questions eval/public_questions.jsonl
```

评测输出 `report.json` / `report.md` 到当前目录，已被 `.gitignore` 忽略。

## 这次改了什么

| 问题 | 文件 | commit |
|---|---|---|
| 中文按空白分词，整句一个 token | `kbqa/tokenizer.py` | `6fd8804` |
| `.txt/.html` 被后缀白名单挡住 | `kbqa/loader.py` | `380eeb3` |
| 按 `doc_id` 去重，每篇只剩一个片段 | `kbqa/index.py` | `3535544` |
| 缓存键不含知识库内容 | `kbqa/index.py` | `3535544` |
| 清洗只按 `order_id` 判重 | `kbqa/cleaning.py` | `4bfd063` |
| 指标 SQL 排除退款行、订单数用明细行数 | `kbqa/tools.py` | `29b6743` |
| `kb_docs` 数的是文件数 | `kbqa/service.py` | `f9d71a7` |

新增测试：`starter/tests/test_regressions.py`（13 条）。
原 `tests/conftest.py` 把 `Retriever.search` 替换成固定返回，检索、分块、清洗的正确性不经过测试，
这组新用例不依赖那个夹具。

## 目录

```
data/             POS 导出的 SQLite + CSV（只读，不要改）
knowledge_base/   公司文档：md / txt / html（只读，不要改）
eval/             公开题库与评测脚本（只读，不要改）
docs/             API 契约
starter/          服务本体
  kbqa/           加载、切块、索引、检索、清洗、指标、规划、作答
  tests/          单元测试 + 回归测试
```

## 几个取舍

- **缓存留在仓库里**：clone 下来直接能起服务，但缓存键加入了知识库文件指纹，换库会强制重建。
- **分块参数**（`MAX_CHARS=420`、`OVERLAP_CHARS=90`）没有动：公开题不是靠调参过的，改参数只会让结果不可解释。
- **`MAX_CHUNKS_PER_DOC = 1`** 保留：它约束的是“挑哪些片段进入 top-k”，不是排序；补齐逻辑仍然按分数排序返回恰好 `top_k` 条。
- **没有为公开题写任何特判**：`grep` 一下就能确认，代码里没有 `KB-xxx` 或任何题目里的数字。
