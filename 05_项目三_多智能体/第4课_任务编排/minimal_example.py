"""第 4 课完整编排。最小例同样消耗账号额度。"""

from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from student_entry import main
    except ImportError:
        print("缺少课程入口，请检查课包是否完整。")
        raise SystemExit(2) from None
    sys.argv[1:1] = ["4", "minimal"]
    raise SystemExit(main())
