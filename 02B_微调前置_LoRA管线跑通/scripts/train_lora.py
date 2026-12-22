"""LoRA fine-tune Qwen2.5-0.5B-Instruct on 200 fictional work-order instructions.
Assistant-only loss masking. Run: python scripts/train_lora.py [--profile 16gb|8gb]"""
import argparse, csv, json, math, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEM = "你是一个工单整理助手。"

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", choices=["16gb", "8gb"], default="16gb")
    p.add_argument("--model", default=str(ROOT / "model" / "Qwen2.5-0.5B-Instruct"))
    p.add_argument("--output", default=str(ROOT / "outputs"))
    return p.parse_args()

def main():
    args = parse_args()
    import torch
    from torch.utils.data import Dataset
    from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments
    from peft import LoraConfig, get_peft_model

    if not torch.cuda.is_available():
        print("未检测到 CUDA GPU：本模块需要 NVIDIA 显卡（建议 8GB 以上显存）。")
        sys.exit(1)
    use_bf16 = torch.cuda.is_bf16_supported()
    print(f"GPU: {torch.cuda.get_device_name(0)}  BF16支持: {use_bf16}  实际精度: {'bf16' if use_bf16 else 'fp16'}")
    torch.manual_seed(42)
    torch.cuda.reset_peak_memory_stats()

    tok = AutoTokenizer.from_pretrained(args.model)
    rows = json.loads((ROOT / "data" / "train.json").read_text(encoding="utf-8"))

    def encode(row):
        prompt = tok.apply_chat_template(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": row["instruction"]}],
            tokenize=False, add_generation_prompt=True)
        full = prompt + row["output"] + "<|im_end|>"
        p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
        f_ids = tok(full, add_special_tokens=False)["input_ids"]
        if len(f_ids) > 512:
            raise ValueError(f"样本超长({len(f_ids)}>512)，已停止，避免静默截断: {row['instruction'][:40]}")
        labels = [-100] * len(p_ids) + f_ids[len(p_ids):]
        return {"input_ids": f_ids, "labels": labels}

    encoded = [encode(r) for r in rows]

    class DS(Dataset):
        def __len__(self): return len(encoded)
        def __getitem__(self, i): return encoded[i]

    def collate(batch):
        maxlen = max(len(b["input_ids"]) for b in batch)
        pad = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
        input_ids, labels, attn = [], [], []
        for b in batch:
            n = maxlen - len(b["input_ids"])
            input_ids.append(b["input_ids"] + [pad] * n)
            labels.append(b["labels"] + [-100] * n)
            attn.append([1] * len(b["input_ids"]) + [0] * n)
        return {"input_ids": torch.tensor(input_ids), "labels": torch.tensor(labels),
                "attention_mask": torch.tensor(attn)}

    model = AutoModelForCausalLM.from_pretrained(
        args.model, dtype=torch.bfloat16 if use_bf16 else torch.float16, use_kernels=False)
    model.config.use_cache = False
    model.use_kernels = False  # 不依赖 hub kernels/triton，纯 PyTorch 路径
    cfg = LoraConfig(r=8, lora_alpha=16, lora_dropout=0.05, bias="none",
                     target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], task_type="CAUSAL_LM")
    model = get_peft_model(model, cfg)
    model = model.to("cuda")
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    print(f"可训练参数: {trainable:,}")
    before = {n: p.detach().cpu().clone() for n, p in model.named_parameters() if p.requires_grad}

    if args.profile == "16gb":
        bs, accum, grad_ckpt = 4, 2, False
    else:
        bs, accum, grad_ckpt = 1, 8, True
    out = Path(args.output); out.mkdir(parents=True, exist_ok=True)
    targs = TrainingArguments(
        output_dir=str(out / "_trainer_tmp"), per_device_train_batch_size=bs,
        gradient_accumulation_steps=accum, num_train_epochs=3, learning_rate=2e-4,
        lr_scheduler_type="cosine", warmup_steps=4, logging_steps=1, save_strategy="no",
        bf16=use_bf16, fp16=not use_bf16, gradient_checkpointing=grad_ckpt,
        dataloader_num_workers=0, seed=42, report_to=[], use_liger_kernel=False)
    trainer = Trainer(model=model, args=targs, train_dataset=DS(), data_collator=collate)
    result = trainer.train()

    losses = [(h["step"], h["loss"]) for h in trainer.state.log_history if "loss" in h]
    if any(math.isnan(l) or math.isinf(l) for _, l in losses):
        print("判定: FAIL 出现 NaN/Inf loss"); sys.exit(2)
    with open(out / "loss_log.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["step", "loss"]); w.writerows(losses)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.plot([s for s, _ in losses], [l for _, l in losses]); plt.xlabel("step"); plt.ylabel("loss")
    plt.title("LoRA training loss"); plt.savefig(out / "loss_curve.png", dpi=120)

    changed = sum(1 for n, p in model.named_parameters()
                  if p.requires_grad and not torch.equal(before[n], p.detach().cpu()))
    print(f"权重更新检查: {changed}/{len(before)} 个 LoRA 张量发生变化")
    if changed == 0:
        print("判定: FAIL LoRA 权重未更新"); sys.exit(2)

    model.save_pretrained(str(out / "adapter"))
    tok.save_pretrained(str(out / "adapter"))
    peak = torch.cuda.max_memory_allocated() / 1024**3
    first = sum(l for _, l in losses[:10]) / min(10, len(losses))
    last = sum(l for _, l in losses[-10:]) / min(10, len(losses))
    summary = {"profile": args.profile, "steps": len(losses), "trainable_params": trainable,
               "first10_loss": first, "last10_loss": last, "peak_vram_gb": round(peak, 2),
               "precision": "bf16" if use_bf16 else "fp16", "gpu": torch.cuda.get_device_name(0)}
    (out / "train_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    print("训练完成，adapter 已保存到 outputs/adapter")

if __name__ == "__main__":
    main()
