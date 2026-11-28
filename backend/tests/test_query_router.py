"""Verify model query plans, safe SQL and failure fallback without a network model."""
import json

import pytest

from app.agent import router
from app.common.exceptions import BusinessException


@pytest.mark.parametrize("question,route,products,sql", [
    ("跑鞋评分小于2分", "structured", ["跑鞋"], "SELECT id, rating FROM reviews WHERE rating < 2"),
    ("跑鞋最近两周评价", "structured", ["跑鞋"], "SELECT id, content FROM reviews LIMIT 200"),
    ("耳机的评价", "structured", ["耳机"], "SELECT id, content FROM reviews LIMIT 200"),
    ("查询 EO20260001 订单", "structured", [], "SELECT id FROM orders WHERE order_no='EO20260001'"),
    ("包装投诉", "semantic", [], None),
])
def test_routes_follow_validated_model_plan(monkeypatch, question, route, products, sql):
    plan = dict(route=route, reason="query scope", products=products,
                analysis_scope=question, time_scope="explicit test range",
                retrieval_question=question, semantic_query=question,
                needs_semantic=False, requires_complete_data=False,
                analyze_business_records=True, request_diagnostics=False,
                doc_types=["review"], sql=sql)
    seen = []

    def model(system, user):
        seen.append(user)
        return json.dumps(plan)

    monkeypatch.setattr(router, "chat_once", model)
    result = router.decide_query_route(question, ["跑鞋", "耳机"])
    assert result.route == route
    assert result.signals["products"] == products
    assert result.signals["retrieval_question"] == question
    assert question in seen[0]
    assert result.signals["request_diagnostics"] is False


def test_unavailable_planning_does_not_invent_filters_or_diagnostics(monkeypatch):
    monkeypatch.setattr(router, "chat_once", lambda *a: "invalid plan")
    result = router.decide_query_route("订单销量", ["跑鞋"])
    assert result.route == "semantic"
    assert result.signals["planning_failed"] is True
    assert result.signals["products"] == []
    assert not result.signals.get("request_diagnostics")


def test_model_sql_cannot_bypass_read_only_validation():
    plan = dict(route="structured", reason="test", analysis_scope="orders",
                time_scope="now", retrieval_question="orders", semantic_query="orders",
                needs_semantic=False, requires_complete_data=False,
                analyze_business_records=True, doc_types=[], products=[],
                sql="DELETE FROM orders")
    with pytest.raises(BusinessException):
        router.parse_query_plan(json.dumps(plan), [])
