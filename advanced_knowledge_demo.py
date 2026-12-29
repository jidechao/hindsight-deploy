"""高阶记忆与知识能力演示：Mental Models / Pages / Knowledge Banks / 文件摄入。

演示内容（全部使用异步 API + await client.aclose()，自建临时 bank 与知识库并在结束时清理）：
    1. Mental Models（心智模型） —— 从零散事实自动提炼高层认知、混合搜索、刷新与版本历史
    2. Pages（合成文档树）       —— 建目录 + 建自动刷新页面 + 查树结构 + 混合搜索 + 渲染 Markdown
    3. Knowledge Banks（知识库） —— 创建独立知识库、摄入运维手册、挂载到记忆 Bank 实现融合 reflect
    4. 文件记忆摄入              —— aretain_files() 上传本地文档，后台自动解析抽取并可召回

依赖:  pip install hindsight-client
运行:  uv run --no-project --with hindsight-client python advanced_knowledge_demo.py
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from hindsight_client import Hindsight

HINDSIGHT_URL = "http://localhost:8888"
DEMO_BANK = "adv-knowledge-demo"
DEMO_KB = "adv-ops-kb-demo"
DIVIDER = "\n" + "=" * 66 + "\n"


async def wait_for_operation(
    client: Hindsight,
    bank_id: str,
    operation_id: str,
    timeout_s: float = 120.0,
) -> str:
    """轮询单个异步任务直到完成。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        op = await client.operations.get_operation_status(bank_id, operation_id)
        if op.status in ("completed", "failed", "cancelled"):
            return op.status
        await asyncio.sleep(0.8)
    raise TimeoutError(f"Operation {operation_id} did not finish within {timeout_s}s")


async def wait_for_bank_idle(
    client: Hindsight,
    bank_id: str,
    timeout_s: float = 120.0,
) -> None:
    """等待该 bank 下所有后台任务（含 file_retain 派发的子 batch_retain 任务）全部结束。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    quiet_polls = 0
    while loop.time() < deadline:
        busy = []
        for status in ("pending", "processing"):
            res = await client.operations.list_operations(bank_id, status=status, limit=100)
            busy.extend(res.operations or [])
        if not busy:
            quiet_polls += 1
            if quiet_polls >= 2:
                return
        else:
            quiet_polls = 0
        await asyncio.sleep(0.5)
    raise TimeoutError(f"Bank {bank_id} operations did not settle within {timeout_s}s")


async def main() -> None:
    client = Hindsight(base_url=HINDSIGHT_URL, timeout=90.0)
    try:
        # 初始化临时记忆 Bank 与独立知识库
        await client.acreate_bank(
            bank_id=DEMO_BANK,
            retain_mission="准确提取系统技术栈、数据库与向量索引约定、缓存组件与风险点。",
        )
        await client.acreate_knowledge_bank(DEMO_KB)

        try:
            # 先写入一组团队架构记忆，作为后续 Mental Model 与 Page 的知识素材
            await client.aretain_batch(
                bank_id=DEMO_BANK,
                items=[
                    {
                        "content": "核心订单服务使用 Python FastAPI + PostgreSQL 17，通过 pgvector 的 HNSW 索引存储 1536 维向量。",
                        "document_id": "arch-01",
                    },
                    {
                        "content": "缓存层目前使用 Redis 7，但团队计划在 Q4 评估迁移到 Valkey 以降低许可风险。",
                        "document_id": "arch-02",
                    },
                    {
                        "content": "检索规范要求先走语义 + BM25 混合召回，再经 SiliconFlow Qwen3-Reranker 重排，线上延迟目标 < 200ms。",
                        "document_id": "arch-03",
                    },
                ],
            )

            # =================================================================
            # 第 1 幕：Mental Models（心智模型：创建、检索、刷新、历史版本）
            # =================================================================
            print(DIVIDER + "【第 1 幕】Mental Models：自动综合高层认知 + 检索 + 刷新历史\n")

            mm_created = await client.acreate_mental_model(
                bank_id=DEMO_BANK,
                id="arch-overview",
                name="系统架构总览",
                source_query="总结当前系统的技术栈、存储与检索选型，以及已知风险",
                trigger={"refresh_after_consolidation": True},
            )
            mm_status = await wait_for_operation(client, DEMO_BANK, mm_created.operation_id)
            print(f"Mental Model 首次构建状态: {mm_status}")

            mm = await client.aget_mental_model(DEMO_BANK, "arch-overview")
            print("首次综合内容预览:\n", (mm.content or "")[:300], "...\n")

            # 混合搜索心智模型
            mm_hits = await client.asearch_mental_models(DEMO_BANK, q="缓存和向量索引选型")
            print(f"asearch_mental_models 命中: {len(mm_hits.results)} 条 -> {[r.name for r in mm_hits.results]}")

            # 写入一条新决策，触发增量/全量刷新，观察版本历史
            await client.aretain(
                bank_id=DEMO_BANK,
                content="架构评审已正式拍板：缓存层从 Redis 迁移至 Valkey 8，已完成灰度验证。",
                document_id="arch-04",
            )
            refreshed = await client.arefresh_mental_model(DEMO_BANK, "arch-overview")
            ref_status = await wait_for_operation(client, DEMO_BANK, refreshed.operation_id)
            history = await client.aget_mental_model_history(DEMO_BANK, "arch-overview")
            print(f"刷新状态: {ref_status} | 历史版本数: {len(history)}")

            # =================================================================
            # 第 2 幕：Pages（自动刷新的合成文档树）
            # =================================================================
            print(DIVIDER + "【第 2 幕】Pages：目录树 + 自动合成 Markdown 页面 + 混合搜索\n")

            folder = await client.acreate_page_folder(DEMO_BANK, name="工程手册")
            page_created = await client.acreate_page(
                bank_id=DEMO_BANK,
                name="数据库与检索规范",
                source_query="整理团队关于数据库、向量索引维度和混合检索重排的约定",
                parent_id=folder.id,
                # 演示时立即纳入原始事实，避免等待后台巩固
                trigger={"fact_types": ["world", "experience", "observation"]},
            )
            page_status = await wait_for_operation(client, DEMO_BANK, page_created.operation_id)
            print(f"Page 构建状态: {page_status} | page_id={page_created.page_id}")

            tree = await client.aget_page_tree(DEMO_BANK)
            summary = [
                f"{r.kind}:{r.name} -> {[c.name for c in (r.children or [])]}"
                for r in tree.roots
            ]
            print(f"Page 树根节点数: {len(tree.roots)} -> {summary}")

            page_doc = await client.aget_page(DEMO_BANK, page_created.page_id)
            print("渲染 Markdown 预览:\n", (page_doc.body or "")[:280], "...\n")

            page_hits = await client.asearch_pages(DEMO_BANK, q="pgvector HNSW 重排")
            print(f"asearch_pages 命中: {len(page_hits.results)} 条 -> {[r.name for r in page_hits.results]}")

            # =================================================================
            # 第 3 幕：Knowledge Banks（外部知识库 + 与记忆 Bank 融合 reflect）
            # =================================================================
            print(DIVIDER + "【第 3 幕】Knowledge Banks：摄入运维手册 + 挂载到记忆 Bank 融合推理\n")

            ingest_res = await client.aingest_knowledge_texts(
                DEMO_KB,
                items=[
                    {
                        "document_id": "runbook-pg-pool",
                        "filename": "pg_pool_runbook.md",
                        "tags": ["ops", "postgres"],
                        "text": (
                            "# PostgreSQL 连接池打满应急手册\n\n"
                            "1. 先在监控面板确认 `db_pool_waiting` 是否持续大于 0。\n"
                            "2. 执行 `SELECT pid, state, query_start, left(query, 80) FROM pg_stat_activity WHERE state != 'idle'` 排查慢查询与长事务。\n"
                            "3. 若为突发流量导致，先临时把连接池 `max` 从 100 调高到 150，并开启只读降级。\n"
                            "4. 事后 24 小时内提交根因复盘至值班群。"
                        ),
                    }
                ],
                ingest_async=False,
            )
            print(f"知识库摄入完成: document_ids={ingest_res.document_ids}")

            kb_hits = await client.asearch_knowledge_bank(DEMO_KB, query="数据库连接池打满怎么排查")
            print(f"直接搜索知识库命中: {len(kb_hits.results)} 条")
            if kb_hits.results:
                print("  首条命中预览:", kb_hits.results[0].text[:120].replace("\n", " "))

            # 将外部知识库挂载到记忆 Bank，让 reflect 同时结合“团队架构记忆 + 外部运维手册”
            await client.aupdate_bank_config(DEMO_BANK, knowledge_banks=[DEMO_KB])
            fused_answer = await client.areflect(
                bank_id=DEMO_BANK,
                query="结合我们订单服务的数据库与缓存技术栈，以及运维手册，如果数据库连接池打满该如何排查？",
                budget="low",
            )
            print("\n融合 reflect（团队记忆 + 外部 Knowledge Bank）回答:\n", fused_answer.text[:500])

            # =================================================================
            # 第 4 幕：文件记忆摄入（aretain_files）
            # =================================================================
            print(DIVIDER + "【第 4 幕】文件记忆摄入：aretain_files 上传本地文档并自动抽取\n")

            with tempfile.TemporaryDirectory() as tmp_dir:
                report_path = Path(tmp_dir) / "incident_postmortem.md"
                report_path.write_text(
                    "# 2026-11-18 支付回调延迟事故复盘\n\n"
                    "- 根因：第三方签名校验接口超时（默认 30s），占满 worker 协程池。\n"
                    "- 改进措施：将外部校验超时收紧到 3s，并为回调处理增加独立队列与熔断器。\n",
                    encoding="utf-8",
                )
                file_receipt = await client.aretain_files(
                    bank_id=DEMO_BANK,
                    files=[report_path],
                    files_metadata=[{"context": "生产事故复盘报告", "tags": ["source:postmortem"]}],
                )
                print(f"文件已提交后台解析: operation_ids={file_receipt.operation_ids}")
                for op_id in file_receipt.operation_ids:
                    f_status = await wait_for_operation(client, DEMO_BANK, op_id)
                    print(f"文件解析任务状态 ({op_id}): {f_status}")
                # file_retain 解析完成后会派发子 batch_retain 任务，等待其落库
                await wait_for_bank_idle(client, DEMO_BANK)

            recalled_file = await client.arecall(
                bank_id=DEMO_BANK,
                query="支付回调延迟事故的根因和改进措施是什么？",
                tags=["source:postmortem"],
                tags_match="any_strict",
            )
            print(f"从上传文件中召回的记忆 ({len(recalled_file.results)} 条):")
            for r in recalled_file.results[:3]:
                print("  -", r.text)

        finally:
            await client.adelete_bank(bank_id=DEMO_BANK)
            await client.adelete_knowledge_bank(DEMO_KB)
            print(DIVIDER + f"演示完成，已清理临时 bank ({DEMO_BANK}) 与知识库 ({DEMO_KB})。\n")
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
