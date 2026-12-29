"""生产级 Agent 记忆集成演示：覆盖线上接入最常用的 5 类能力。

演示内容（全部使用异步 API + await client.aclose()，自建临时 bank 并在结束时清理）：
    1. 异步与后台写入     —— retain_async=True + 幂等 operation_id + operations 轮询
    2. 批量写入与覆盖更新 —— aretain_batch + document_id + update_mode="replace"
    3. 标签隔离与规则作用域 —— tags_match (any vs any_strict) + tag_groups 布尔过滤
                              + 按标签生效的 directive
    4. 精细检索控制       —— types / include_entities / include_chunks /
                              temporal_window / min_scores / trace
    5. MCP 原生接入验证   —— 探测 /mcp/{bank_id}/ 端点并打印接入配置

依赖:  pip install hindsight-client
运行:  uv run --no-project --with hindsight-client python production_agent_demo.py
"""

from __future__ import annotations

import asyncio
import json
import uuid

import aiohttp
from hindsight_client import Hindsight

HINDSIGHT_URL = "http://localhost:8888"
DEMO_BANK = "prod-agent-demo"
DIVIDER = "\n" + "=" * 66 + "\n"


async def wait_for_operation(
    client: Hindsight,
    bank_id: str,
    operation_id: str,
    timeout_s: float = 60.0,
) -> str:
    """轮询异步 retain / 批量任务直到完成或失败。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        op = await client.operations.get_operation_status(bank_id, operation_id)
        if op.status in ("completed", "failed", "cancelled"):
            return op.status
        await asyncio.sleep(0.5)
    raise TimeoutError(f"Operation {operation_id} did not finish within {timeout_s}s")


async def probe_mcp_endpoint(base_url: str, bank_id: str) -> dict:
    """向 Hindsight 内置 MCP HTTP 端点发送一次标准 initialize 探测。"""
    mcp_url = f"{base_url.rstrip('/')}/mcp/{bank_id}/"
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "production-agent-demo", "version": "1.0.0"},
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(mcp_url, json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            raw = await resp.text()
            if resp.status != 200:
                return {"url": mcp_url, "status": resp.status, "body": raw[:200]}
            # Streamable HTTP 可能返回 JSON 或 SSE (`data: {...}`)
            data_line = next((line[5:].strip() for line in raw.splitlines() if line.startswith("data:")), raw.strip())
            parsed = json.loads(data_line)
            server_info = parsed.get("result", {}).get("serverInfo", {})
            return {"url": mcp_url, "status": resp.status, "serverInfo": server_info}


async def main() -> None:
    client = Hindsight(base_url=HINDSIGHT_URL, timeout=60.0)
    try:
        # 创建临时演示 bank（幂等 PUT），并启用 retain_mission 引导事实抽取
        await client.acreate_bank(
            bank_id=DEMO_BANK,
            retain_mission="准确提取项目代号、发布时间、负责团队、预算与权限级别等关键事实。",
        )

        try:
            # =================================================================
            # 第 1 幕：异步后台写入 + 幂等 operation_id + 任务轮询
            # =================================================================
            print(DIVIDER + "【第 1 幕】异步写入 retain_async=True + 幂等 operation_id + 状态轮询\n")

            op_id = str(uuid.uuid4())
            receipt = await client.aretain(
                bank_id=DEMO_BANK,
                content="项目 Alpha 的负责人是林溪，采用 Rust 与 PostgreSQL 构建核心引擎。",
                document_id="doc-alpha-overview",
                tags=["project:alpha", "scope:public"],
                timestamp="2026-03-10T10:00:00Z",
                retain_async=True,
                operation_id=op_id,  # 幂等键：网络超时重试时传同一个 UUID 不会重复写入
            )
            print(f"已提交后台任务: operation_id={receipt.operation_id} (async={receipt.var_async})")
            final_status = await wait_for_operation(client, DEMO_BANK, receipt.operation_id)
            print(f"后台任务完成状态: {final_status}")

            # =================================================================
            # 第 2 幕：批量写入 + 按 document_id 覆盖更新 (update_mode="replace")
            # =================================================================
            print(DIVIDER + "【第 2 幕】批量写入 aretain_batch + 按 document_id 覆盖更新\n")

            await client.aretain_batch(
                bank_id=DEMO_BANK,
                items=[
                    {
                        "content": "项目 Alpha 计划在 2026 年 Q3 发布 v1.0。",
                        "document_id": "doc-alpha-schedule",
                        "tags": ["project:alpha", "scope:public"],
                        "timestamp": "2026-03-12T09:00:00Z",
                    },
                    {
                        "content": "项目 Alpha 的年度保密预算上限为 300 万元，仅供管理层查阅。",
                        "document_id": "doc-alpha-budget",
                        "tags": ["project:alpha", "scope:confidential", "domain:finance"],
                        "timestamp": "2026-03-15T14:00:00Z",
                    },
                    {
                        "content": "项目 Beta 由陈默负责，主要面向移动端离线同步。",
                        "document_id": "doc-beta-overview",
                        "tags": ["project:beta", "scope:public"],
                        "timestamp": "2026-01-20T11:00:00Z",
                    },
                    {
                        "content": "公司每周五下午举行全员技术分享会。",
                        "document_id": "doc-general-note",
                        # 刻意不打 tags，用于演示 tags_match="any" 与 "any_strict" 的区别
                        "timestamp": "2026-02-01T15:00:00Z",
                    },
                ],
            )
            print("批量写入 4 篇文档完成。")

            # 用相同 document_id + update_mode="replace" 修订排期（替换旧事实，不产生重复矛盾记录）
            await client.aretain(
                bank_id=DEMO_BANK,
                content="项目 Alpha 的发布排期已调整为 2026 年 Q4 发布 v1.0。",
                document_id="doc-alpha-schedule",
                tags=["project:alpha", "scope:public"],
                timestamp="2026-03-20T16:00:00Z",
                update_mode="replace",
            )
            recalled_schedule = await client.arecall(
                bank_id=DEMO_BANK,
                query="项目 Alpha 什么时候发布 v1.0？",
                tags=["project:alpha"],
                tags_match="any_strict",
            )
            print("覆盖更新后的排期召回:")
            for r in recalled_schedule.results[:3]:
                print("  -", r.text)

            # =================================================================
            # 第 3 幕：标签隔离（any vs any_strict / tag_groups NOT / 标签 directive）
            # =================================================================
            print(DIVIDER + "【第 3 幕】标签隔离：tags_match / tag_groups 布尔过滤 / 按标签触发的 directive\n")

            res_any = await client.arecall(
                bank_id=DEMO_BANK,
                query="项目 Alpha 和公司活动有哪些信息？",
                tags=["project:alpha"],
                tags_match="any",        # 包含未打标签的全局记忆
            )
            res_strict = await client.arecall(
                bank_id=DEMO_BANK,
                query="项目 Alpha 和公司活动有哪些信息？",
                tags=["project:alpha"],
                tags_match="any_strict",  # 严格排除未打标签的记忆
            )
            print(f"tags_match='any' 命中 {len(res_any.results)} 条；tags_match='any_strict' 命中 {len(res_strict.results)} 条")

            # 复杂布尔过滤：只要 project:alpha，且明确排除 scope:confidential
            res_public_only = await client.arecall(
                bank_id=DEMO_BANK,
                query="项目 Alpha 的负责人、排期和预算分别是什么？",
                tag_groups=[
                    {"tags": ["project:alpha"], "match": "any_strict"},
                    {"not": {"tags": ["scope:confidential"], "match": "any_strict"}},
                ],
            )
            print("\ntag_groups (project:alpha AND NOT scope:confidential) 召回结果:")
            for r in res_public_only.results:
                print("  -", r.text)

            # 创建仅在 domain:finance 标签下生效的合规 directive
            await client.acreate_directive(
                bank_id=DEMO_BANK,
                name="财务合规提示",
                content="凡涉及预算或金额的回答，结尾必须注明：【财务数据以正式审批单为准】。",
                tags=["domain:finance"],
            )

            r_normal = await client.areflect(
                bank_id=DEMO_BANK,
                query="项目 Alpha 用什么技术栈？",
                tags=["project:alpha"],
                tags_match="any_strict",
                budget="low",
            )
            r_finance = await client.areflect(
                bank_id=DEMO_BANK,
                query="项目 Alpha 的预算是多少？",
                tags=["domain:finance"],
                tags_match="any_strict",
                budget="low",
            )
            print("\n[无 domain:finance 标签的 reflect（不触发财务规则）]:")
            print(" ", r_normal.text.strip().splitlines()[0])
            print("\n[带 domain:finance 标签的 reflect（触发财务合规 directive）]:")
            print(" ", r_finance.text.strip())

            # =================================================================
            # 第 4 幕：精细检索控制（types / entities / chunks / temporal / min_scores / trace）
            # =================================================================
            print(DIVIDER + "【第 4 幕】精细检索控制：entities / chunks / temporal_window / min_scores / trace\n")

            detailed = await client.arecall(
                bank_id=DEMO_BANK,
                query="林溪负责的项目在 2026 年 3 月有什么动态？",
                types=["world", "experience"],
                max_tokens=2048,
                include_entities=True,
                include_chunks=True,
                query_timestamp="2026-03-25T00:00:00Z",
                temporal_window={
                    "start": "2026-03-01T00:00:00Z",
                    "end": "2026-03-31T23:59:59Z",
                },
                min_scores={"semantic": 0.15, "final": 0.10},
                trace=True,
            )
            print(f"命中记忆: {len(detailed.results)} 条")
            for r in detailed.results[:3]:
                print("  -", r.text)
            entities = getattr(detailed, "entities", None) or {}
            chunks = getattr(detailed, "chunks", None) or {}
            print(f"附带实体数: {len(entities)} | 附带原文 chunk 数: {len(chunks)} | trace 已返回: {detailed.trace is not None}")

            # =================================================================
            # 第 5 幕：MCP 原生接入探测
            # =================================================================
            print(DIVIDER + "【第 5 幕】MCP 协议原生接入验证\n")

            version = await client.aget_version()
            print(f"服务端 api_version={version.api_version} | features.mcp={version.features.mcp}")
            mcp_probe = await probe_mcp_endpoint(HINDSIGHT_URL, DEMO_BANK)
            print("MCP initialize 探测结果:", mcp_probe)
            print("\n可直接接入支持 MCP 的客户端（如 Claude Code）:")
            print(f"  claude mcp add --transport http hindsight-demo {HINDSIGHT_URL}/mcp/{DEMO_BANK}/")

        finally:
            await client.adelete_bank(bank_id=DEMO_BANK)
            print(DIVIDER + f"演示完成，已清理临时 bank: {DEMO_BANK}\n")
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
