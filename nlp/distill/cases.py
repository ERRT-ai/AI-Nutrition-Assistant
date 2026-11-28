"""Build frozen model inputs using the same meal context as /chat-turn."""

from unittest.mock import patch

from chatbot_agent import build_context


PROFILE = {"age": 30, "gender": "female", "height_cm": 165, "weight_kg": 60, "goal": "maintain"}


def case_context(case: dict) -> dict:
    return build_context(case["question"], case["previous_advice"], case["meal"], case["rules"])


def template_answer(case: dict) -> str:
    from nlp_api import ChatRequest, chat_turn

    request = ChatRequest(
        user_text=case["question"],
        meal=case["meal"],
        profile={**PROFILE, **case.get("profile", {})},
    )
    with patch.dict("os.environ", {"PLATEWISE_CHAT_MODEL": ""}):
        result = chat_turn(request)
    if not result["ok"]:
        raise ValueError(f"Template failed for {case['id']}: {result['reply']}")
    return result["reply"]
