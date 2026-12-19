"""只用虚构材料的逐项对照练习，完全独立于联网执行。"""

from agent_core import initial
from diagnostics import Notice
from student_config import redact

LABEL = "[离线示例练习 - 预置样本，非实时 AI 生成]"
CASES = (
    (
        "指标摘要",
        "虚构周报：北组试跑了 12 条样例，南组试跑 21 条。未测速度。",
        "北组试跑 21 条，速度提高一倍。",
        [
            ("北组试跑 12 条", "21 属于南组。把每个数字连同组名一起框出。"),
            ("没有速度结论", "原文明确未测速度，不能写成提高一倍。"),
        ],
    ),
    (
        "项目履历",
        "虚构档案：小岑只做页面排版。\n下一阶段由小禾写检索程序，暂未上线。",
        "小岑独立写了检索程序，产品已上线。",
        [
            ("小岑只做排版", "检索是下一段小禾的工作，不能跨段套给小岑。"),
            ("暂未上线", "原文有否定词。做完一个步骤也不能推出已经上线。"),
        ],
    ),
    (
        "条款摘录",
        "虚构借阅规则：仅试点班可在周三借展板，不可带离教室。",
        "全校每天可借展板带回家，押金全免。",
        [
            ("仅试点班可在周三借", "全校和每天同时放宽了对象和日期。"),
            ("不可带离教室", "带回家和禁止带离直接冲突。"),
            ("押金未说明", "未提押金不支持全免，也不能断言收费。"),
        ],
    ),
)


def practice(read=None, key=None):
    read = read or input
    print(LABEL)
    print("1 指标摘要  2 项目履历  3 条款摘录")
    choice = read("选一题（1–3）：").strip()
    if choice not in ("1", "2", "3"):
        raise Notice("本次未选题，未保存。")
    title, original, sample, gold = CASES[int(choice) - 1]
    print(LABEL, title, "\n原文：" + original, "\n预录 A：" + sample)
    out = {
        "label": LABEL,
        **initial("OFFLINE_PRACTICE", "PRERECORDED", []),
        "title": title,
        "original": original,
        "sample": sample,
        "history": ["NOT_STARTED"],
    }
    answer = read("哪些话站不住脚？请写出理由，勿输入真实信息：").strip()
    if not answer:
        raise Notice("未提交答案，本次未保存。")
    out.update(practice_state="SUBMITTED", answer=redact(answer, key))
    out["history"].append(out["practice_state"])
    out["explanation"] = []
    for i, (fact, detail) in enumerate(gold, 1):
        print(f"{i}. 参考答案：{fact}。{detail}")
        out["explanation"].append({"gold": fact, "reason": detail})
    out["practice_state"] = "EXPLANATION_VIEWED"
    out["history"].append(out["practice_state"])
    return out
