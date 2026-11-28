"""LangGraph 图结构与深挖判断的单元测试（深挖逻辑不依赖外网）。"""

from app.agent.graph import build_analysis_graph, tag_node_failure
from app.agent.nodes import (
    node_deepen_semantic,
    node_judge_deepen,
    node_prepare_evidence,
    select_after_judge,
    select_query_branch,
)
from app.agent.router import ROUTE_SEMANTIC, ROUTE_STRUCTURED


import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.database import Base


@pytest.fixture(autouse=True)
def graph_database(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    monkeypatch.setattr("app.agent.nodes.SessionLocal", lambda: Session(engine))
    yield engine
    engine.dispose()


def test_select_query_branch():
    assert select_query_branch({"route": ROUTE_STRUCTURED}) == "structured"
    assert select_query_branch({"route": ROUTE_SEMANTIC}) == "semantic"


def test_judge_deepen_follows_semantic_query_plan():
    out = node_judge_deepen({"route_signals": {"needs_semantic": True}})
    assert out["need_deepen"] is True
    assert select_after_judge(out) == "deepen"


def test_low_ratings_do_not_override_a_structured_only_plan():
    rows = [{"rating": 1}, {"rating": 1}, {"rating": 2}]
    out = node_judge_deepen({"structured_rows": rows, "route_signals": {"needs_semantic": False}})
    assert out["need_deepen"] is False
    assert select_after_judge(out) == "prepare"


def test_missing_plan_does_not_guess_from_question_words():
    assert node_judge_deepen({"question": "差评有哪些"})["need_deepen"] is False


def test_prepare_evidence_dedupes_and_keeps_source(monkeypatch):
    state = {
        "structured_rows": [
            {"id": 12, "content": "尺码偏大", "source": "should_not_win"},
        ],
        "semantic_hits": [
            {
                "id": "review:12",
                "text": "尺码偏大",
                "metadata": {"review_id": 12, "rating": 2},
            },
            {
                "id": "review:99",
                "text": "包装破损",
                "metadata": {"review_id": 99, "rating": 1},
            },
        ],
    }
    out = node_prepare_evidence(state)
    assert out["evidence_source"] == "mixed"
    assert len(out["evidence"]) == 2
    assert out["evidence"][0]["source"] == "structured"
    assert out["evidence"][1]["id"] == "review:99"


def test_deepen_uses_planned_query_and_document_scope(monkeypatch):
    seen = {}
    def retrieve(query, **kwargs):
        seen.update(query=query, **kwargs)
        return {"hits": []}
    monkeypatch.setattr("app.agent.nodes.query_chroma", retrieve)
    query = "评分小于等于2分的评价"
    node_deepen_semantic({"question": "查看评价", "route_signals": {
        "semantic_query": query, "doc_types": ["review"]}})
    assert seen["query"] == query
    assert seen["doc_types"] == ["review"]


def test_graph_compiles_and_has_expected_nodes():
    graph = build_analysis_graph()
    node_names = set(graph.get_graph().nodes)
    for name in (
        "scheduler_start",
        "scheduler_handoff",
        "route_question",
        "structured_query",
        "semantic_query",
        "judge_deepen",
        "deepen_semantic",
        "prepare_evidence",
        "decide_actions",
        "confirm_gate",
        "execute_actions",
    ):
        assert name in node_names


def test_prepare_evidence_preserves_aggregate_rows(monkeypatch):
    rows = [
        {"product_name": "shoe", "sales": 100},
        {"product_name": "shirt", "sales": 200},
        {"product_name": "cup", "sales": 300},
    ]
    out = node_prepare_evidence({"structured_rows": rows})
    assert [e["sales"] for e in out["evidence"]] == [100, 200, 300]


def test_prepare_evidence_merges_image_without_counting_review_twice(monkeypatch):
    from app.services.action_decision import decide_actions

    out = node_prepare_evidence({
        "structured_rows": [{"review_id": 7, "product_id": 1, "rating": 1, "content": "质量不好"}],
        "semantic_hits": [{
            "id": "review:7", "text": "质量不好\n【晒图内容】鞋底开胶",
            "metadata": {"doc_type": "review", "review_id": 7, "product_id": 1, "rating": 1},
        }],
    })
    assert len(out["evidence"]) == 1
    assert out["evidence"][0]["image_caption"] == "鞋底开胶"
    assert out["evidence_source"] == "mixed"
    assert decide_actions({**out, "route_signals": {"request_diagnostics": True, "analyze_business_records": True}})["low_rating_count"] == 1


def test_order_id_does_not_hide_review_with_same_id(monkeypatch):
    out = node_prepare_evidence({
        "structured_rows": [{"id": 7, "order_no": "EO1", "amount": 100}],
        "semantic_hits": [{"id": "review:7", "text": "质量不好", "metadata": {"review_id": 7, "rating": 1}}],
    })
    assert len(out["evidence"]) == 2


def test_tag_node_failure_marks_exception():
    """节点包装：异常透出前挂上真实节点名，供 failed_node 定位。"""

    def _boom(state):
        raise ValueError("炸")

    wrapped = tag_node_failure("structured_query", _boom)
    try:
        wrapped({"question": "x"})
        raise AssertionError("应当抛出异常")
    except ValueError as exc:
        assert getattr(exc, "_failed_node", None) == "structured_query"


def test_tag_node_failure_passthrough_on_success():
    def _ok(state):
        return {"need_deepen": False}

    assert tag_node_failure("judge_deepen", _ok)({}) == {"need_deepen": False}
