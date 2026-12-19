"""最小可运行例子：原文→索引→关键词→原文核对。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kb_core import build, keyword, lookup

if __name__ == "__main__":
    index = build()
    for row in keyword("DNS 域名解析", index["chunks"], 1):
        hit = lookup(index, row["chunk"]["chunk_id"])
        print("KEYWORD_RETRIEVAL：", row["score"], hit["chunk_id"])
        print(hit["text"])
