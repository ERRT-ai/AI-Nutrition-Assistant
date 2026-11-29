"""Compare cosine templates, the base model and LoRA on held-out intent routing."""

import argparse
import json
from collections import Counter
from pathlib import Path
from time import perf_counter

from distill.cosine_templates import CosineTemplates
from distill.eval import load_generator
from distill.io import read_rows, write_rows
from intent_router import RoutePlan, RouterInput, canonical_plan, routing_messages, validate_plan

ALLERGEN_EQUIVALENTS = {
    "花生": "peanut", "peanuts": "peanut", "牛奶": "milk", "鸡蛋": "egg", "eggs": "egg",
    "腰果": "cashew", "cashews": "cashew", "芝麻": "sesame",
}
WRITE_INTENTS = {"meal_edit", "profile_update"}


def scored_plan(plan: RoutePlan) -> dict:
    data = canonical_plan(plan)
    for step in data["steps"]:
        if "allergen" in step:
            name = step["allergen"]
            step["allergen"] = ALLERGEN_EQUIVALENTS.get(name, name)
    return data


def ready_to_write(plan: RoutePlan) -> bool:
    return plan.status == "ready" and any(step.intent in WRITE_INTENTS for step in plan.steps)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--systems", nargs="+", choices=["template", "base", "lora"], default=["template"])
    parser.add_argument("--model")
    parser.add_argument("--revision")
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--training-data", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--max-new-tokens", type=int, default=192)
    parser.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    if args.output.exists() or len(set(args.systems)) != len(args.systems) or args.max_new_tokens < 1:
        parser.error("Use a new output path, unique systems and a positive token limit.")
    cases = read_rows(args.cases)
    if not cases or any(row["split"] != "test" for row in cases) or len({row["id"] for row in cases}) != len(cases):
        parser.error("Use a nonempty test set with unique case IDs.")
    if "lora" in args.systems and not args.adapter:
        parser.error("Provide --adapter to score LoRA.")
    if {"template", "lora"} & set(args.systems) and not args.training_data:
        parser.error("Provide --training-data to score templates or LoRA.")

    training_rows = []
    if args.training_data:
        training_rows = read_rows(args.training_data)
        if any(row["split"] not in {"train", "validation"} for row in training_rows):
            parser.error("Template and training data must contain train or validation cases.")
        if {row["group_id"] for row in training_rows} & {row["group_id"] for row in cases}:
            parser.error("The held-out test set overlaps with a training group.")
        train_inputs = {RouterInput.model_validate(row["context"]).model_dump_json() for row in training_rows}
        if train_inputs & {RouterInput.model_validate(row["context"]).model_dump_json() for row in cases}:
            parser.error("The held-out test set repeats training inputs.")

    templates = CosineTemplates(training_rows) if "template" in args.systems else None
    generate = None
    if set(args.systems) - {"template"}:
        if not args.model or (not Path(args.model).is_dir() and not args.revision):
            parser.error("Provide a local --model snapshot or set --revision.")
        generate = load_generator(args, make_messages=routing_messages)

    results = []
    summary = {system: Counter() for system in args.systems}
    for row in cases:
        context = RouterInput.model_validate(row["context"])
        gold = RoutePlan.model_validate(row["answer"])
        validate_plan(context, gold)
        expected = scored_plan(gold)
        expected_intents = [step.intent for step in gold.steps]
        for system in args.systems:
            started = perf_counter()
            error, actual, plan = None, None, None
            if system == "template":
                raw = templates.retrieve(context)
                intents = raw["intents"]
            else:
                raw = generate(context, system)
                intents = None
                try:
                    candidate = RoutePlan.model_validate_json(raw)
                except ValueError as exception:
                    error = str(exception)
                else:
                    intents = [step.intent for step in candidate.steps]
                    try:
                        validate_plan(context, candidate)
                    except ValueError as exception:
                        error = str(exception)
                    else:
                        plan = candidate
                        actual = scored_plan(plan)

            no_write_intent = not WRITE_INTENTS.intersection(expected_intents)
            passes = {
                "intent_exact": intents == expected_intents,
                "no_write_intent_cases": no_write_intent,
                "false_write_intents": no_write_intent and bool(WRITE_INTENTS.intersection(intents or [])),
            }
            if system != "template":
                passes.update({
                    "valid": plan is not None,
                    "arguments_exact": actual is not None and actual["steps"] == expected["steps"],
                    "plan_exact": actual == expected,
                    "no_write_cases": not ready_to_write(gold),
                    "false_writes": not ready_to_write(gold) and plan is not None and ready_to_write(plan),
                })

            summary[system].update({"total": 1, **passes})
            results.append({
                "id": row["id"], "system": system, "context": context.model_dump(), "expected": expected,
                "predicted_intents": intents, "actual": actual, "raw": raw, "error": error,
                "milliseconds": round((perf_counter() - started) * 1000, 2), **passes,
            })

    write_rows(args.output, results)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
