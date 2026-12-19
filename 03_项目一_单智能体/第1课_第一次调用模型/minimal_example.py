"""一条问题、一次真实生成；模型地址由统一配置提供。"""

from lesson01 import BASE_URL, MODEL, LessonError, ask_once

if __name__ == "__main__":
    try:
        question = input("问> ").strip()
        if question:
            print("答> " + ask_once(question, BASE_URL, MODEL, 120, {"http": []}))
    except (LessonError, EOFError, KeyboardInterrupt) as err:
        print("已停止：" + str(err))
