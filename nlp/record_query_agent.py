"""Chat routing and structured memory for read-only saved meal queries."""

import re
from datetime import date, timedelta
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from intent_router import Metric, Period, RecordArguments, StrictModel


class RecordMemory(StrictModel):
    last_query: RecordArguments | None = None
    pending_query: RecordArguments | None = None


class ChatRequest(BaseModel):
    user_text: str
    meal: dict | None = None
    profile: dict
    previous_meal_advice: str = Field(default="", max_length=1600)
    record_date: date | None = None
    record_memory: RecordMemory | None = None


class ChatState(TypedDict, total=False):
    request: ChatRequest
    arguments: RecordArguments | None
    response: dict


METRICS: dict[Metric, re.Pattern] = {
    "calories": re.compile(r"热量|卡路里|大卡|千卡|(?<=几)卡|(?<=多少)卡|(?<=的)卡|\b(?:calories?|kcal)\b", re.I),
    "sugar": re.compile(r"糖(?:分|份|量)?|\bsugar\b", re.I),
    "sodium": re.compile(r"钠|\bsodium\b", re.I),
}
TODAY = re.compile(r"今天|今日|\btoday\b", re.I)
YESTERDAY = re.compile(r"昨天|昨日|昨儿|\byesterday\b", re.I)
RECENT = re.compile(
    r"(?:最近|过去|近|这)\s*([0-9]+|[零一二两三四五六七八九十百]+)\s*[天日]|"
    r"\b(?:last|past)\s+(\d+)\s+days?\b", re.I,
)
OTHER_DATE = re.compile(
    r"前天|明天|后天|前几天|过去几天|上周|本周|上星期|上月|上个月|\d{4}-\d{1,2}-\d{1,2}|"
    r"\b(?:tomorrow|last week|last month|few days|day before yesterday)\b",
    re.I,
)
ASK = re.compile(
    r"多少|几卡|查|看[看下]|看一下|汇总|总计|加总|合计|总和|总数|分别|记录了|保存了|"
    r"\b(?:how much|how many|show|total|sum|check|look up)\b",
    re.I,
)
SAVED = re.compile(r"已记|已存|记录|保存|录入|登记|摄入|\b(?:logged|saved|recorded|intake)\b", re.I)
FOLLOW_UP = re.compile(r"^(?:那|然后|同样|换查|改看|再查|\b(?:and|what about|same for)\b)", re.I)
OTHER_TASK = re.compile(
    r"为什么|怎么会|来自|哪[里儿]|原因|建议|应该|推荐|目标|过敏|假如|假设|减半|能吃|可以吃|上限|"
    r"这[顿餐]|当前餐|修改|改成|改为|去掉|删掉|加上|更新|帮我记|"
    r"\b(?:why|should|recommend\w*|goal|target|allerg\w*|"
    r"this meal|update|replace|remove|delete|change .* to|add .* to)\b",
    re.I,
)
SLOT_WORDS = re.compile(r"[\s，、。！？,?!：:的和与及呢吧那]+|\b(?:and|for|the|what about)\b", re.I)
CJK = re.compile(r"[\u3400-\u9fff]")
DIGITS = {char: value for value, char in enumerate("零一二三四五六七八九")} | {"两": 2}


def chinese_number(text: str) -> int | None:
    if text.isdecimal():
        return int(text) if len(text) <= 3 else None
    if len(text) == 1 and text in DIGITS:
        return DIGITS[text]
    number = 0
    pending = ""
    last_unit = 1000
    for char in text:
        if char in DIGITS:
            if pending and pending != "零":
                return None
            pending = char
            continue
        unit = {"百": 100, "十": 10}[char]
        if unit >= last_unit or pending == "零":
            return None
        number += DIGITS[pending] * unit if pending else unit
        pending = ""
        last_unit = unit
    return number + DIGITS.get(pending, 0) if number else None


def parse_period(text: str) -> tuple[Period | None, bool]:
    named = [kind for pattern, kind in [(TODAY, "today"), (YESTERDAY, "yesterday")] if pattern.search(text)]
    recent = list(RECENT.finditer(text))
    has_period = bool(named or recent or OTHER_DATE.search(text))
    if OTHER_DATE.search(text) or len(named) + len(recent) != 1:
        return None, has_period
    if named:
        return Period(kind=named[0]), True
    days = chinese_number(recent[0][1] or recent[0][2])
    return (Period(kind="last_n_days", days=days) if days and days <= 365 else None), True


def query_arguments(text: str, memory: RecordMemory) -> RecordArguments | None:
    text = text.strip()
    if OTHER_TASK.search(text):
        return None

    metrics = [metric for metric, pattern in METRICS.items() if pattern.search(text)]
    period, has_period = parse_period(text)
    remaining = text
    for pattern in (*METRICS.values(), TODAY, YESTERDAY, RECENT, OTHER_DATE):
        remaining = pattern.sub("", remaining)
    bare_slots = bool(metrics or has_period) and not SLOT_WORDS.sub("", remaining)
    follows = bool(FOLLOW_UP.search(text)) or bare_slots
    previous = memory.pending_query or (memory.last_query if follows else None)

    if not (
        (ASK.search(text) and (has_period or (metrics and (SAVED.search(text) or previous))))
        or (bare_slots and ((period and metrics) or previous))
    ):
        return None

    if previous:
        if not has_period and previous.period and previous.period.kind != "current_meal":
            period = previous.period
        if not metrics:
            metrics = previous.metrics
    return RecordArguments(period=period, metrics=metrics)


def record_response(request: ChatRequest, arguments: RecordArguments) -> dict:
    memory = request.record_memory or RecordMemory()
    zh = bool(CJK.search(request.user_text))
    language = "zh" if zh else "en"
    missing = [field for field in ("period", "metrics") if not getattr(arguments, field)]
    try:
        end = request.record_date - timedelta(days=int(bool(arguments.period and arguments.period.kind == "yesterday")))
        days = arguments.period.days if arguments.period and arguments.period.days else 1
        start = end - timedelta(days=days - 1)
    except OverflowError:
        missing = ["period", *[field for field in missing if field != "period"]]
        arguments = arguments.model_copy(update={"period": None})

    if missing:
        prompt = {
            ("period",): (
                "想查今天、昨天，还是最近多少天？例如最近 3 天。",
                "Which period should I check, today, yesterday, or a specific number of recent days?",
            ),
            ("metrics",): ("想查热量、糖还是钠？可以同时选多项。", "Which values should I check, calories, sugar, or sodium?"),
            ("period", "metrics"): (
                "请告诉我要查哪段时间，以及热量、糖、钠中的哪些指标。",
                "Which period and which values should I check? I can look up calories, sugar, and sodium.",
            ),
        }[tuple(missing)]
        return {
            "ok": True,
            "reply": prompt[0 if zh else 1],
            "record_query": {"status": "clarify", "missing": missing, "language": language},
            "record_memory": RecordMemory(last_query=memory.last_query, pending_query=arguments).model_dump(),
        }
    return {
        "ok": True,
        "record_query": {
            "status": "ready",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "metrics": arguments.metrics,
            "language": language,
        },
        "record_memory": RecordMemory(last_query=arguments).model_dump(),
    }


def build_chat_graph(legacy_handler):
    def route(state: ChatState) -> ChatState:
        request = state["request"]
        if request.record_date is None:
            return {"arguments": None}
        return {"arguments": query_arguments(request.user_text, request.record_memory or RecordMemory())}

    def record_query(state: ChatState) -> ChatState:
        return {"response": record_response(state["request"], state["arguments"])}

    def legacy(state: ChatState) -> ChatState:
        response = legacy_handler(state["request"])
        if state["request"].record_date is not None:
            response["record_memory"] = None
        return {"response": response}

    graph = StateGraph(ChatState)
    graph.add_node("route", route)
    graph.add_node("record_query", record_query)
    graph.add_node("legacy", legacy)
    graph.add_edge(START, "route")
    graph.add_conditional_edges(
        "route", lambda state: "record_query" if state["arguments"] else "legacy",
        ["record_query", "legacy"],
    )
    graph.add_edge("record_query", END)
    graph.add_edge("legacy", END)
    return graph.compile()
