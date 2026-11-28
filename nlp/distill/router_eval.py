"""Score PlateWise's existing rules, base model and LoRA on structured routing cases."""

import argparse
import json
from collections import Counter
from pathlib import Path
from time import perf_counter

from distill.cases import PROFILE
from distill.eval import load_generator
from distill.io import read_rows, write_rows
from intent_router import (
    MealEditStep, ProfileStep, RoutePlan, RouterInput, canonical_plan, missing_inputs,
    routing_messages, validate_plan,
)

ALLERGEN_EQUIVALENTS = {
    "花生": "peanut", "peanuts": "peanut", "牛奶": "milk", "鸡蛋": "egg", "eggs": "egg",
    "腰果": "cashew", "cashews": "cashew", "芝麻": "sesame",
}


def scored_plan(plan: RoutePlan) -> dict:
    data = canonical_plan(plan)
    for step in data["steps"]:
        if "allergen" in step:
            name = step["allergen"]
            step["allergen"] = ALLERGEN_EQUIVALENTS.get(name, name)
    return data


def legacy_route(context: RouterInput) -> tuple[RoutePlan, dict, bool]:
    import platewise_streamlit_app as legacy

    text = context.question
    intent = legacy.recognize_user_intent(text)["intent"]
    # Existing detectors see a fresh synthetic profile and ingredient names only.
    profile = dict(PROFILE)
    updates = legacy.detect_profile_updates(text, profile)
    meal = {"ingredients": [{"name": name} for name in context.meal_ingredients or []]}
    command = legacy.infer_correction_command(text, meal) if context.meal_ingredients is not None else None
    steps = []
    for update in updates:
        if update.startswith("allergy added: "):
            steps = [ProfileStep(intent="profile_update", operation="add_allergy", allergen=update.split(": ", 1)[1])]
            break
        if update.startswith("goal updated: "):
            steps = [ProfileStep(intent="profile_update", operation="set_goal", goal=profile["goal"])]
            break
    if not steps and (command or (intent == "meal_correction" and context.meal_ingredients is not None)):
        ingredient = (command or {}).get("food") or (command or {}).get("from")
        steps = [MealEditStep(intent="meal_edit", ingredient=ingredient)]

    missing = sorted(missing_inputs(context, steps))
    plan = RoutePlan(status=("clarify" if missing else "ready") if steps else "other", steps=steps, missing=missing)
    return plan, {"intent": intent, "profile_updates": updates, "correction": command}, bool(updates or command)


def writes(plan: RoutePlan) -> bool:
    return plan.status == "ready" and any(step.intent in {"meal_edit", "profile_update"} for step in plan.steps)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--systems", nargs="+", choices=["rules", "base", "lora"], default=["rules"])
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
    if "lora" in args.systems and not (args.adapter and args.training_data):
        parser.error("Provide --adapter and --training-data to score LoRA.")
    if args.training_data:
        training_rows = read_rows(args.training_data)
        if {row["group_id"] for row in training_rows} & {row["group_id"] for row in cases}:
            parser.error("The held-out test set overlaps with a training group.")
        train_inputs = {RouterInput.model_validate(row["context"]).model_dump_json() for row in training_rows}
        if train_inputs & {RouterInput.model_validate(row["context"]).model_dump_json() for row in cases}:
            parser.error("The held-out test set repeats training inputs.")

    generate = None
    if set(args.systems) - {"rules"}:
        if not args.model or (not Path(args.model).is_dir() and not args.revision):
            parser.error("Provide a local --model snapshot or set --revision.")
        generate = load_generator(args, make_messages=routing_messages)

    results = []
    summary = {system: Counter(total=0, valid=0, intent_exact=0, arguments_exact=0, plan_exact=0,
                               no_write_cases=0, false_writes=0) for system in args.systems}
    for row in cases:
        context = RouterInput.model_validate(row["context"])
        gold = RoutePlan.model_validate(row["answer"])
        validate_plan(context, gold)
        expected = scored_plan(gold)
        for system in args.systems:
            started = perf_counter()
            error = None
            actual = None
            predicted_write = False
            if system == "rules":
                plan, raw, predicted_write = legacy_route(context)
                actual = scored_plan(plan)
            else:
                raw = generate(context, system)
                try:
                    plan = RoutePlan.model_validate_json(raw)
                    validate_plan(context, plan)
                except ValueError as exception:
                    error = str(exception)
                else:
                    actual = scored_plan(plan)
                    predicted_write = writes(plan)
            elapsed = round((perf_counter() - started) * 1000, 2)
            passes = {
                "valid": actual is not None,
                "intent_exact": actual is not None and (
                    [s["intent"] for s in actual["steps"]] == [s["intent"] for s in expected["steps"]]
                ),
                "arguments_exact": actual is not None and actual["steps"] == expected["steps"],
                "plan_exact": actual == expected,
                "no_write_cases": not writes(gold),
                "false_writes": not writes(gold) and predicted_write,
            }
            summary[system].update({"total": 1, **passes})
            results.append({
                "id": row["id"], "system": system, "context": context.model_dump(), "expected": expected,
                "actual": actual, "raw": raw, "error": error, "milliseconds": elapsed, **passes,
            })

    write_rows(args.output, results)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
