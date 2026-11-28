"""Merge the LoRA adapter into its base weights for standalone serving."""

import argparse
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--revision")
    parser.add_argument("--adapter", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--dtype", choices=["float32", "float16", "bfloat16"], default="float32")
    args = parser.parse_args()
    if not Path(args.model).is_dir() and not args.revision:
        parser.error("A remote model requires --revision.")
    if args.output.exists():
        parser.error("Use a new --output directory.")
    model = AutoModelForCausalLM.from_pretrained(args.model, revision=args.revision, dtype=torch.float32)
    merged = PeftModel.from_pretrained(model, args.adapter).merge_and_unload(safe_merge=True)
    merged.to(dtype=getattr(torch, args.dtype))
    merged.save_pretrained(args.output)
    AutoTokenizer.from_pretrained(args.model, revision=args.revision).save_pretrained(args.output)


if __name__ == "__main__":
    main()
