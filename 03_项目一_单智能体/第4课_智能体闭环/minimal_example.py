"""单轮最小真闭环。先启动本机模型；每轮至多两次推理、一次确认执行。"""

from types import SimpleNamespace
from lesson04 import (
    BASE_URL,
    MODEL,
    Session,
    LessonError,
    accept_scope,
    base_port,
    check_model,
    post,
    first,
    execute_once,
    final_response,
    check_answer,
    compact,
)


def main():
    args = SimpleNamespace(fixture="A", base_url=BASE_URL, model=MODEL, timeout=120)
    record = {"http": [], "model_posts": 0, "executions": 0}
    try:
        question = input("明确统计需求，例如「计算A组平均分」：").strip()
        group, metric = accept_scope(question)  # 本地范围限制，不进模型输入。
        messages = Session().messages() + [{"role": "user", "content": question}]
        check_model(base_port(BASE_URL), MODEL, args.timeout, record)
        proposal = post(messages, False, args, record)  # 真实请求 1：工具提议
        plan, assistant = first(proposal, group, metric, record)  # 白名单与范围校验
        print("只读工具提议：" + compact(plan))
        record["confirmed"] = input("输入「确认」执行：").strip() == "确认"
        if not record["confirmed"]:
            print("取消；未执行工具。")
            return
        result = execute_once(plan["name"], plan["arguments"], "A", record)
        print("Python 工具真实结果：" + compact(result))
        tool = {"role": "tool", "tool_call_id": plan["id"], "content": compact(result)}
        response = post(
            messages + [assistant, tool], True, args, record
        )  # 真实请求 2：工具反馈
        answer = final_response(response, record)
        print("模型原始回答：" + answer)
        print(
            "一致性："
            + (
                "通过"
                if check_answer(answer, plan["name"], result)
                else "不符或格式超界；保留 Python 结果"
            )
        )
    except (LessonError, ValueError, OSError, EOFError, KeyboardInterrupt) as exc:
        print("已停止；不会重试或重算：" + str(exc))


if __name__ == "__main__":
    main()
