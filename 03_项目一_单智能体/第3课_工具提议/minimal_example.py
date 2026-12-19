"""本课核心片段：两种工具均提供，模型提案与真实执行分离。"""

from lesson03 import Approval, accept_scope, ask, proposed_mismatch
from lesson01 import BASE_URL, MODEL, LessonError
from tools import TOOLS, validate


def example(question):
    group, requested_metric = accept_scope(question)
    # ask 真实用 TOOLS 声明和 auto，不接收规则识别出的指标。
    evidence = {}
    proposed = ask(question, BASE_URL, MODEL, "native", 120, evidence)
    args = validate(proposed["name"], proposed["arguments"])
    if proposed_mismatch(proposed, args, requested_metric, group):
        return None
    once = Approval(proposed["name"], args)
    print(once.preview)
    return once.execute(once.authorize(input("请输入确认，否则取消：")))


if __name__ == "__main__":
    try:
        reading = example(input("输入一个明确的只读统计请求：").strip())
        print(
            "Python 工具结果：" + str(reading)
            if reading is not None
            else "未执行工具。"
        )
    except (LessonError, ValueError, OSError, EOFError, KeyboardInterrupt) as error:
        print("停止；未继续执行：" + str(error))
