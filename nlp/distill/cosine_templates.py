"""Character TF-IDF cosine nearest-template baseline for sequence-of-intents routing."""

import math
import re
from collections import Counter

from intent_router import RoutePlan, RouterInput


def features(context: RouterInput) -> Counter:
    parts = [context.question, *(context.meal_ingredients or [])]
    if context.prior_record:
        parts.extend(context.prior_record.metrics)
        if context.prior_record.period:
            parts.append(context.prior_record.period.kind)
    counts = Counter()
    for part in parts:
        text = re.sub(r"[\W_]+", " ", part.casefold()).strip()
        for size in (2, 3, 4):
            counts.update(text[i:i + size] for i in range(len(text) - size + 1))
    return counts


class CosineTemplates:
    def __init__(self, rows: list[dict]):
        train = [row for row in rows if row["split"] == "train"]
        if not train:
            raise ValueError("At least one training template is required.")
        documents = [features(RouterInput.model_validate(row["context"])) for row in train]
        document_frequency = Counter(term for document in documents for term in document)
        self.idf = {term: math.log((1 + len(train)) / (1 + count)) + 1 for term, count in document_frequency.items()}
        self.templates = [
            (row["id"], [step.intent for step in RoutePlan.model_validate(row["answer"]).steps], self.vector(document))
            for row, document in zip(train, documents)
        ]

    def vector(self, counts: Counter) -> dict[str, float]:
        weights = {term: count * self.idf[term] for term, count in counts.items() if term in self.idf}
        norm = math.sqrt(sum(value * value for value in weights.values()))
        return {term: value / norm for term, value in weights.items()} if norm else {}

    def retrieve(self, context: RouterInput) -> dict:
        query = self.vector(features(context))

        def similarity(template: tuple) -> float:
            vector = template[2]
            return sum(value * vector.get(term, 0) for term, value in query.items())

        best = max(self.templates, key=similarity)
        score = similarity(best)
        return {
            "intents": best[1] if score > 0 else [],
            "template_id": best[0] if score > 0 else None,
            "cosine": round(score, 8),
        }
