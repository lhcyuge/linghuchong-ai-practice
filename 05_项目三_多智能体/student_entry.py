"""项目三自主学习入口。所有课程在当前进程内分派。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
try:
    import student_config as cfg
    from diagnostics import Failure, Notice
    import agent_core as core
    from local_http import send, strict
    from workflow_transport import Run
    from usage_guard import confirm
    import practice
    import review_workflow as review
except (ImportError, OSError, SyntaxError):
    print("课程文件或 Python 组件缺失、损坏，请检查完整目录和解释器。")
    raise SystemExit(2) from None

LESSONS = {
    "1": ("第1课_角色设计", "lesson01.py"),
    "2": ("第2课_协作交接", "main.py"),
    "3": ("第3课_人工审核", "lesson03.py"),
    "4": ("第4课_任务编排", "lesson04.py"),
}
HELP = """双击 run.bat 按提示开始。也可在课包目录运行 run.bat 后接下列命令。
setup 填写或更换 Key    check 检查课包    check --live 在线验证（消耗额度）
status 查看配置    reset-key 删除本机凭据    offline 离线答题
1 compare [--case RAG|SQL|POD|CACHE 或 --file 文本文件] [--json]
2 ask [--case 样例文件] [--mode handoff|b-only]，也可直接用 2 handoff 或 2 b-only
3 或 4 后接 run [--file 原文]、controlled --file 受控样例
3 或 4 后接 human 模型记录 --decision F1=accept --decision S1=edit --edit "S1=修改内容"
各课支持 minimal、demo、check 和 offline。第二课 minimal 为演示，其余 minimal 消耗额度。
用 --out local_output/新名字.json 另存练习。人工审核、离线、演示和本地检查不消耗额度。"""


def hint(*parts):
    # 费用、用量与提示走标准错误，保留可单独重定向的 JSON 结果。
    print(*parts, file=sys.stderr, flush=True)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Notice("命令或参数不正确，请执行 run.bat help 查看示例。")


def arguments(argv):
    p = Parser(add_help=False, allow_abbrev=False)
    lesson = int(argv.pop(0)) if argv and argv[0] in LESSONS else None
    cmd = argv.pop(0) if argv else "help"
    if cmd == "check":
        p.add_argument("--live", action="store_true")
    elif cmd == "offline":
        p.add_argument("--out", type=Path)
    elif lesson is None:
        if cmd not in ("setup", "status", "reset-key"):
            p.error("")
    elif cmd in ("demo", "minimal"):
        pass
    elif lesson == 1 and cmd == "compare":
        group = p.add_mutually_exclusive_group()
        group.add_argument("--case", default="RAG")
        group.add_argument("--file", type=Path)
        p.add_argument("--json", action="store_true")
        p.add_argument("--out", type=Path)
    elif lesson == 2 and cmd in ("ask", "run", "handoff", "b-only"):
        p.add_argument(
            "--case",
            "--file",
            type=Path,
            default=ROOT / LESSONS["2"][0] / "fixtures/E01.json",
        )
        if cmd in ("ask", "run"):
            p.add_argument("--mode", choices=("handoff", "b-only"), default="handoff")
        else:
            p.set_defaults(mode=cmd)
        p.add_argument("--out", type=Path)
    elif lesson in (3, 4) and cmd in ("human", "run", "controlled"):
        p.add_argument("--out", type=Path)
        if cmd == "human":
            p.add_argument("source", type=Path)
            p.add_argument("--decision", action="append", default=[])
            p.add_argument("--edit", action="append", default=[])
        else:
            p.add_argument("--file", type=Path, required=cmd == "controlled")
    else:
        p.error("")
    return p.parse_args(
        argv, namespace=argparse.Namespace(lesson=lesson, cmd=cmd, out=None)
    )


def package_check():
    files = [
        "student_entry.py",
        "student_config.py",
        "local_http.py",
        "workflow_transport.py",
        "usage_guard.py",
        "diagnostics.py",
        "practice.py",
        "agent_core.py",
        "review_workflow.py",
        "run.bat",
        "第1课_角色设计/cases.json",
        "examples/lightweight_review.txt",
    ]
    for folder, entry in LESSONS.values():
        files.extend(
            f"{folder}/{name}" for name in (entry, "minimal_example.py", "学生教程.md")
        )
    files.extend(f"第2课_协作交接/fixtures/E0{i}.json" for i in range(1, 5))
    if any(not (ROOT / path).is_file() for path in files):
        raise Notice("课包不完整，请核对课程文件和样例。")
    print("PACKAGE_OK 课包文件齐全。")


class Session:
    def __init__(self, directory, transport, env_key, ask=confirm):
        self.directory, self.transport, self.ask = directory, transport, ask
        self.env = env_key
        self.key = self.stamp = self.version = None
        self.notified = False
        if self.env is not None:
            hint(
                "F03_API_KEY 环境变量已接管，本次不读取本机 Key，环境变量不会保存到文件。"
            )

    def inform(self):
        if not self.notified:
            hint(cfg.FEES)
            self.notified = True

    def load(self):
        cfg.permitted_destination()
        if self.key is None:
            if self.env is not None:
                self.key = cfg.preflight(self.env)
            else:
                self.version = cfg.credential_version(self.directory)
                self.key, self.stamp = cfg.load_key(self.directory)
        return self.key

    def show(self):
        print(f"阿里云百炼北京 https://{cfg.HOST}{cfg.CHAT}\n档案版 {cfg.PROFILE_ID}")
        if self.load():
            print(
                "KEY_CONFIGURED",
                cfg.mask(self.key),
                "上次验证（世界时）",
                self.stamp or "本会话尚未验证",
            )
        else:
            print("还没有可用的本机 Key。请运行 setup 或先做离线练习。")

    def verify(self, candidate, save=False):
        self.inform()
        cfg.permitted_destination()
        expected = cfg.credential_version(self.directory) if save else self.version
        if len(candidate) < 12 or len(candidate) > 256:
            hint("Key 长度看起来不常见，请核对复制是否完整。长度不能证明有效。")
        hint("正在验证，将发 1 次小额请求。明确限流或确定未发时可能增加尝试。")
        Run(
            0, candidate, self.directory, transport=self.transport, ask=self.ask
        ).probe()
        self.key, self.stamp = candidate, cfg.now_utc()
        hint("LIVE_VALIDATED 本次验证通过，不能保证余额够用完整课。")
        if self.env is None and (save or expected is not None):
            if cfg.save_key(self.directory, candidate, self.stamp, expected=expected):
                self.version = cfg.credential_version(self.directory)
                print("已用当前 Windows 用户加密保存。")
            else:
                self.version = None
                print(
                    "系统保护存储不可用或其他窗口已改动配置，仅本次会话内存使用，不落盘。原有配置未改动。"
                )
                return False
        return True

    def setup(self):
        self.inform()
        if self.env is not None:
            if not self.stamp:
                self.verify(self.load())
            print("如需更换本机 Key，请先删除环境变量并重新打开窗口。")
            return True
        candidate = cfg.hidden_key()
        if not candidate:
            offline(self)
            return None
        print("收到", cfg.mask(candidate))
        return self.verify(candidate, save=True)

    def online(self, lesson):
        self.inform()
        if not self.load():
            raise Notice("缺少 Key。请先运行 setup，或用 offline 离线练习。")
        if not self.stamp:
            self.verify(self.key)
        return Run(
            lesson, self.key, self.directory, transport=self.transport, ask=self.ask
        )

    def reset(self):
        cfg.remove_key(self.directory)
        if self.env is None:
            self.key = self.stamp = self.version = None
        print("本机凭据已删除或原本不存在。日用量保留。")
        print(
            "F03_API_KEY 仍生效，请单独删除并重开窗口。"
            if self.env is not None
            else "当前未设置 F03_API_KEY。"
        )
        print("本机删除不会让平台 Key 失效。疑泄请立即到控制台作废原 Key。")


def output_target(path):
    target = path.resolve()
    if not target.is_relative_to(ROOT) or target.suffix != ".json" or path.is_symlink():
        raise Notice("请在课包目录内选择一个新的 .json 文件。")
    if target.exists():
        raise Notice("输出文件已存在，不能覆盖，请换一个新文件名。")
    return target


def preflight_output(path):
    try:
        target = output_target(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent) as probe:
            probe.write(b"1")
    except OSError:
        raise Notice(
            "无法在这里保存文件，请换到课包内可写的位置。本次未发送请求，未消耗额度。"
        ) from None


def write_new(path, record, key=None):
    target = output_target(path)
    content = json.dumps(
        cfg.redact(record, key), ensure_ascii=False, indent=2, allow_nan=False
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as f:
        f.write(content + "\n")


def auto_path(name):
    return ROOT / "local_output" / f"{name}_{uuid.uuid4().hex[:10]}.json"


def disclose():
    hint(
        "保存提醒：local_output/ 或指定文件会保留原文、产出或人工记录。请只用虚构资料。"
    )


def offline(session, path=None):
    record = practice.practice(key=session.key or session.env)
    disclose()
    target = path or auto_path("practice")
    write_new(target, record, session.key or session.env)
    print(
        practice.LABEL,
        "已另存练习单",
        cfg.redact(str(target.resolve().relative_to(ROOT)), session.key or session.env),
    )


def read_text(path):
    return path.read_bytes().decode("utf-8-sig")


def material(args):
    upstream = case_id = None
    if args.lesson == 1:
        if args.file:
            original = read_text(args.file)
        else:
            cases = strict(read_text(ROOT / LESSONS["1"][0] / "cases.json"))
            original = cases[args.case]
            case_id = args.case
    elif args.lesson == 2:
        case = strict(read_text(args.case))
        if (
            not isinstance(case, dict)
            or set(case) != {"id", "original"}
            or not isinstance(case["id"], str)
        ):
            raise Notice("第二课样例只能有编号 id 和原文 original。")
        original, case_id = case["original"], case["id"]
    elif args.cmd == "controlled":
        case = review.controlled_case(read_text(args.file))
        original, upstream, case_id = case["original"], case["upstream"], case["id"]
        review.injected(core.bounded(original, 1500), upstream)
    else:
        original = read_text(args.file or review.DEFAULT)
    return core.bounded(original, 1200 if args.lesson == 2 else 1500), upstream, case_id


def print_record(record, compact=False):
    if compact:
        print("原文", record["original"])
        for role, item in record["accepted_results"].items():
            print(role, item["raw"])
        if record["human_state"] == "HUMAN_REVIEW_PENDING":
            print("两步生成完成，仍需逐项核对原文。")
        elif record["workflow_state"] == "WORKFLOW_COMPLETE":
            print("生成完成。请检查内容是否和原文一致。")
        else:
            print("练习尚未完成。请看下面的原因和处理建议。")
        print(record["workflow_state"], record["human_state"])
        if "message" in record:
            print(record["message"])
    else:
        print(json.dumps(record, ensure_ascii=False, indent=2))


def save_and_print(result, path, key, compact=False):
    if path:
        try:
            write_new(path, result, key)
        except (OSError, Notice):
            print_record(cfg.redact(result, key), compact)
            sys.stdout.flush()
            hint("保存失败。请先复制上面的结果，再检查文件名、写入权限和磁盘空间。")
            return 2
    print_record(cfg.redact(result, key), compact)
    return 0


def human_command(args, session):
    key = session.key or session.env
    data = args.source.read_bytes()
    source = strict(data.decode("utf-8-sig"))
    actions, edits = (
        review.parse_assignments(args.decision),
        review.parse_assignments(args.edit),
    )
    if not actions:
        if edits:
            raise Notice("修改文字须同时指定相应的人工决定。")
        review.eligible(source)
        print_record(cfg.redact(source, key), True)
        actions, edits = decisions()
    result = review.human(source, actions, edits)
    result["source_sha256"] = hashlib.sha256(data).hexdigest()
    return save_and_print(result, args.out, key)


def decisions():
    actions, edits = {}, {}
    options = {"1": "accept", "2": "reject", "3": "edit", "4": "defer"}
    for ident in review.IDS:
        choice = input(f"{ident} 请选择 1 接受、2 驳回、3 修改、4 暂缓：").strip()
        if choice not in options:
            raise Notice("本次未完成选择，请从原记录重新人审。")
        actions[ident] = options[choice]
        if choice == "3":
            edits[ident] = input("输入修改后的虚构内容（最多 240 个字符）：")
    return actions, edits


def dispatch(args, session, interactive=False):
    if args.out:
        preflight_output(args.out)
    if args.cmd == "offline":
        offline(session, args.out)
        return 0
    if args.cmd == "demo" or (args.lesson == 2 and args.cmd == "minimal"):
        demo = core.initial("DEMO", "SIMULATION", [])
        demo["说明"] = "[DEMO] 预设流程，0 次模型调用。"
        demo["示例"] = {
            1: "A 和 B 各读同一份原文，互不传话。",
            2: "原文：只校对两份资料。A：写作职责未知。B 收到原文和 A 原话，核对职责。",
            3: "先查事实和建议的原文依据，再由人接受、驳回、修改或暂缓。",
            4: "核验 A → 交给 B → 核验 B → 人工判断。任何一步失败都要停。",
        }[args.lesson]
        print_record(demo)
        return 0
    if args.cmd == "minimal":
        args = arguments([str(args.lesson), "compare" if args.lesson == 1 else "run"])
    if args.out:
        disclose()
    if args.cmd == "human":
        return human_command(args, session)
    original, upstream, case_id = material(args)
    if any(text and cfg.redact(text) != text for text in (original, upstream)):
        raise Notice("材料中疑似有 Key，已停止。请删除密钥后再练习。")
    core.sensitive(original, upstream, ask=session.ask)
    run = session.online(args.lesson)
    if args.lesson in (1, 2):
        mode = "compare" if args.lesson == 1 else args.mode
        result = core.text_flow(run, original, mode, approved=True)
    else:
        result = review.workflow(original, run=run, upstream=upstream, approved=True)
    if case_id is not None:
        result["case_id"] = cfg.redact(case_id, session.key)
    compact = interactive or (args.lesson == 1 and not args.json)
    if save_and_print(result, args.out, session.key, compact):
        return 2
    if args.lesson == 4:
        hint(
            "编排记录",
            " → ".join(result["states"]),
            "实际请求",
            result["physical_post_attempts"],
        )
    if result["workflow_state"] != "WORKFLOW_COMPLETE":
        return 2
    if interactive and args.lesson == 3 and session.ask("现在逐项人工审核吗？"):
        args = arguments(
            ["3", "human", str(args.out), "--out", str(auto_path("human"))]
        )
        if human_command(args, session):
            return 2
        print("人工记录已另存", args.out.relative_to(ROOT))
    return 0


def fallback(session):
    if session.ask("可以先做离线练习。现在进入吗？"):
        offline(session)
        return 0
    return 2


def menu(session):
    while True:
        print(
            "\n1 角色对照  2 交接  3 人机复核  4 完整编排  5 换 Key  6 在线重验  7 删本机 Key  8 离线  0 退出"
        )
        choice = input("请选择：").strip()
        try:
            if choice in ("0", ""):
                return 0
            if choice in LESSONS:
                action = {"1": "compare", "2": "handoff", "3": "run", "4": "run"}[
                    choice
                ]
                args = arguments([choice, action])
                if choice in ("3", "4"):
                    args.out = auto_path("lesson" + choice)
                    print("本次文件", args.out.relative_to(ROOT))
                if dispatch(args, session, True):
                    fallback(session)
            elif choice == "5":
                session.setup()
            elif choice == "6":
                if session.load():
                    session.verify(session.key)
                else:
                    print("请先配置 Key。")
            elif choice == "7":
                session.reset()
            elif choice == "8":
                offline(session)
            else:
                print("请按菜单选择。")
        except Failure as exc:
            print(exc)
            fallback(session)
        except cfg.HiddenInputUnavailable:
            raise
        except Notice as exc:
            print(exc)


def start(session):
    try:
        configured = session.load()
    except Notice as exc:
        print(exc)
        if session.env is not None:
            return fallback(session)
        configured = False
    try:
        if not configured:
            if session.setup() is None:
                if sys.stdin.isatty():
                    input("按回车结束本次练习。")
                return 0
        elif session.env is not None:
            session.verify(session.key)
        session.show()
    except Failure as exc:
        print(exc)
        return fallback(session)
    return menu(session)


def local_env_info(argv):
    """启动器已剔除变量值，只通知存在接管。此路径不读取本地凭据。"""
    try:
        a = arguments(argv)
        if a.cmd == "check" and not a.live:
            package_check()
        elif a.cmd == "reset-key":
            cfg.remove_key(cfg.data_dir())
            print(
                "已删除本机凭据或原本不存在，日用量保留。环境变量仍生效，须另删。疑泄请到控制台作废。"
            )
            return 0
        elif a.cmd != "status":
            raise Notice("请用 help 查看命令。")
        print(f"阿里云百炼北京 https://{cfg.HOST}{cfg.CHAT}\n档案版 {cfg.PROFILE_ID}")
        print("环境变量值已隔离，本地命令不核验。首次联网时验证。")
        return 0
    except Notice as exc:
        print(exc)
    except OSError:
        print("无法访问本机文件，请核对权限。")
    return 2


def main(argv=None, *, transport=send, directory=None, ask=confirm):
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        env = (
            os.environ.pop("F03_API_KEY", None)
            if argv is None
            else os.environ.get("F03_API_KEY")
        )
        session = Session(directory or cfg.data_dir(), transport, env, ask)
        if not args:
            return start(session)
        if any(x in ("help", "-h", "--help") for x in args) or (
            len(args) == 1 and args[0] in LESSONS
        ):
            print(HELP)
            return 0
        a = arguments(args)
        if a.cmd == "check":
            package_check()
            session.show()
            if a.live:
                if not session.key:
                    raise Notice("请先用 setup 配置 Key。")
                session.verify(session.key)
        elif a.cmd == "status":
            session.show()
        elif a.cmd == "reset-key":
            session.reset()
        elif a.cmd == "setup":
            if session.setup() is False:
                return menu(session)
        else:
            return dispatch(a, session)
        return 0
    except Notice as exc:
        print(exc)
    except (KeyboardInterrupt, EOFError):
        print("已停止。若正在联网，请先查控制台用量。")
    except (FileNotFoundError, ImportError):
        print("找不到课程文件或样例。请核对路径和课包是否完整。")
    except FileExistsError:
        print("文件已存在，请换新名字，原文件未覆盖。")
    except OSError:
        print("本机文件读写未完成。请检查路径、可写权限和磁盘空间。")
    except (
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
        RecursionError,
    ):
        print("资料、编号或记录格式不正确，请对照本课样例和 UTF-8 编码。")
    except Exception:
        print(Failure("UNKNOWN"))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
