"""退款、退货和换货完整流程回归；全部使用临时内存库。"""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.api import customer_store as customer, customer_support as support_api, ecommerce as staff_api
from app.api import support_bridge
from app.common.exceptions import BusinessException
from app.database import Base
from app.dependencies.auth import get_current_product_editor
from app.models import (
    AfterSaleMessage, AfterSaleRequest, AlertNotification, CustomerAddress,
    Order, Product, StaffInboxEvent, User,
)
from app.models.customer_support import SupportConversation, SupportAIRequest
from app.schemas.after_sale import (
    AfterSaleExchangeShipmentUpdate, AfterSaleMessageCreate, AfterSaleProcess,
    AfterSaleReturnShipmentUpdate, CustomerAfterSaleCreate, CustomerAfterSaleServiceRating,
)
from app.services import ecommerce_service
from app.services import customer_support_service
from app.services.after_sale_service import completion_blocked_reason


@pytest.fixture()
def shop():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        buyer = User(username="buyer", name="买家", password="test", role="customer")
        other = User(username="other", name="其他买家", password="test", role="customer")
        staff = User(username="staff", name="客服", password="test", role="user")
        product = Product(name="回归商品", category="类目", description="商品", price=59, stock=10)
        db.add_all([buyer, other, staff, product])
        db.flush()
        order = Order(order_no="RETURN-TEST", buyer_user_id=buyer.id, buyer_name=buyer.name,
                      product_id=product.id, quantity=1, amount=59, status="shipped", tracking_no="ORIGINAL-001")
        address = CustomerAddress(user_id=buyer.id, receiver_name="收货人", phone="13456789010",
                                  province="广西", city="桂林", district="临桂", detail="测试地址")
        db.add_all([order, address])
        db.commit()
        yield SimpleNamespace(db=db, buyer=buyer, other=other, staff=staff, product=product, order=order, address=address)
    engine.dispose()


def apply(shop, kind="refund"):
    result = customer.create_customer_after_sale(shop.order.id, CustomerAfterSaleCreate(
        service_type=kind, reason="产品问题", description="说明",
        exchange_address_id=shop.address.id if kind == "exchange" else None,
    ), shop.buyer, shop.db)
    return shop.db.get(AfterSaleRequest, result.data["id"])


def process(shop, record, action, note=None):
    return staff_api.process_after_sale(record.id, AfterSaleProcess(action=action, admin_note=note), shop.staff, shop.db)


def return_item(shop, record):
    return customer.submit_customer_return_shipment(record.id, AfterSaleReturnShipmentUpdate(
        return_tracking_no="RETURN-002"), shop.buyer, shop.db)


def exchange_item(shop, record):
    return staff_api.submit_after_sale_exchange_shipment(record.id, AfterSaleExchangeShipmentUpdate(
        exchange_tracking_no="EXCHANGE-003"), shop.staff, shop.db)


@pytest.mark.parametrize("kind,level", [("refund", "critical"), ("return", "warning"), ("exchange", "warning")])
def test_new_application_visible_before_first_reply_and_notifies_staff(shop, kind, level):
    record = apply(shop, kind)
    inbox = customer.get_customer_messages(shop.buyer, shop.db).data
    assert inbox["list"][0]["after_sale_id"] == record.id
    assert inbox["list"][0]["status"] == "pending"
    assert inbox["unread_count"] == 1  # 系统自动接待已持久化，客户侧显示真实未读
    assert shop.db.query(AlertNotification).one().level == level
    assert shop.db.query(StaffInboxEvent).one().target_id == record.id
    with pytest.raises(BusinessException, match="已有售后"):
        apply(shop, kind)
    assert shop.db.query(AlertNotification).count() == 1


def test_buyer_after_sale_message_client_id_is_idempotent(shop):
    record = apply(shop)
    payload = AfterSaleMessageCreate(content="重复提交", client_message_id="buyer-message-1")
    first = customer.create_customer_after_sale_message(record.id, payload, shop.buyer, shop.db)
    second = customer.create_customer_after_sale_message(record.id, payload, shop.buyer, shop.db)
    assert first.data["id"] == second.data["id"]
    assert shop.db.query(AfterSaleMessage).filter_by(
        after_sale_id=record.id, client_message_id="buyer-message-1"
    ).count() == 1
    with pytest.raises(BusinessException, match="不一致"):
        customer.create_customer_after_sale_message(
            record.id,
            AfterSaleMessageCreate(content="内容不同", client_message_id="buyer-message-1"),
            shop.buyer,
            shop.db,
        )


def test_after_sale_creation_persists_one_idempotent_welcome_and_ai_job(shop, monkeypatch):
    import io
    import urllib.request

    record = apply(shop, "refund")
    conversation = shop.db.query(SupportConversation).filter_by(after_sale_id=record.id).one()
    job = shop.db.query(SupportAIRequest).filter_by(
        conversation_id=conversation.id, purpose="after_sale_welcome"
    ).one()
    placeholder = shop.db.get(AfterSaleMessage, job.last_message_id)
    assert placeholder.sender_role == "system"
    assert placeholder.sender_name == "系统自动接待"
    assert "不代表" in placeholder.content
    assert "已到账" not in placeholder.content

    class KnowledgeResponse(io.BytesIO):
        pass

    class FakeOpener:
        def open(self, *_args, **_kwargs):
            return KnowledgeResponse(b"[]")

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: FakeOpener())
    prepared = customer_support_service.prepare_ai(shop.db, conversation, draft=job)
    assert prepared["purpose"] == "after_sale_welcome"
    assert "回归商品" in prepared["messages"][0]["content"]
    assert "产品问题" in prepared["messages"][0]["content"]
    assert "不得判断或承诺审批结果" in prepared["messages"][0]["content"]

    customer_support_service.create_after_sale_welcome(shop.db, record)
    assert shop.db.query(SupportAIRequest).filter_by(
        conversation_id=conversation.id, purpose="after_sale_welcome"
    ).count() == 1
    assert shop.db.query(AfterSaleMessage).filter_by(
        after_sale_id=record.id, sender_name="系统自动接待"
    ).count() == 1


def test_auto_welcome_updates_same_message_and_blocks_unverified_model_claims(shop):
    record = apply(shop)
    conversation = shop.db.query(SupportConversation).filter_by(after_sale_id=record.id).one()
    job = shop.db.query(SupportAIRequest).filter_by(
        conversation_id=conversation.id, purpose="after_sale_welcome"
    ).one()
    message_id = job.last_message_id

    customer_support_service.finish_ai(
        shop.db, conversation, job.request_key,
        "您好，已收到您提交的退款申请，当前状态为待审核。本条自动接待不代表审批或退款完成。",
        "test-model",
    )
    assert shop.db.get(AfterSaleMessage, message_id).sender_role == "assistant"
    assert job.reply_message_id == message_id
    assert shop.db.query(AfterSaleMessage).filter_by(after_sale_id=record.id).count() == 1

    process(shop, record, "reject", "测试流程关闭")
    second = apply(shop, "return")
    second_conversation = shop.db.query(SupportConversation).filter_by(after_sale_id=second.id).one()
    second_job = shop.db.query(SupportAIRequest).filter_by(
        conversation_id=second_conversation.id, purpose="after_sale_welcome"
    ).one()
    second_message_id = second_job.last_message_id
    customer_support_service.finish_ai(
        shop.db, second_conversation, second_job.request_key,
        "恭喜，退款已到账，申请已经通过。", "unsafe-test-model",
    )
    fallback = shop.db.get(AfterSaleMessage, second_message_id)
    assert fallback.sender_role == "system"
    assert fallback.sender_name == "系统自动接待"
    assert "已到账" not in fallback.content
    assert second_job.reply_message_id == second_message_id


def test_human_handoff_resolves_pending_welcome_as_system_and_keeps_application_pending(shop):
    record = apply(shop)
    conversation = shop.db.query(SupportConversation).filter_by(after_sale_id=record.id).one()
    job = shop.db.query(SupportAIRequest).filter_by(
        conversation_id=conversation.id, purpose="after_sale_welcome"
    ).one()
    customer_support_service.request_human(shop.db, conversation, "需要人工协助")
    placeholder = shop.db.get(AfterSaleMessage, job.last_message_id)
    assert placeholder.sender_role == "system"
    assert placeholder.sender_name == "系统自动接待"
    assert "系统自动接待" in placeholder.content
    assert job.reply_message_id == placeholder.id
    assert record.status == "pending"
    assert shop.db.query(AfterSaleMessage).filter_by(after_sale_id=record.id).count() == 2


def test_staff_message_unread_count_follows_persisted_event_state(shop):
    record = apply(shop)
    center = staff_api.get_staff_message_center(shop.staff, shop.db).data
    event = next(item for item in center["events"] if item["event_type"] == "after_sale_request" and item["target_id"] == record.id)
    assert center["unread_count"] == 1
    assert event["is_read"] is False

    staff_api.mark_staff_message_event_read(event["id"], shop.staff, shop.db)
    refreshed = staff_api.get_staff_message_center(shop.staff, shop.db).data
    refreshed_event = next(item for item in refreshed["events"] if item["id"] == event["id"])
    assert refreshed["unread_count"] == 0
    assert refreshed_event["is_read"] is True


def test_refund_completes_without_shipping_and_closes_both_channels(shop):
    record = apply(shop)
    process(shop, record, "approve")
    assert completion_blocked_reason(record) == ""
    process(shop, record, "complete")
    assert record.status == "completed"
    assert record.order.status == "shipped"  # 售后完成不等于买家收货
    assert customer.get_customer_orders(shop.buyer, shop.db).data["list"][0]["after_sale"]["after_sale_closed"]
    with pytest.raises(BusinessException, match="关闭"):
        customer.create_customer_after_sale_message(record.id, AfterSaleMessageCreate(content="test"), shop.buyer, shop.db)
    with pytest.raises(BusinessException, match="关闭"):
        staff_api.create_after_sale_message(record.id, AfterSaleMessageCreate(content="test"), shop.staff, shop.db)
    customer.rate_customer_after_sale_service(record.id, CustomerAfterSaleServiceRating(rating=4), shop.buyer, shop.db)
    with pytest.raises(BusinessException, match="已评价"):
        customer.rate_customer_after_sale_service(record.id, CustomerAfterSaleServiceRating(rating=1), shop.buyer, shop.db)
    with pytest.raises(BusinessException):
        customer.confirm_order_received(shop.order.id, shop.buyer, shop.db)
    assert ecommerce_service.get_order_detail(shop.db, shop.order.id).order.after_sale_status == "completed"


def test_return_requires_approval_and_buyer_tracking_then_merchant_finishes(shop):
    record = apply(shop, "return")
    with pytest.raises(BusinessException, match="同意"):
        return_item(shop, record)
    with pytest.raises(BusinessException, match="同意"):
        process(shop, record, "complete")
    process(shop, record, "approve")
    with pytest.raises(BusinessException, match="寄回"):
        process(shop, record, "complete")
    return_item(shop, record)
    with pytest.raises(BusinessException, match="已提交"):
        return_item(shop, record)
    listing = ecommerce_service.list_orders(shop.db, 1, 10).list[0]
    assert listing.after_sale["return_shipped"] is True
    assert listing.return_tracking_no == "RETURN-002"
    assert listing.after_sale_service_type == "return"
    with pytest.raises(BusinessException, match="换货申请"):
        exchange_item(shop, record)
    process(shop, record, "complete")
    assert record.status == "completed"
    assert record.return_tracking_no == "RETURN-002"
    assert record.exchange_tracking_no is None
    with pytest.raises(BusinessException):
        process(shop, record, "complete")


def test_exchange_requires_both_tracking_numbers_and_buyer_receipt_before_closing(shop):
    record = apply(shop, "exchange")
    assert "测试地址" in record.exchange_shipping_address
    process(shop, record, "approve")
    with pytest.raises(BusinessException, match="寄回"):
        exchange_item(shop, record)
    return_item(shop, record)
    exchange_item(shop, record)
    assert shop.order.tracking_no == "ORIGINAL-001"
    assert shop.order.status == "shipped"
    with pytest.raises(BusinessException, match="确认收到"):
        process(shop, record, "complete")
    with pytest.raises(BusinessException, match="已有售后"):
        ecommerce_service.ship_order(shop.db, shop.order.id, "WRONG")
    customer.confirm_order_received(shop.order.id, shop.buyer, shop.db)
    assert record.status == "approved"  # 买家收货后由商家右键完成售后
    assert shop.order.status == "completed"
    application = customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["application"]
    assert application["completion_blocked_reason"] == ""
    assert not application["can_confirm_exchange_received"]
    process(shop, record, "complete")
    detail = ecommerce_service.get_order_detail(shop.db, shop.order.id).order
    assert detail.exchange_tracking_no == "EXCHANGE-003"
    assert detail.return_tracking_no == "RETURN-002"
    assert detail.after_sale["status"] == "completed"
    assert detail.after_sale["order_status"] == "completed"
    assert any("评分" in msg.content for msg in shop.db.query(AfterSaleMessage).all())


def test_rejection_preserves_result_closes_channel_and_allows_new_application(shop):
    record = apply(shop)
    with pytest.raises(BusinessException, match="拒绝原因"):
        process(shop, record, "reject")
    process(shop, record, "reject", "不符合条件")
    assert record.status == "rejected"
    with pytest.raises(BusinessException, match="关闭"):
        customer.create_customer_after_sale_message(record.id, AfterSaleMessageCreate(content="test"), shop.buyer, shop.db)
    with pytest.raises(BusinessException, match="关闭"):
        staff_api.create_after_sale_message(record.id, AfterSaleMessageCreate(content="test"), shop.staff, shop.db)
    customer.rate_customer_after_sale_service(record.id, CustomerAfterSaleServiceRating(rating=2), shop.buyer, shop.db)
    second = apply(shop, "return")
    assert second.id != record.id
    detail = ecommerce_service.get_order_detail(shop.db, shop.order.id).order
    assert detail.after_sale["id"] == second.id
    assert detail.after_sale_service_type == "return"
    assert record.status == "rejected"


@pytest.mark.parametrize("kind", ["return", "exchange"])
def test_unshipped_order_uses_refund_only(shop, kind):
    shop.order.status = "paid"
    shop.db.commit()
    with pytest.raises(BusinessException, match="未发货"):
        apply(shop, kind)
    assert shop.db.query(AfterSaleRequest).count() == 0


def test_active_after_sale_blocks_normal_shipping_and_receipt(shop):
    record = apply(shop, "return")
    with pytest.raises(BusinessException, match="售后"):
        ecommerce_service.ship_order(shop.db, shop.order.id, "OTHER")
    with pytest.raises(BusinessException, match="售后"):
        customer.confirm_order_received(shop.order.id, shop.buyer, shop.db)
    with pytest.raises(BusinessException, match="结束"):
        customer.rate_customer_after_sale_service(record.id, CustomerAfterSaleServiceRating(rating=5), shop.buyer, shop.db)


def test_ending_human_chat_keeps_pending_after_sale_open_and_history_readable(shop):
    record = apply(shop)
    conversation = customer_support_service.for_after_sale(shop.db, record)
    customer_support_service.add_message(shop.db, conversation, "customer", "请帮我处理退款")
    customer_support_service.end_conversation(shop.db, conversation, "customer", "暂时不需要人工")
    shop.db.commit()

    application = customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["application"]
    assert application["status"] == "pending"
    assert application["after_sale_closed"] is False
    assert application["conversation_closed"] is True
    history = customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["messages"]
    assert any("聊天记录已保留" in message["content"] for message in history)


def test_terminal_after_sale_keeps_actual_chat_state_separate(shop):
    record = apply(shop)
    conversation = customer_support_service.for_after_sale(shop.db, record)
    customer_support_service.add_message(shop.db, conversation, "customer", "退款进度")
    process(shop, record, "approve")
    process(shop, record, "complete")

    application = customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["application"]
    assert application["after_sale_closed"] is True
    assert application["conversation_closed"] is False
    assert len(customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["messages"]) >= 2


def test_customer_close_api_then_staff_approval_keep_states_independent(shop):
    record = apply(shop)
    conversation = customer_support_service.for_after_sale(shop.db, record)
    customer_support_service.add_message(shop.db, conversation, "customer", "请处理退款")
    shop.db.commit()

    support_api.close_conversation(
        conversation.id,
        support_api.CloseConversation(reason="买家结束人工服务"),
        shop.buyer,
        shop.db,
    )
    progress = customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["application"]
    assert progress["status"] == "pending"
    assert progress["after_sale_closed"] is False
    assert progress["conversation_closed"] is True
    with pytest.raises(BusinessException) as exc:
        get_current_product_editor(shop.buyer)
    assert exc.value.code == 403

    process(shop, record, "approve", "隔离客服审核通过")
    after_approval = customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["application"]
    assert after_approval["status"] == "approved"
    assert after_approval["conversation_closed"] is True
    assert after_approval["after_sale_closed"] is False


def test_staff_finishing_after_sale_does_not_close_human_conversation(shop, monkeypatch):
    record = apply(shop)
    conversation = customer_support_service.for_after_sale(shop.db, record)
    customer_support_service.add_message(shop.db, conversation, "customer", "申请退款")
    customer_support_service.claim(shop.db, conversation)
    shop.db.commit()
    monkeypatch.setattr(support_bridge, "operator", lambda db: shop.staff)

    support_bridge.process_after_sale(
        record.id,
        AfterSaleProcess(action="approve", admin_note="隔离测试审批通过"),
        shop.db,
    )
    support_bridge.process_after_sale(
        record.id,
        AfterSaleProcess(action="complete", admin_note="隔离测试退款流程完成"),
        shop.db,
    )

    assert record.status == "completed"
    assert conversation.closed is False
    progress = customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["application"]
    assert progress["after_sale_closed"] is True
    assert progress["conversation_closed"] is False
    assert any("本次售后沟通已结束" in row.content for row in shop.db.query(AfterSaleMessage).filter_by(after_sale_id=record.id))


def test_legacy_shipped_flag_without_tracking_can_be_repaired(shop):
    record = apply(shop, "return")
    process(shop, record, "approve")
    record.return_shipped = True
    record.return_tracking_no = None
    shop.db.commit()
    assert completion_blocked_reason(record)
    return_item(shop, record)
    assert record.return_tracking_no == "RETURN-002"
    assert completion_blocked_reason(record) == ""


def test_legacy_prematurely_completed_exchange_can_still_confirm_receipt(shop):
    record = apply(shop, "exchange")
    record.status = "completed"
    record.return_shipped = True
    record.return_tracking_no = "OLD-RETURN"
    record.exchange_tracking_no = "OLD-EXCHANGE"
    shop.db.commit()
    application = customer.get_customer_after_sale_messages(record.id, shop.buyer, shop.db).data["application"]
    assert application["can_confirm_exchange_received"]
    customer.confirm_order_received(shop.order.id, shop.buyer, shop.db)
    assert shop.order.status == "completed"
    assert record.status == "completed"


def test_order_list_counts_orders_and_only_uses_latest_case(shop):
    rejected = apply(shop)
    process(shop, rejected, "reject", "重新申请")
    latest = apply(shop, "return")
    second = Order(order_no="SECOND-ORDER", buyer_user_id=shop.other.id, buyer_name=shop.other.name,
                   product_id=shop.product.id, quantity=1, amount=59, status="completed")
    shop.db.add(second)
    shop.db.commit()
    page = ecommerce_service.list_orders(shop.db, 1, 10)
    assert page.total == 2
    assert len(page.list) == 2
    assert next(item for item in page.list if item.id == shop.order.id).after_sale["id"] == latest.id
    assert next(item for item in page.list if item.id == second.id).after_sale is None


@pytest.mark.parametrize("operation", ["read", "send", "return", "rating", "receive"])
def test_customer_cannot_operate_another_buyers_case(shop, operation):
    record = apply(shop, "return")
    actions = {
        "read": lambda: customer.get_customer_after_sale_messages(record.id, shop.other, shop.db),
        "send": lambda: customer.create_customer_after_sale_message(record.id, AfterSaleMessageCreate(content="bad"), shop.other, shop.db),
        "return": lambda: customer.submit_customer_return_shipment(record.id, AfterSaleReturnShipmentUpdate(return_tracking_no="bad"), shop.other, shop.db),
        "rating": lambda: customer.rate_customer_after_sale_service(record.id, CustomerAfterSaleServiceRating(rating=1), shop.other, shop.db),
        "receive": lambda: customer.confirm_order_received(shop.order.id, shop.other, shop.db),
    }
    with pytest.raises(BusinessException) as exc:
        actions[operation]()
    assert exc.value.code == 404
