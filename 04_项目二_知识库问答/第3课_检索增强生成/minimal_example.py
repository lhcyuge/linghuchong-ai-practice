"""最小 RAG：真实关键词、准确原文、已有 F01 模型服务。"""

import argparse
from lesson03 import DOCS, ask, make_index, render

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-url")
    args = p.parse_args()
    output = ask(
        "星鹭实验室办理设备预约手续的开始时间是什么？",
        mode="rag",
        docs=DOCS,
        index=make_index(DOCS, "sentence"),
        base_url=args.base_url,
    )
    render(output)
    raise SystemExit(0 if output["status"] == "OK" else 2)
