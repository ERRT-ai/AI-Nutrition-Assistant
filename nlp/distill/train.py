"""Supervised LoRA fine-tuning from reviewed JSONL teacher answers."""

import argparse
import hashlib
import json
import os
from pathlib import Path

import torch
from datasets import Dataset
from peft import LoraConfig
from transformers import AutoModelForCausalLM, AutoTokenizer, set_seed
from trl import SFTConfig, SFTTrainer

from chatbot_agent import ChatAnswer, prompt_messages, validate_answer
from distill.io import read_rows
from intent_router import RoutePlan, RouterInput, canonical_plan, routing_messages, validate_plan


def training_rows(rows: list[dict], tokenizer, max_length: int, task: str) -> Dataset:
    samples = []
    for row in rows:
        authored_route = task == "router" and row.get("label_source") == "authored_reference"
        if not authored_route and row.get("reviewed") is not True:
            raise ValueError(f"Human review is required for {row['id']}.")
        if task == "router":
            context = RouterInput.model_validate(row["context"])
            plan = RoutePlan.model_validate(row["answer"])
            validate_plan(context, plan)
            prompt = routing_messages(context)
            output = json.dumps(canonical_plan(plan), ensure_ascii=False, separators=(",", ":"))
        else:
            context = row["context"]
            answer = ChatAnswer.model_validate(row["answer"])
            error = validate_answer(answer, context)
            if error:
                raise ValueError(f"{row['id']}: {error}")
            prompt = prompt_messages(context)
            output = answer.model_dump_json()
        completion = [{"role": "assistant", "content": output}]
        token_ids = tokenizer.apply_chat_template(prompt + completion, tokenize=True)
        if len(token_ids) > max_length:
            raise ValueError(f"{row['id']} exceeds max_length: {len(token_ids)} > {max_length}")
        samples.append({"prompt": prompt, "completion": completion})
    return Dataset.from_list(samples)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=["answer", "router"], default="answer")
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--model", required=True, help="Local pretrained model directory or Hugging Face ID")
    parser.add_argument("--revision", help="Pinned model commit for a remote model")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--epochs", type=float, default=2)
    parser.add_argument("--learning-rate", type=float, default=1e-4)
    parser.add_argument("--max-length", type=int, default=1024)
    parser.add_argument("--gradient-accumulation", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cpu", action="store_true")
    parser.add_argument("--max-steps", type=int, default=-1)
    args = parser.parse_args()
    if not Path(args.model).is_dir() and not args.revision:
        parser.error("A remote model requires --revision. A local snapshot is also supported.")
    if args.output.exists():
        parser.error("--output must be a new directory")
    if not args.cpu and not torch.cuda.is_available():
        parser.error("CUDA is unavailable. Use --cpu for a small smoke run.")

    rows = read_rows(args.data)
    if {row["split"] for row in rows} != {"train", "validation"}:
        parser.error("The reviewed file must contain train and validation rows only.")
    train = [row for row in rows if row["split"] == "train"]
    validation = [row for row in rows if row["split"] == "validation"]
    if len({row["id"] for row in rows}) != len(rows):
        parser.error("Duplicate case IDs")
    if {row["group_id"] for row in train} & {row["group_id"] for row in validation}:
        parser.error("Train and validation groups overlap.")

    os.environ.setdefault("HF_DATASETS_DISABLE_PROGRESS_BARS", "1")
    set_seed(args.seed)
    tokenizer = AutoTokenizer.from_pretrained(args.model, revision=args.revision)
    train_dataset = training_rows(train, tokenizer, args.max_length, args.task)
    eval_dataset = training_rows(validation, tokenizer, args.max_length, args.task)
    bf16 = not args.cpu and torch.cuda.is_bf16_supported(including_emulation=False)
    dtype = torch.bfloat16 if bf16 else torch.float32 if args.cpu else torch.float16
    model = AutoModelForCausalLM.from_pretrained(args.model, revision=args.revision, dtype=dtype)
    adapter = LoraConfig(
        task_type="CAUSAL_LM", r=8, lora_alpha=16, lora_dropout=0.05,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], bias="none",
    )
    config = SFTConfig(
        output_dir=str(args.output), use_cpu=args.cpu,
        bf16=bf16, fp16=dtype == torch.float16,
        num_train_epochs=args.epochs, max_steps=args.max_steps,
        learning_rate=args.learning_rate, per_device_train_batch_size=1,
        per_device_eval_batch_size=1, gradient_accumulation_steps=args.gradient_accumulation,
        max_length=args.max_length, completion_only_loss=True,
        eval_strategy="epoch", save_strategy="epoch", load_best_model_at_end=True,
        metric_for_best_model="eval_loss", greater_is_better=False, save_total_limit=2,
        logging_steps=1, report_to="none", seed=args.seed,
    )
    trainer = SFTTrainer(
        model=model, args=config, peft_config=adapter, processing_class=tokenizer,
        train_dataset=train_dataset, eval_dataset=eval_dataset,
    )
    trainer.train()
    trainer.save_model(str(args.output / "adapter"))
    trainer.save_state()
    manifest = {
        **vars(args), "train_count": len(train), "validation_count": len(validation),
        "data_sha256": hashlib.sha256(args.data.read_bytes()).hexdigest(),
        "lora": adapter.to_dict(), "validation_metrics": trainer.evaluate(),
    }
    (args.output / "run.json").write_text(json.dumps(manifest, default=str, indent=2) + "\n")


if __name__ == "__main__":
    main()
