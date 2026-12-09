# DEBUG_LOG

初始状态：`make test` 全绿，公开评测 **7 / 22（31.8%）**。
最终状态：公开评测 **22 / 22（100%）**，测试 25 条全绿（新增 13 条回归用例）。

评测命令：

```bash
python eval/run_eval.py --base-url http://127.0.0.1:8000 --questions eval/public_questions.jsonl
```

> 说明：交接文档说“检索命中率 95%、测试全绿”，这两个数字都是真的，但都没意义——
> 测试绿是因为 `tests/conftest.py` 把 `Retriever.search` 整个替换成了固定返回，
> 检索、分块、清洗的正确性根本不经过测试；95% 是他手抽 20 题的结果，没覆盖到下面的问题。

---

## 1. 中文分词把整句当成一个词

| 项 | 内容 |
|---|---|
| **现象** | 检索题大面积失败，且失败时返回的 top-5 高度雷同：`KB-001, KB-003, KB-062, KB-020, KB-021`，与问题内容无关。例如 R05「发票怎么开」、R13「台风那天几点提前闭店」返回一模一样的 5 篇。 |
| **假设** | ① 检索打分（BM25/别名加权）有问题；② 元数据过滤把正确文档排除了；③ 索引里根本没有这些片段。 |
| **验证** | 直接调用分词器：`tokenize("发票怎么开")` → `['发票怎么开']`，只返回 **1 个 token**。再手工跑 `index.score_terms`，命中片段数为 **0**，说明不是排序问题，是压根没有词能命中。 |
| **根因** | `kbqa/tokenizer.py:22`：`return normalise(text).split()`，只按空白切词。中文没有空格，整句就是一个 token；BM25 只在“查询 token 与文档 token 完全相同”时才算命中，所以几乎永远不命中，最后靠 `retriever.search` 的补齐逻辑凑出 5 条 `score=0` 的结果。 |
| **修复** | commit `6fd8804`：ASCII 按词切，中文切“单字 + 相邻二元组”（`tokenizer-3`）。 |
| **回归测试** | `test_chinese_tokenizer_splits_into_bigrams`、`test_english_tokenizer_keeps_words`。修复前 `len(tokens) == 1`，断言 `len(tokens) > 5` 直接失败。 |

## 2. `.txt` 与 `.html` 文档从来没进索引

| 项 | 内容 |
|---|---|
| **现象** | R03 期望 `KB-062`（营业时间通知）、R05 期望 `KB-061`（FAQ）、R04 期望 `KB-022`（供应商邮件）全部搜不到，而这三篇恰好是 `legacy/*.txt`、`reference/*.html`、`notices/*.txt`。 |
| **假设** | ① 这三篇内容太短/太偏；② HTML 解析把正文丢了；③ 加载阶段就被过滤掉了。 |
| **验证** | 跑 `kbqa.rebuild`，输出 **32 篇文档**；而知识库里带 `KB-` 编号的文件有 **35 个**（33 个 `.md` 去掉 README + 2 个 `.txt` + 1 个 `.html`）。差的正好是三个非 md 文件。读 `loader.load_knowledge_base` 发现遍历时先按 `SUPPORTED_SUFFIXES` 过滤，而该集合只有 `{".md", ".markdown"}`。 |
| **根因** | `kbqa/loader.py:13`：`SUPPORTED_SUFFIXES` 少了 `.txt/.html/.htm`。`load_document` 里其实已经写好了 txt 与 html 的解析分支，只是走不到。 |
| **修复** | commit `380eeb3`：补全后缀集合；文档数 32 → 35。 |
| **回归测试** | `test_txt_and_html_documents_are_indexed`（临时 KB 里放 md/txt/html 各一篇 + 一个 README，断言三篇都进索引且 README 不算文档）。 |

## 3. 每篇文档只保留最后一个片段

| 项 | 内容 |
|---|---|
| **现象** | 修完第 2 条后，`kb_chunks` 仍然只有 **32**（等于文档数），而 35 篇文档总共约 80KB 文本，正常应有两百来个片段。检索时只要答案不在文档最后一个片段里，就永远搜不到。 |
| **假设** | ① `chunker` 没有切；② 切了但被去重；③ 缓存里存的是旧索引。 |
| **验证** | 直接调 `chunk_documents(docs)` 得到 186 个片段；再看 `build_index` 里写了 `chunks = list({chunk.doc_id: chunk for chunk in ...}.values())`——用 `doc_id` 做字典键，每篇只留最后一个。另外用 CACHE 键 `8651fac...` 对照，确认不是缓存问题。 |
| **根因** | `kbqa/index.py:161`：按 `doc_id` 去重。文档级去重 `load_knowledge_base` 已经做过（重复 doc_id 会告警并跳过），这里是重复且有害的去重。 |
| **修复** | commit `3535544`：直接使用 `chunk_documents(documents)`；片段 32 → 186。 |
| **回归测试** | `test_index_keeps_more_than_one_chunk_per_doc`（构造一篇 12 段的长文档，断言 `len(chunks) > len(docs_meta)`；修复前两者相等）。 |

## 4. 索引缓存键不含知识库内容

| 项 | 内容 |
|---|---|
| **现象** | 契约要求在**替换 `data/` 与 `knowledge_base/` 之后**执行重建命令，服务仍要正确。但 `.cache/index.json` 是提交进仓库的，而 `content_key()` 只哈希三个版本号——换了知识库，键不变，缓存命中，服务继续用旧索引，第二轮会全错。 |
| **假设** | 交接文档说“缓存跟着仓库走，clone 下来不用等建索引”，怀疑缓存失效机制没考虑内容变化。 |
| **验证** | 复制一份知识库，改掉其中一篇的正文，再算 `content_key`，得到**同一个值**；`load_index` 因此直接命中旧缓存。 |
| **根因** | `kbqa/index.py:23`：`content_key` 只拼 `INDEX_VERSION/CHUNKER_VERSION/TOKENIZER_VERSION`，没有任何文件指纹。 |
| **修复** | commit `3535544`：把知识库下每个文件的相对路径、大小、mtime 一起哈希进去。 |
| **回归测试** | `test_content_key_changes_when_kb_content_changes`。 |

## 5. 清洗把“同一订单的第二个商品”和退款行当重复删掉

| 项 | 内容 |
|---|---|
| **现象** | 修完检索后指标题仍差一点：M01（6 月全公司）`orders` 4286 期望、实际 4279，`qty` 少 72，`net_revenue` 少 1635，**`refund_amount` 恒为 0**。 |
| **假设** | ① 退款行被清洗剔除了；② 退款行被指标 SQL 排除了；③ 去重规则过严。 |
| **验证** | 查源库：`amount < 0` 的行有 82 条，且 `qty` 全为正（不会被 `qty<=0` 剔除）；但清洗后 `kept_refund_rows` 只有 **37**。再对比：同一 `order_id` 出现多行的有 434 组，其中既有“同单不同商品”（合法）也有“原单 + 退款行”（日期不同，也合法）。代码里用 `seen.add(order_id)` 判重，两类都会被删。 |
| **根因** | `kbqa/cleaning.py:143`：`if order_id in seen` —— 只按订单号判重，与 KB-001 §3.6“七个字段完全一致才算重复”不符。 |
| **修复** | commit `4bfd063`：改用已经算好的七字段 `key` 判重；重复行 429 → 100，保留行 17839 → 18168，退款行 37 → 82。 |
| **回归测试** | `test_cleaning_keeps_multiline_orders_and_refunds`（构造 5 行：同单两个商品、一行大小写不同的完全重复、一行退款、一行非法日期）。 |

## 6. 指标 SQL 把退款行整行排除，订单数用明细行数

| 项 | 内容 |
|---|---|
| **现象** | 即使第 5 条修好，`/api/metrics/summary` 的 `refund_amount` 仍然是 `0.0`；`net_revenue` 偏高；`orders` 等于明细行数（多行订单被算成多单）。M01 期望 `refund_amount=711`、`orders=4286`。 |
| **假设** | ① 清洗表里没有退款标记；② SQL 过滤条件写错。 |
| **验证** | 看 `query_metrics`：`WHERE ... AND is_refund = 0`，并且第二列直接写成常量 `0`（退款金额）；`orders` 用的是 `COUNT(*)`。与 KB-001 §4 对照逐条确认：净营业额 = 销售 + 退款（退款为负）、退款金额 = |退款行之和|、有效订单数 = 销售行不同 order_id 数、销量 = 销售 qty − 退款 qty。 |
| **根因** | `kbqa/tools.py:87-101`：SQL 与口径手册不符。 |
| **修复** | commit `29b6743`：`SUM(amount_cents)` 含退款；`refund_amount` 用 `SUM(CASE WHEN is_refund=1 THEN -amount_cents END)`；`orders` 改 `COUNT(DISTINCT CASE WHEN is_refund=0 THEN order_id END)`；`qty` 按销售减退款。 |
| **回归测试** | `test_metrics_follow_kb001`（自造 3 行源数据，逐项断言净营业额 5.00、退款 40.00、订单 1、销量 0、客单价 5.00）、`test_metrics_empty_range_returns_null_aov`。 |

## 7. `/api/health` 的 `kb_docs` 数的是目录文件数

| 项 | 内容 |
|---|---|
| **现象** | N01 失败：`kb_docs` 返回 **36**，而实际进索引的文档是 35（README.md 没有 KB 编号，不算文档）。契约 §1 明确写“实际进入索引的文档数，不是目录里的文件数”。 |
| **假设** | ① 加载器多算了一篇；② 健康检查自己重新数了文件。 |
| **验证** | 对照 `rebuild` 输出的“35 篇文档”与接口返回的 36，差 1；看代码，`health()` 里写的是 `sum(1 for path in kb_dir.rglob("*") if path.is_file())`。 |
| **根因** | `kbqa/service.py:70`。 |
| **修复** | commit `f9d71a7`：改成 `len(self.index.docs_meta)`。 |
| **回归测试** | `test_txt_and_html_documents_are_indexed` 同时保证了“没有 KB 编号的文件不算文档”；接口层由 `N01` 覆盖。 |

---

## 修复顺序与分数变化

| 阶段 | 改动 | 公开评测 |
|---|---|---|
| 初始 | — | 7 / 22（31.8%） |
| 第一批 | 加载格式、分块去重、缓存键、清洗判重、指标口径、health | 14 / 22（63.6%） |
| 第二批 | 中文分词 | **22 / 22（100%）** |

第一批修完后分数只从 7 涨到 14，剩下的题仍然全错——因为分词还坏着，检索题无论怎么修都命中不了。
这正是 README 说的“问题会互相遮挡”：**先修分块还是先修分词，看到的分数是一样的，只有都修完才跳变**。

---

## 我拍板的几个假设

| 问题 | 取舍 | 理由 |
|---|---|---|
| `.txt` 要不要当文档 | 当 | 契约 §0 说 `doc_id` 与文件格式无关；README 说知识库有 md/txt/html 三种格式 |
| 缓存要不要留在仓库 | 留，但键里加指纹 | 保留“clone 即用”的便利，同时保证换库必失效 |
| 售罄/停售类通知的权重 | 不额外加权 | 先让评测说话，避免为公开题过拟合 |
| `MAX_CHUNKS_PER_DOC = 1` | 保留 | 它是“挑片段”的规则，契约只约束“排序与条数”，补齐后仍按分数排序 |

---

## AI 用法

用了 AI 编程助手（DeepSeek Harness），主要用在三件事上：读代码、写验证脚本、复盘。

**AI 给过错误判断，我发现了两次：**

1. **它先怀疑检索打分。** 看到 R 题返回的 5 篇一模一样，AI 的第一反应是“BM25 的 IDF 或别名加权写错了”，建议去调 `retriever.py` 的权重。
   我没直接改，而是先打印 `tokenize("发票怎么开")` 的输出，发现整句只有一个 token——**根因在分词层，不在打分层**。这一步如果照 AI 说的去调权重，会改出一堆没用的常量。

2. **它一度认为 `.txt/.html` 已经支持。** 因为 `load_document` 里有完整的 html 解析分支，AI 判断“格式是支持的，问题在别处”。
   我数了一下重建输出：32 篇，而带编号的文件 35 个，差 3 篇正好是两个 txt 一个 html——**解析分支写了，但遍历时被 `SUPPORTED_SUFFIXES` 挡在外面**。

**AI 帮上忙的地方：**

- 指出 `content_key` 只哈希版本号、换知识库不会失效（第 4 条），这一条我一开始没想到，因为本地重建时缓存被删过，观察不到。
- 帮我写了自造数据的回归测试（第 5、6 条），比对着真实库断言更稳，换数据也不会红。

**结论：** AI 擅长“读得快、写验证脚本快”，但**判断根因必须自己验证**——两次都是靠“打印中间结果”纠正了它的猜测，而不是靠它说得有道理。
