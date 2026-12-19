"""第 2 课的学生启动入口和环境检查。"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FULL = ROOT / "lesson02_retrieval.py"
PIN_FILES = (
    "config.json",
    "tokenizer.json",
    "vocab.txt",
    "1_Pooling/config.json",
    "model.safetensors",
)


def check(args):
    p = argparse.ArgumentParser(
        description="Check keyword resources and optionally inspect a local BGE configuration. No model inference."
    )
    p.add_argument(
        "--model-dir", type=Path, default=os.environ.get("F02_BGE_MODEL_DIR")
    )
    p.add_argument(
        "--python", type=Path, default=os.environ.get("F02_BGE_PYTHON", sys.executable)
    )
    p.add_argument(
        "--index", type=Path, default=ROOT / "local_output" / "kb_index.json"
    )
    p.add_argument("--docs", type=Path, default=ROOT / "documents")
    v = p.parse_args(args)
    stdlib_ready = (
        sys.version_info >= (3, 11)
        and FULL.is_file()
        and (ROOT / "kb_core.py").is_file()
        and v.docs.is_dir()
    )
    o = {
        "python_version": sys.version.split()[0],
        "keyword_code_ready": stdlib_ready,
        "index_present": v.index.is_file(),
        "index_checked_by_search": True,
        "next_step": "If index is missing, build it with lesson 01. Then run search; no model needed for keyword.",
        "bge": {"status": "UNAVAILABLE", "reason": "MODEL_DIRECTORY_NOT_CONFIGURED"},
    }
    if v.model_dir is not None:
        missing = [f for f in PIN_FILES if not (v.model_dir / f).is_file()]
        if missing:
            o["bge"]["reason"] = "MODEL_FILES_MISSING"
            o["bge"]["missing"] = missing
        elif not v.python.is_file():
            o["bge"]["reason"] = "LOCAL_TORCH_PYTHON_MISSING"
        else:
            r = subprocess.run(
                [
                    str(v.python),
                    "-I",
                    "-B",
                    "-c",
                    'import importlib.util; raise SystemExit(0 if importlib.util.find_spec("torch") else 3)',
                ],
                timeout=15,
                check=False,
            )
            o["bge"] = {
                "status": "CONFIG_PRESENT" if r.returncode == 0 else "UNAVAILABLE",
                "reason": "Hash and actual CPU runtime verified during search"
                if r.returncode == 0
                else "TORCH_UNAVAILABLE",
            }
    print(json.dumps(o, ensure_ascii=True, indent=2))
    return 0 if stdlib_ready else 2


def forward(script, args, demo=False):
    proc = subprocess.run(
        [sys.executable, "-B", str(script), *args], capture_output=True, text=True
    )
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    try:
        output = json.loads(proc.stdout)
    except ValueError:
        sys.stdout.write(proc.stdout)
        return proc.returncode
    if demo:
        output.update(mode="DEMO", model_calls=0, counted_as_real_full_run=False)
    elif output.get("status") != "OK":
        output["mode"] = "UNAVAILABLE"
    elif output.get("backend") == "bge":
        output["mode"] = "LOCAL_EMBEDDING"
    elif output.get("backend") == "keyword":
        output["mode"] = "KEYWORD_RETRIEVAL"
    else:
        output["operation"] = "SOURCE_LOOKUP"
    print(json.dumps(output, ensure_ascii=True, indent=2))
    return proc.returncode


def main(argv):
    if not argv or argv[0] == "check":
        return check(argv[1:])
    if argv[0] == "demo":
        if len(argv) != 1:
            print("demo takes no arguments", file=sys.stderr)
            return 2
        return forward(HERE / "minimal_example.py", [], demo=True)
    return forward(FULL, argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
