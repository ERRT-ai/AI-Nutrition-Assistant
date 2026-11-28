"""Run the existing template, base model and LoRA on fixed meal QA cases."""

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from time import perf_counter

from chatbot_agent import ChatAnswer, prompt_messages, validate_answer
from distill.cases import case_context, template_answer
from distill.io import read_rows, write_rows


def load_generator(args, make_messages=prompt_messages):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    device = "cuda" if torch.cuda.is_available() and not args.cpu else "cpu"
    dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported(including_emulation=False) else (
        torch.float16 if device == "cuda" else torch.float32
    )
    tokenizer = AutoTokenizer.from_pretrained(args.model, revision=args.revision)
    model = AutoModelForCausalLM.from_pretrained(args.model, revision=args.revision, dtype=dtype).to(device)
    if "lora" in args.systems:
        model = PeftModel.from_pretrained(model, args.adapter)
    model.eval()

    def generate(context: dict, system: str) -> str:
        inputs = tokenizer.apply_chat_template(
            make_messages(context), add_generation_prompt=True,
            tokenize=True, return_dict=True, return_tensors="pt",
        ).to(device)
        model_inputs = {"input_ids": inputs["input_ids"], "attention_mask": inputs["attention_mask"]}
        with torch.inference_mode():
            if system == "base" and "lora" in args.systems:
                with model.disable_adapter():
                    result = model.generate(**model_inputs, max_new_tokens=args.max_new_tokens, do_sample=False)
            else:
                result = model.generate(**model_inputs, max_new_tokens=args.max_new_tokens, do_sample=False)
        return tokenizer.decode(result[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True)

    return generate


def summarize(results: list[dict], scores: list[dict]) -> dict:
    lookup = {row["blind_id"]: row for row in scores}
    expected = {row["blind_id"] for row in results}
    if set(lookup) != expected or len(scores) != len(results) or len(expected) != len(results):
        raise ValueError("Exactly one score per evaluation output is required.")
    fields = ("coverage", "numbers_units_scope", "grounded")
    totals = Counter()
    passes = {}
    for row in results:
        values = [lookup[row["blind_id"]].get(field) for field in fields]
        if any(type(value) is not bool for value in values):
            raise ValueError(f"All scores must be booleans for {row['blind_id']}.")
        system = row["system"]
        totals[system] += 1
        if system not in passes:
            passes[system] = Counter()
        passes[system].update({**dict(zip(fields, values)), "all": all(values)})
    return {system: {"total": total, **passes[system]} for system, total in totals.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--systems", nargs="+", choices=["template", "base", "lora"], default=["template"])
    parser.add_argument("--model")
    parser.add_argument("--revision")
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--training-data", type=Path, help="Reviewed JSONL used to check split isolation")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--blind", type=Path)
    parser.add_argument("--scores", type=Path, help="Summarize existing --output against blind scores")
    parser.add_argument("--max-new-tokens", type=int, default=192)
    parser.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    if args.scores:
        print(json.dumps(summarize(read_rows(args.output), read_rows(args.scores)), indent=2))
        return
    if not args.cases:
        parser.error("--cases is required when running systems.")
    if args.output.exists() or (args.blind and (args.blind.exists() or args.blind.resolve() == args.output.resolve())):
        parser.error("Use distinct, new output paths.")
    if len(set(args.systems)) != len(args.systems):
        parser.error("Each system can be run only once per evaluation.")
    if "lora" in args.systems and not (args.adapter and args.training_data):
        parser.error("--adapter and --training-data are required for a LoRA evaluation.")

    cases = read_rows(args.cases)
    if not cases or any(case["split"] != "test" for case in cases):
        parser.error("Evaluation requires a nonempty held-out test set.")
    if len({case["id"] for case in cases}) != len(cases):
        parser.error("Duplicate test case IDs.")
    if args.training_data:
        reviewed_groups = {row["group_id"] for row in read_rows(args.training_data)}
        if reviewed_groups & {case["group_id"] for case in cases}:
            parser.error("Training/validation groups overlap with the test set.")

    generate = None
    if set(args.systems) - {"template"}:
        if not args.model or (not Path(args.model).is_dir() and not args.revision):
            parser.error("Provide a local --model or set its --revision.")
        generate = load_generator(args)

    results = []
    for case in cases:
        context = case_context(case)
        for system in args.systems:
            started = perf_counter()
            if system == "template":
                raw = answer = template_answer(case)
                milliseconds = round((perf_counter() - started) * 1000, 2)
                check = None
                status = None
            else:
                raw = generate(context, system)
                milliseconds = round((perf_counter() - started) * 1000, 2)
                try:
                    parsed = ChatAnswer.model_validate_json(raw)
                    answer, check = parsed.answer, validate_answer(parsed, context)
                    status = parsed.status
                except ValueError:
                    answer, check = raw, "Invalid answer JSON."
                    status = "invalid"
            blind_id = hashlib.sha256(f"{case['id']}/{system}".encode()).hexdigest()[:16]
            results.append({
                "case_id": case["id"], "blind_id": blind_id, "system": system,
                "context": context, "criteria": case["criteria"], "answer": answer,
                "raw": raw, "status": status, "automatic_check": check, "milliseconds": milliseconds,
                "model": args.model if system != "template" else None,
                "revision": args.revision if system != "template" else None,
                "max_new_tokens": args.max_new_tokens if system != "template" else None,
            })
    write_rows(args.output, results)
    if args.blind:
        blind = [
            {key: row[key] for key in ("blind_id", "context", "criteria", "answer")}
            for row in results
        ]
        random.Random(42).shuffle(blind)
        write_rows(args.blind, blind)
    print(f"Wrote {len(results)} responses for {len(cases)} held-out cases.")


if __name__ == "__main__":
    main()
