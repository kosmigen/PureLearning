# 应用方向

本栏目按工程场景梳理 Python 的四条常见实践路径：本地自动化脚本、Web 与 API 服务、数据处理与分析、AI 与大模型应用。示例基于 Python 3.14（标准库语法普遍适用于 Python 3.12+）。

学过函数、循环和文件读写后，就可以直接完成第一个命令行自动化脚本。其余三个方向各有独立入口，可按实际目标切入并按需回顾前置基础。

## 专题导览

| 目标场景 | 起始专题 | 建议前置 |
| :--- | :--- | :--- |
| 汇总文件夹中的阅读记录，编写批处理脚本 | [自动化脚本](automation.md) | [文件读写](../00-language-basics/14-files.md) |
| 设计对外接口并构建 Web 后端服务 | [Web 与 API](01-web-and-api/01-http-and-api-contracts.md) | [网络编程](../02-general-programming/11-http-tls-and-websocket.md) |
| 清洗、聚合与分析结构化表格数据 | [NumPy 与 pandas](02-data-and-analytics/01-numpy-and-tabular-data.md) | [序列与切片](../00-language-basics/03-slices.md) |
| 接入大模型接口，构建工具调用与检索问答 | [大模型客户端](03-ai-and-llm-development/01-llm-native-client.md) | [环境与依赖](../00-language-basics/12-venv.md) |

## 用共享核心逻辑连接三个方向

在多入口应用中，同一份业务规则往往同时服务于 Web 接口、分析报表和问答助手。假设系统按天记录服务工单的处理数量：第一天分两批处理了 12 条和 8 条，第二天明确记录为 0 条，第三天没有上报数据。

无论外部入口是 HTTP 接口、数据管道还是大模型工具，先把核心汇总规则写成不依赖框架的纯函数，就能保证各端统计口径一致：

```python
def daily_summary(records: list[tuple[str, int]], goal: int = 20) -> list[dict[str, object]]:
    totals: dict[str, int] = {}
    for day, count in records:
        if type(count) is not int or count < 0:
            raise ValueError(f"{day} 的计数无效: {count!r}")
        totals[day] = totals.get(day, 0) + count

    return [
        {"date": day, "count": total, "reached": total >= goal}
        for day, total in sorted(totals.items())
    ]


rows = [("2026-04-01", 12), ("2026-04-01", 8), ("2026-04-02", 0)]
for item in daily_summary(rows):
    print(item)
```

输出：

```text
{'date': '2026-04-01', 'count': 20, 'reached': True}
{'date': '2026-04-02', 'count': 0, 'reached': False}
```

这段最小逻辑隐含了多方向共用的几条边界约定：

- **显式排除布尔值**：Python 中 `bool` 是 `int` 的子类，用 `type(count) is not int`（或同时判断 `isinstance(count, bool)`）可以阻止 `True`/`False` 混入整数计数。
- **区分零值与缺失**：`2026-04-02` 的计数为 `0`，表示当天确实有记录且处理量为零；未出现的 `2026-04-03` 属于“无数据”，不能默认按 `0` 统计，否则会拉低均值与达标率。
- **日期格式与记录唯一性**：这里假定日期已校验并规范为 `YYYY-MM-DD`，且输入列表不含重复导入的记录。如果收到两条完全相同的 `("2026-04-01", 8)`，仅凭日期与数量无法区分是重放导入还是两次独立上报，持久化层还需要为每条原始记录分配唯一编号。

## 按交付结果选择学习路径

三个进阶方向面对同一份数据时，关注的重心与验收边界各不相同：

| 方向 | 对外交付内容 | 首要验收边界 |
| :--- | :--- | :--- |
| Web 与 API | 按日期查询和写入 JSON 资源 | 零值返回完整记录，无数据的日期明确区分 `404` 或空结果，重复提交受唯一性保护 |
| 数据处理与分析 | 按天聚合指标、达标率与趋势图表 | 分母口径明确（例如仅统计有记录的两天，达标率为 `1/2`），缺失日期在绘图前显式处理 |
| AI 与大模型应用 | 基于真实记录回答问题并注明日期依据 | 能依据工具查询说明第一天合计达标，对缺失的第三天明确回答无记录而非猜测 |

- **Web 与 API**：先约定[HTTP 接口与 API 契约](01-web-and-api/01-http-and-api-contracts.md)，用 [Pydantic v2](01-web-and-api/02-pydantic-v2.md) 表达字段约束与序列化规则，再通过 [FastAPI](01-web-and-api/03-fastapi-core.md) 暴露路由与依赖注入；需要防止重复提交或持久化状态时，在[持久化与部署](01-web-and-api/04-api-persistence-and-deployment.md)层统一处理唯一约束与事务。
- **数据处理与分析**：可以分别用 [NumPy 与 pandas](02-data-and-analytics/01-numpy-and-tabular-data.md)、[Polars 惰性查询](02-data-and-analytics/02-polars-lazy-queries.md) 或 [DuckDB 本地分析](02-data-and-analytics/03-duckdb-analytics.md) 复现同一份汇总逻辑并逐行核对输出；遇到缺口日期或异常值时，先确定[数据质量与可视化](02-data-and-analytics/04-data-quality-and-visualization.md)口径，再生成图表。
- **AI 与大模型开发**：先把确定性计算封装为[函数调用与智能体](03-ai-and-llm-development/02-function-calling-and-agents.md)的只读工具，把业务口径说明文档交给[本地 RAG 与向量检索](03-ai-and-llm-development/03-local-rag-vector-db.md)；通过[大模型原生客户端](03-ai-and-llm-development/01-llm-native-client.md)留存请求与输出，再用[应用评测与回归验证](03-ai-and-llm-development/04-evaluating-llm-apps.md)核对模型是否混淆了零值与缺失。

## 跨方向组合时的职责边界

当一个系统同时包含 Web 接口、大规模数据分析和大模型问答时，保持各层边界清晰比堆叠框架更重要：

- **Web 层负责契约与访问控制**：解析请求、校验字段类型、执行身份认证与资源授权、记录链路追踪 ID，并把耗时任务转为异步队列或流式响应。
- **数据层负责确定性存储与计算**：将原始文件清洗后转为列式存储（如 Parquet），由 DuckDB 或 Polars 执行过滤、分组和聚合，不把大表逐行拉进纯 Python 循环，也不把原始数据直接塞给大模型心算。
- **AI 层负责语义理解、检索与工具编排**：在受控工具集和检索证据范围内组织自然语言回答，通过结构化输出约束返回格式，并用离线评测集跟踪改动后的回归质量。

## 习题

??? question "习题 1：划分跨三层文献分析平台的模块边界"

    假设需要搭建一个“本地科研文献与实验数据分析平台”：用户通过 HTTP 接口上传数百份 PDF 论文和 CSV 实验报告，系统既要对百万行实验指标做快速分组聚合统计，又要支持自然语言问答并给出原文页码引用。请列出 Web 层、数据层、AI 层各自选用的核心工具与层间契约边界。

    ??? note "参考解答"

        可将系统按职责拆为三层，层间通过强类型模式和只读工具契约衔接：

        1. **Web 与 API 接入层（FastAPI + Pydantic v2）**：
           - 暴露文档上传接口（文件入库后异步处理，返回 `202 Accepted` 与 `job_id`）、指标聚合查询接口以及流式 SSE 问答接口。
           - 用 Pydantic v2 定义请求、响应和错误结构，在网关与日志中透传 `request_id`。
        2. **结构化数据分析层（Polars / DuckDB + Parquet）**：
           - 后台任务校验并清洗上传的 CSV，按主题或时间分区落盘为 Parquet 文件。
           - 指标聚合直接由 DuckDB SQL 或 Polars `LazyFrame` 执行列裁剪与向量化聚合，避免在纯 Python 循环中逐行遍历百万行数据。
        3. **AI 与检索问答层（混合检索 + Structured Outputs + 离线评测）**：
           - 将 PDF 按章节切块，保留 `doc_id` 与页码元数据，写入本地向量库并建立全文索引。
           - 问答时结合向量与全文混合检索，将“指标统计”封装为只读 Function Calling 工具直接调用数据层查询；最终输出带页码引用的结构化结果，并在上线前用固定评测集做回归检查。

??? question "习题 2：为什么不宜把大表直接放进 Prompt 让模型计算统计值"

    有人把一份 5,000 行的 CSV 销售数据直接拼进 LLM Prompt，让模型计算“华东区第三季度客单价中位数”。请从准确性、上下文成本、延迟和可审计性四个维度说明问题所在，并给出合理的工程方案。

    ??? note "参考解答"

        1. **准确性无法保证**：大语言模型基于概率预测生成文本，并不执行精确的数值排序与累加，大表统计极易产生看似合理但数值错误的幻觉结果。
        2. **Token 成本高且易截断**：5,000 行 CSV 通常消耗数十万 Token，单次请求开销高，还容易超出上下文窗口或在长上下文中间位置丢失细节。
        3. **首字延迟显著增加**：超长输入会大幅拉长 Prefill 预填充阶段耗时，交互体验差。
        4. **难以审计与复现**：同一问题多次运行可能给出不同数值，缺少可核验的计算过程，无法满足业务或财务审计要求。

        **合理方案**：采用 **Tool Calling + DuckDB / Polars**。只向模型提供表结构（列名、类型与口径说明），让模型产出受限的查询参数或只读查询语句，交由 DuckDB 或 Polars 计算出确定结果，再把统计结果交回模型生成解释文本。

??? question "习题 3：编写跨层复用的多错误路径校验器"

    使用 Python 标准库编写函数 `validate_record(payload)`，同时满足 API 入参校验、数据清洗入口与大模型工具参数校验的常见需求：要求 `id` 为正整数、`score` 为 `[0.0, 100.0]` 内的有限数值（排除 `bool`、`NaN` 和无穷大）、`tags` 为非空字符串列表。函数需收集并返回**全部**出错字段的路径与说明，而不是遇到第一处错误就中止。

    ??? note "参考解答"

        在接口边界与工具调用中，一次性返回全部字段错误路径比只报第一条错误更能减少客户端和模型的往返重试次数：

        ```python
        import math
        from typing import Any


        def validate_record(payload: dict[str, Any]) -> list[dict[str, str]]:
            errors: list[dict[str, str]] = []

            rec_id = payload.get("id")
            if isinstance(rec_id, bool) or not isinstance(rec_id, int) or rec_id <= 0:
                errors.append({"loc": "id", "msg": "必须为正整数"})

            score = payload.get("score")
            if (
                isinstance(score, bool)
                or not isinstance(score, (int, float))
                or not math.isfinite(score)
                or not (0.0 <= float(score) <= 100.0)
            ):
                errors.append({"loc": "score", "msg": "必须为 [0, 100] 范围内的有限数值"})

            tags = payload.get("tags")
            if (
                not isinstance(tags, list)
                or not tags
                or not all(isinstance(tag, str) and tag.strip() for tag in tags)
            ):
                errors.append({"loc": "tags", "msg": "必须为非空字符串列表"})

            return errors


        print("合法记录:", validate_record({"id": 101, "score": 95.5, "tags": ["python", "api"]}))
        print("异常记录:", validate_record({"id": True, "score": float("nan"), "tags": []}))
        ```

        输出：

        ```text
        合法记录: []
        异常记录: [{'loc': 'id', 'msg': '必须为正整数'}, {'loc': 'score', 'msg': '必须为 [0, 100] 范围内的有限数值'}, {'loc': 'tags', 'msg': '必须为非空字符串列表'}]
        ```

## 参考资料

- [FastAPI 官方文档](https://fastapi.tiangolo.com/)
- [Pydantic v2 官方文档](https://docs.pydantic.dev/latest/)
- [Polars 用户指南](https://docs.pola.rs/)
- [DuckDB Python API 文档](https://duckdb.org/docs/stable/clients/python/overview.html)
