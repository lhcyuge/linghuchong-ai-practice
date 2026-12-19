"""最小例子：只验证真实片段位置，绝不把它当成答对。"""

import json

document = "DNS 用于把域名解析到 IP 地址。"
start, end = 0, len(document)
chunk_id = "network.txt:" + str(start) + "-" + str(end)
current = {chunk_id: document[start:end]}
requested_id = chunk_id
valid = requested_id in current and current[requested_id] == document[start:end]
print(
    json.dumps(
        {
            "mode": "DEMO",
            "model_calls": 0,
            "exact_source_location": valid,
            "quote": current[requested_id],
            "question": "DNS 默认端口？",
            "semantic_support": "NOT_MEASURED",
            "lesson": "这段原文真实存在，但没给端口。",
        },
        ensure_ascii=True,
    )
)
