"""最小可运行的"带长期记忆的 Agent"集成示例。

三段式记忆循环（agent 集成的核心模式）：
    1. 回答前 recall —— 把相关记忆注入 system prompt
    2. 调 LLM 生成回答
    3. 回答后 retain —— 把本轮对话写入记忆（事实抽取由 Hindsight 服务端的 LLM 完成）

依赖:
    pip install hindsight-client openai

环境:
    DEEPSEEK_API_KEY 已设置（或从 hindsight-deploy/.env 读取）
    本地 Hindsight 已启动: docker compose up -d  (API 在 localhost:8888)

说明:
    本示例使用同步封装（适合脚本 / REPL）。
    在 FastAPI、LangGraph 等异步框架中，请改用 arecall / aretain / acreate_bank，
    并在退出时调用 await client.aclose()。
"""

from __future__ import annotations

import os

from hindsight_client import Hindsight
from openai import OpenAI

BANK_ID = "my-agent"          # 每个 agent / 每个用户用一个独立 bank，数据严格隔离
HINDSIGHT_URL = "http://localhost:8888"

llm = OpenAI(
    api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
    base_url="https://api.deepseek.com",
)

SYSTEM_PROMPT = (
    "你是一个有长期记忆的助手。回答时优先利用下方「长期记忆」中的信息；"
    "当记忆与当前对话冲突时，以当前对话为准。"
)


def chat(memory: Hindsight, user_msg: str) -> str:
    """一轮带记忆的对话。"""

    # 1. 回答前：召回相关记忆（召回质量由服务端的 embedding + reranker 负责）
    recalled = memory.recall(
        bank_id=BANK_ID,
        query=user_msg,
        max_tokens=2048,   # 限制注入 prompt 的记忆体量，防止撑爆上下文
    )
    memory_block = "\n".join(f"- {r.text}" for r in recalled.results) or "（暂无相关记忆）"

    # 2. 调 LLM 生成回答
    answer = (
        llm.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {
                    "role": "system",
                    "content": f"{SYSTEM_PROMPT}\n\n# 长期记忆\n{memory_block}",
                },
                {"role": "user", "content": user_msg},
            ],
        )
        .choices[0]
        .message.content
        or ""
    )

    # 3. 回答后：写入本轮对话。Hindsight 服务端会用 LLM 自动抽取事实、
    #    做实体链接、去重合并，不需要客户端预处理。
    #    高吞吐场景可传 retain_async=True，避免阻塞对话返回。
    memory.retain(
        bank_id=BANK_ID,
        content=f"用户: {user_msg}\n助手: {answer}",
        metadata={"agent": "my-agent"},   # 可选：来源标记，UI 里可见
    )
    return answer


if __name__ == "__main__":
    with Hindsight(base_url=HINDSIGHT_URL, timeout=30.0) as memory:
        # 首次运行创建 bank（PUT 语义，幂等，重复执行无副作用）
        # retain_mission 引导 retain() 抽取哪些事实；如需配置 reflect 人格，
        # 可进一步调用 memory.update_bank_config(BANK_ID, reflect_mission=..., disposition_empathy=4)
        memory.create_bank(
            bank_id=BANK_ID,
            retain_mission="记住用户的偏好、事实和经历，忽略寒暄与无意义客套。",
        )

        print(chat(memory, "我叫张伟，住在杭州，最喜欢的编程语言是 Rust。"))
        print("---")
        print(chat(memory, "我最喜欢的编程语言是什么？"))   # 第二轮能答上 → 记忆生效
