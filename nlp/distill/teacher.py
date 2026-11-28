"""Generate candidates for human review with an OpenAI-compatible teacher."""

import argparse
import hashlib
import json
import os
from pathlib import Path

from langchain_openai import ChatOpenAI

from chatbot_agent import ChatAnswer, SYSTEM_PROMPT, prompt_messages, validate_answer
from distill.cases import case_context
from distill.io import read_rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--base-url", default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    parser.add_argument("--resume", action="store_true", help="Continue a partial candidate output")
    args = parser.parse_args()
    key = os.environ.get("PLATEWISE_TEACHER_API_KEY")
    if not key:
        parser.error("Set PLATEWISE_TEACHER_API_KEY securely before running the teacher.")
    model = ChatOpenAI(
        model=args.model, base_url=args.base_url, api_key=key,
        temperature=0, max_tokens=256, timeout=30, max_retries=0,
    )
    cases = read_rows(args.cases)
    if not cases or any(case.get("split") not in {"train", "validation"} for case in cases):
        parser.error("The teacher only accepts training or validation cases.")
    expected = {case["id"]: case for case in cases}
    if len(expected) != len(cases):
        parser.error("Duplicate case IDs.")

    prompt_hash = hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()
    existing = read_rows(args.output) if args.resume and args.output.exists() else []
    for row in existing:
        case = expected.get(row["id"])
        if not (
            case and row["context"] == case_context(case)
            and row["split"] == case["split"] and row["group_id"] == case["group_id"]
            and row["teacher"] == args.model and row["prompt_sha256"] == prompt_hash
        ):
            parser.error(f"Existing output differs at {row['id']}. Use a new output path.")
    completed = {row["id"] for row in existing}
    with args.output.open("a" if args.resume else "x", encoding="utf-8") as target:
        for case in cases:
            if case["id"] in completed:
                continue
            context = case_context(case)
            messages = prompt_messages(context)
            response = model.invoke([(message["role"], message["content"]) for message in messages])
            raw = response.content
            try:
                answer = ChatAnswer.model_validate_json(raw)
                validation_error = validate_answer(answer, context)
                candidate = answer.model_dump()
            except (TypeError, ValueError):
                validation_error = "Teacher output is not a valid answer object."
                candidate = None
            row = {
                "id": case["id"], "group_id": case["group_id"], "split": case["split"],
                "context": context, "teacher": args.model,
                "teacher_reported_model": response.response_metadata.get("model_name"),
                "prompt_sha256": prompt_hash,
                "teacher_raw": raw, "answer": candidate, "automatic_check": validation_error,
                "reviewed": False,
            }
            target.write(json.dumps(row, ensure_ascii=False) + "\n")
            target.flush()


if __name__ == "__main__":
    main()
