"""第一课：将本地 UTF-8 TXT/Markdown 转成可定位、能检索的知识片段。"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kb_core import (
    DEFAULT_DOCS,
    DEFAULT_INDEX,
    DEFAULT_SIZE,
    build,
    doc_files,
    keyword,
    load_index,
    lookup,
    read_doc,
    save_index,
    validate_sources,
)


def display(chunk):
    print(
        f"{chunk['chunk_id']} | {chunk['document']} "
        f"字符 [{chunk['start']},{chunk['end']}) 行 {chunk['start_line']}–{chunk['end_line']}"
    )
    print(chunk["text"].rstrip("\r\n"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "show", "build", "search", "lookup", "demo"):
        p = subs.add_parser(name)
        p.add_argument("--docs", type=Path, default=DEFAULT_DOCS)
        p.add_argument("--index", type=Path, default=DEFAULT_INDEX)
        if name == "show":
            p.add_argument("--document")
        elif name == "build":
            p.add_argument("--size", type=int, default=DEFAULT_SIZE)
        elif name == "search":
            p.add_argument("query")
            p.add_argument("--top-k", type=int, default=3)
            p.add_argument("--json", action="store_true")
        elif name == "lookup":
            p.add_argument("chunk_id")
            p.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "demo":
            print("[DEMO] 预设展示，不生成索引、不执行检索；真实算法请用 search。")
            print("示意：示例.txt:0-4 → UTF-8 原文字符 [0,4) → 「示例知识」")
            return 0
        if args.command in ("check", "show"):
            paths = doc_files(args.docs)
            if args.command == "show" and args.document:
                paths = [p for p in paths if p.name == args.document]
                if not paths:
                    raise ValueError("未找到指定文档。")
            for p in paths:
                content, sha = read_doc(p)
                print(f"{p.name}: {len(content)} 字符；SHA-256 {sha}")
                if args.command == "show":
                    print(content)
            print(
                "CHECK_OK Python " + sys.version.split()[0]
                if paths
                else "EMPTY_KNOWLEDGE_BASE：没有 TXT/Markdown。"
            )
        elif args.command == "build":
            index = build(args.docs, args.size)
            save_index(index, args.index, args.docs)
            print(
                f"INDEX_BUILT 文档={len(index['documents'])} 片段={len(index['chunks'])} 窗长={args.size}"
            )
            if not index["chunks"]:
                print("EMPTY_KNOWLEDGE_BASE：索引中没有可检索片段。")
        else:
            index = load_index(args.index)
            validate_sources(index, args.docs)
            if args.command == "lookup":
                result = lookup(index, args.chunk_id, args.docs)
                print(
                    json.dumps(result, ensure_ascii=False)
                    if args.json
                    else "原文回查通过。"
                )
                if not args.json:
                    display(result)
            else:
                hits = keyword(args.query, index["chunks"], args.top_k)
                status = (
                    "EMPTY_KNOWLEDGE_BASE"
                    if not index["chunks"]
                    else "OK"
                    if hits
                    else "NO_KEYWORD_MATCH"
                )
                if args.json:
                    print(
                        json.dumps(
                            {
                                "mode": "KEYWORD_RETRIEVAL",
                                "status": status,
                                "hits": hits,
                            },
                            ensure_ascii=False,
                        )
                    )
                else:
                    print("[KEYWORD_RETRIEVAL] " + status)
                    for item in hits:
                        print("关键词重合分：" + str(item["score"]))
                        display(item["chunk"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        print("UNAVAILABLE：" + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
