import unittest
from pathlib import Path

from pydantic import ValidationError

from distill.cosine_templates import CosineTemplates
from distill.io import read_rows
from intent_router import RoutePlan, RouterInput, canonical_plan, validate_plan


class RouterContractTest(unittest.TestCase):
    def test_cosine_templates_retrieve_intents_from_training_split_only(self):
        rows = [
            {"id": "train", "split": "train", "context": {"question": "今天的食物钠是多少"},
             "answer": {"status": "ready", "steps": [
                 {"intent": "record_query", "period": {"kind": "today"}, "metrics": ["sodium"]},
             ]}},
            {"id": "validation", "split": "validation", "context": {"question": "完全不同的描述"},
             "answer": {"status": "other", "steps": []}},
        ]
        templates = CosineTemplates(rows)
        matched = templates.retrieve(RouterInput(question="今天的食物钠是多少？"))
        self.assertEqual(matched, {"intents": ["record_query"], "template_id": "train", "cosine": 1.0})
        self.assertEqual(templates.retrieve(RouterInput(question="完全不同的描述"))["template_id"], None)

    def test_incomplete_write_is_not_ready(self):
        context = RouterInput(question="把那个改成一半", meal_ingredients=["米饭", "鸡肉"])
        plan = RoutePlan.model_validate({
            "status": "ready", "steps": [
                {"intent": "meal_edit", "portion": {"unit": "fraction_of_original", "value": 0.5}},
            ],
        })
        with self.assertRaisesRegex(ValueError, "ingredient"):
            validate_plan(context, plan)

    def test_record_query_canonicalizes_metric_order(self):
        plan = RoutePlan.model_validate({
            "status": "ready", "steps": [{
                "intent": "record_query", "period": {"kind": "last_n_days", "days": 3},
                "metrics": ["sugar", "sodium"],
            }],
        })
        validate_plan(RouterInput(question="近三天的糖和钠"), plan)
        self.assertEqual(canonical_plan(plan)["steps"][0]["metrics"], ["sodium", "sugar"])

    def test_rejects_invalid_portions_and_time_ranges(self):
        invalid = [
            {"intent": "meal_edit", "portion": {"unit": "fraction_of_original", "value": 2}},
            {"intent": "record_query", "period": {"kind": "today", "days": 3}, "metrics": ["calories"]},
            {"intent": "record_explain", "period": {"kind": "last_n_days"}, "metrics": ["sodium"]},
        ]
        for step in invalid:
            with self.subTest(step=step), self.assertRaises(ValidationError):
                RoutePlan.model_validate({"status": "ready", "steps": [step]})

    def test_compound_plan_must_edit_before_querying(self):
        steps = [
            {"intent": "record_query", "period": {"kind": "current_meal"}, "metrics": ["calories"]},
            {"intent": "meal_edit", "ingredient": "米饭", "portion": {"unit": "g", "value": 80}},
        ]
        with self.assertRaises(ValidationError):
            RoutePlan.model_validate({"status": "ready", "steps": steps})
        plan = RoutePlan.model_validate({"status": "ready", "steps": steps[::-1]})
        validate_plan(RouterInput(question="米饭改成80克再告诉我整餐热量", meal_ingredients=["米饭"]), plan)

    def test_all_labels_are_valid_and_splits_do_not_overlap(self):
        data = Path(__file__).parent / "distill" / "data"
        rows = read_rows(data / "router_train.jsonl") + read_rows(data / "router_heldout.jsonl")
        self.assertEqual(len({row["id"] for row in rows}), len(rows))
        group_splits = {}
        input_splits = {}
        for row in rows:
            context = RouterInput.model_validate(row["context"])
            plan = RoutePlan.model_validate(row["answer"])
            validate_plan(context, plan)
            split = row["split"]
            self.assertEqual(group_splits.setdefault(row["group_id"], split), split)
            self.assertEqual(input_splits.setdefault(context.model_dump_json(), split), split)
        self.assertEqual(set(group_splits.values()), {"train", "validation", "test"})
