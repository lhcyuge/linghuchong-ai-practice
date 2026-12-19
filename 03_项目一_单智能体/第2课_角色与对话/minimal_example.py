"""最小多轮：重新发送有限历史，成功后才记完整轮。"""

from lesson02 import BASE_URL, MODEL, DEFAULT_TURNS, LessonError, chat_request, outgoing

if __name__ == "__main__":
    history = []
    while True:
        try:
            question = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question == "/exit" or not question:
            break
        if question == "/clear":
            history.clear()
            continue
        try:
            reply = chat_request(
                outgoing("tutor", history, question), BASE_URL, MODEL, 120, {}
            )
        except LessonError as error:
            print("历史不变：" + str(error))
            continue
        history = (
            history
            + [
                {"role": "user", "content": question},
                {"role": "assistant", "content": reply},
            ]
        )[-2 * DEFAULT_TURNS :]
        print("助手> " + reply)
