"""Verify downloaded model files against SHA256 manifest (model_manifest.json)."""
import hashlib, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent

def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    manifest = json.loads((ROOT / "scripts" / "model_manifest.json").read_text(encoding="utf-8"))
    model_dir = ROOT / "model" / "Qwen2.5-0.5B-Instruct"
    ok = True
    for name, info in manifest["files"].items():
        p = model_dir / name
        if not p.exists():
            print(f"缺失: {name}"); ok = False; continue
        actual = sha256(p)
        match = actual == info["sha256"]
        print(f"{'OK ' if match else '不一致'} {name} {p.stat().st_size} bytes")
        ok = ok and match
    print("全部一致" if ok else "有文件缺失或不一致，请按模块说明重新下载")
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
