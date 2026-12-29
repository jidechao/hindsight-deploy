"""reflect 功能演示：展示 recall 拿不到的四个能力。

演示内容（共 4 幕，每幕一次服务端 LLM 调用，走 DeepSeek）：
    1. 基础 reflect           —— 对已有记忆做综合推理
    2. context 参数           —— 同一问题，不同背景 → 不同侧重的回答
    3. bank 人格三件套        —— reflect_mission（身份）+ directive（硬规则）+
                                 disposition_*（怀疑度等）如何改变回答风格
    4. 结构化输出 + 证据溯源   —— response_schema 强制 JSON；include_facts 返回
                                 回答所依据的记忆列表

依赖:  pip install hindsight-client
环境:  本地 Hindsight 已启动（localhost:8888）；第 1/2/4 幕使用 default bank
       的既有数据（张伟测试数据），第 3 幕自建 reflect-demo bank 并在结束时删除。
"""

from __future__ import annotations

from hindsight_client import Hindsight

DIVIDER = "\n" + "=" * 62 + "\n"
DEMO_BANK = "reflect-demo"

with Hindsight(base_url="http://localhost:8888", timeout=60.0) as client:
    # =========================================================================
    # 第 1 幕：基础 reflect —— 记忆的综合推理（对比 recall 只给素材）
    # =========================================================================
    print(DIVIDER + "【第 1 幕】基础 reflect：把零散事实综合成带边界的回答\n")

    answer = client.reflect(bank_id="default", query="介绍一下张伟", budget="low")
    print(answer.text)

    # =========================================================================
    # 第 2 幕：context 参数 —— 同一问题，不同背景
    # =========================================================================
    print(DIVIDER + "【第 2 幕】context 参数：换背景，换侧重\n")

    print("--- context = '准备安排技术分享，需要找主讲人' ---")
    a1 = client.reflect(
        bank_id="default",
        query="张伟适合做什么分享？",
        context="团队在准备技术分享会，正在物色主讲人",
        budget="low",
    )
    print(a1.text)

    print("\n--- context = 'HR 做候选人背景摸底' ---")
    a2 = client.reflect(
        bank_id="default",
        query="张伟适合做什么分享？",
        context="HR 从团队稳定性角度了解成员情况",
        budget="low",
    )
    print(a2.text)

    # =========================================================================
    # 第 3 幕：bank 人格三件套 —— reflect_mission + directive + disposition_*
    #   只影响 reflect，不影响 recall。这里建一个"高怀疑度+硬规则"的演示 bank。
    # =========================================================================
    print(DIVIDER + "【第 3 幕】人格三件套：reflect_mission / directive / disposition\n")

    client.create_bank(
        bank_id=DEMO_BANK,
        reflect_mission="我是严谨的科技投资观察者，只依据已记录的信息谨慎判断，"
        "对未经证实的说法保持怀疑，绝不给出确定性结论。",
    )
    try:
        # 新版通过 update_bank_config 配置 disposition（替代已弃用的 disposition dict）
        client.update_bank_config(
            DEMO_BANK,
            disposition_skepticism=5,   # 最高怀疑度
            disposition_literalism=4,
            disposition_empathy=2,
        )
        # directive 是硬规则：reflect 必须遵守（对比 disposition 只是"软"影响风格）
        client.create_directive(
            bank_id=DEMO_BANK,
            name="免责声明",
            content="任何回答的结尾必须附上一句风险提示：以上仅为记录信息的整理，不构成建议。",
        )

        # 写入一条"值得怀疑"的说法：单一来源、无佐证
        client.retain(
            bank_id=DEMO_BANK,
            content="朋友说这家初创公司明年肯定上市，估值翻十倍。",
        )

        answer = client.reflect(bank_id=DEMO_BANK, query="这家公司值得投吗？", budget="low")
        print(answer.text)
        print("\n（观察点：① 对单一来源传言保持怀疑，不背书；② 结尾出现了 directive 要求的风险提示）")
    finally:
        # 无论是否异常都清理演示 bank（default bank 的数据保留不动）
        client.delete_bank(bank_id=DEMO_BANK)

    # =========================================================================
    # 第 4 幕：结构化输出 + 证据溯源 —— 面向程序的处理，而不是给人读的散文
    # =========================================================================
    print(DIVIDER + "【第 4 幕】结构化输出 + 证据溯源\n")

    answer = client.reflect(
        bank_id="default",
        query="张伟的基本画像是什么？",
        budget="low",
        # JSON Schema：reflect 直接返回可解析的结构化数据（不需要二次解析自由文本）
        response_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "city": {"type": "string"},
                "favorite_language": {"type": "string"},
                "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            },
            "required": ["name", "city", "favorite_language", "confidence"],
        },
        include_facts=True,  # 返回 based_on：这个回答依据了哪些记忆
    )

    print("结构化输出 structured_output:")
    print(answer.structured_output)

    print("\nbased_on（回答依据的记忆，含来源引文）:")
    based_on = answer.based_on
    for fact in (getattr(based_on, "memories", None) or []):
        print(f"  - [{fact.id}] {fact.text[:80]}")

    print(DIVIDER + f"演示完成，已清理 {DEMO_BANK} bank。\n")
