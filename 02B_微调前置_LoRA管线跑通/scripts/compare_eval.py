"""Load base model + LoRA adapter in a fresh process, compare 10 eval questions.
Greedy decoding. Writes outputs/eval_compare_table.md"""
import argparse, json
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
SYSTEM = "你是一个工单整理助手。"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(ROOT / "model" / "Qwen2.5-0.5B-Instruct"))
    ap.add_argument("--adapter", default=str(ROOT / "outputs" / "adapter"))
    args = ap.parse_args()
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from peft import PeftModel
    tok = AutoTokenizer.from_pretrained(args.model)
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    base = AutoModelForCausalLM.from_pretrained(args.model, dtype=dtype, device_map="cuda", use_kernels=False)
    model = PeftModel.from_pretrained(base, args.adapter)
    for m in model.modules():
        if hasattr(m, "use_kernels"):
            m.use_kernels = False
    model.eval()
    questions = json.loads((ROOT / "data" / "eval_10q.json").read_text(encoding="utf-8"))

    def ask(q):
        text = tok.apply_chat_template(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}],
            tokenize=False, add_generation_prompt=True)
        ids = tok(text, return_tensors="pt").to("cuda")
        with torch.no_grad():
            out = model.generate(**ids, max_new_tokens=160, do_sample=False,
                                 pad_token_id=tok.eos_token_id)
        return tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True).strip()

    lines = ["# 微调前后对照表（10 题，贪心解码）", "",
             "判定只看格式与内容是否对齐期望，不承诺变好；如实记录。", ""]
    for i, q in enumerate(questions, 1):
        with model.disable_adapter():
            before = ask(q["instruction"])
        after = ask(q["instruction"])
        lines += [f"## {i}. [{q['type']}] {q['instruction']}", "", f"期望：{q['expect']}", "",
                  "微调前：", "", "```", before, "```", "", "微调后：", "", "```", after, "```", ""]
        print(f"[{i}/10] {q['type']} done")
    out_path = ROOT / "outputs" / "eval_compare_table.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"对照表已写入 {out_path}")

if __name__ == "__main__":
    main()
