"""第二课最小例子：真关键词计算＋手写向量余弦；不调用 BGE。"""

import json
import math
import re

texts = {
    "network": "DNS 用于把域名解析到 IP 地址。",
    "python": "Python 列表可以增删元素。",
}
question = "DNS 默认端口是多少？"


def terms(text):
    return set(re.findall(r"[A-Za-z0-9]+|[\u3400-\u9fff]", text.lower()))


# 关键词：计算共享词，再从高分到低分取 Top-1。
wanted = terms(question)
scores = [(key, len(wanted & terms(text))) for key, text in texts.items()]
ranked = sorted((item for item in scores if item[1]), key=lambda item: -item[1])
assert ranked == [("network", 1)]

# 向量：这些数字由教学材料手写，并不是文本经过 BGE 得到的。
qv, vectors = (1, 0), {"network": (3, 1), "python": (0, 1)}


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))


vector_top_k = sorted(
    ((key, cosine(qv, v)) for key, v in vectors.items()), key=lambda item: -item[1]
)[:1]
assert vector_top_k[0][0] == "network"
print(
    json.dumps(
        {
            "status": "OK",
            "query": question,
            "keyword_top_k": ranked[:1],
            "manual_vector_top_k": vector_top_k,
            "embedding_model_used": False,
            "candidate_text": texts["network"],
            "warning": "有候选不等于有答案：该原文没有端口。",
        },
        ensure_ascii=True,
    )
)
