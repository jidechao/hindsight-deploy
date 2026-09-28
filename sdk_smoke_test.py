"""SDK 冒烟测试：验证 hindsight-client 能连通本地部署的 Hindsight。"""

from hindsight_client import Hindsight

with Hindsight(base_url="http://localhost:8888") as client:
    v = client.get_version()
    print("server api_version:", v.api_version, "| mcp:", v.features.mcp)
    results = client.recall(bank_id="default", query="用户住在哪里？")
    print("recall hits:", len(results.results))
    for r in results.results[:3]:
        print("  -", r.text[:60])
