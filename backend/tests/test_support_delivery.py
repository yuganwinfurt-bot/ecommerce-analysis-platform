"""Production incident regression. All SQL uses isolated in-memory databases.

Run using scripts/run_support_sync_tests.py to block real databases and network.
No paid model calls, original local services, or production credentials are used.
"""
from datetime import datetime, timedelta
from pathlib import Path
import importlib
import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import support_bridge as bridge
from app.config import settings
from app.database import Base, get_db
from app.models import User, Product, Order, AfterSaleRequest, AfterSaleMessage
from app.models.customer_support import SupportAIRequest
from app.services import customer_support_service as support

SUPPORT_ROOT = Path(__file__).resolve().parents[3] / 'ai-customer-service-agent' / 'backend'
sys.path.insert(0, str(SUPPORT_ROOT))
models = importlib.import_module('models')
commerce = importlib.import_module('services.ecommerce_integration')
queue = importlib.import_module('services.delivery_queue')


@pytest.fixture
def databases(monkeypatch):
    engines = [create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool) for _ in range(2)]
    Base.metadata.create_all(engines[0]); models.Base.metadata.create_all(engines[1])
    with Session(engines[0]) as shop, Session(engines[1]) as tickets:
        buyer=User(username='delivery-buyer', password='test-only', name='隔离买家', role='customer', status=1)
        staff=User(username='delivery-staff', password='test-only', name='隔离客服', role='user', status=1)
        product=Product(name='隔离商品', category='测试', description='仅隔离回归', price=20, stock=5)
        shop.add_all([buyer,staff,product]); shop.flush()
        order=Order(order_no='ISOLATED-DELIVERY', buyer_user_id=buyer.id, buyer_name=buyer.name, product_id=product.id, quantity=1, amount=20, status='completed')
        shop.add(order); shop.flush()
        sale=AfterSaleRequest(order_id=order.id, order_no=order.order_no, user_id=buyer.id, product_id=product.id, product_name=product.name, service_type='return', reason='隔离测试', status='pending')
        shop.add(sale); shop.commit()
        monkeypatch.setattr(settings,'SUPPORT_OPERATOR_ID',staff.id)
        monkeypatch.setattr(settings,'SUPPORT_BRIDGE_TOKEN','isolated-delivery-token')
        app=FastAPI(); app.include_router(bridge.router,prefix='/api')
        def get_test_db(): yield shop
        app.dependency_overrides[get_db]=get_test_db
        client=TestClient(app,client=('127.0.0.1',51000))
        monkeypatch.setenv('ECOMMERCE_BRIDGE_TOKEN','isolated-delivery-token')
        yield SimpleNamespace(shop=shop, db=tickets, buyer=buyer,staff=staff,sale=sale,client=client,engine=engines[1])
        client.close()
    for engine in engines: engine.dispose()


def ticket(ctx, number=1):
    t=models.Ticket(title='隔离工单',customer_name='测试',customer_email='test@example.invalid')
    ctx.db.add(t); ctx.db.flush()
    ctx.db.add(models.EcommerceTicket(ticket=t,after_sale_id=number,snapshot={'id':number,'status':'pending'}));ctx.db.commit()
    return t


def message(ctx,t,text='reply',ai=False):
    row=models.Message(ticket=t,role=models.MessageRole.AGENT,content=text,ai_model='isolated-model' if ai else None)
    ctx.db.add(row);ctx.db.commit();return row


def send(ctx, key='isolated-key',content='回复',ai=False):
    return ctx.client.post(f'/api/internal/support/after-sales/{ctx.sale.id}/messages',json={'client_message_id':key,'content':content,'ai_generated':ai},headers={'X-Support-Token':'isolated-delivery-token'})


def live_request(ctx):
    def request(path, body):
        response=ctx.client.post('/api/internal/support'+path,json=body,headers={'X-Support-Token':'isolated-delivery-token'})
        if response.status_code>=400:
            raise HTTPException(response.status_code,response.json()['detail'],headers={'X-Support-Error-Code':response.headers.get('x-support-error-code','')})
        return response.json()
    return request


@pytest.mark.parametrize('kind',['missing','disabled','customer'])
def test_invalid_operator_is_explicit_and_does_not_send(databases,monkeypatch,kind):
    ctx=databases
    if kind=='missing': monkeypatch.setattr(settings,'SUPPORT_OPERATOR_ID',999999)
    elif kind=='disabled': ctx.staff.status=0;ctx.shop.commit()
    else: monkeypatch.setattr(settings,'SUPPORT_OPERATOR_ID',ctx.buyer.id)
    response=send(ctx)
    assert response.status_code==503
    assert response.headers['x-support-error-code']=='operator_invalid'
    assert ctx.shop.query(AfterSaleMessage).count()==0


def test_valid_operator_idempotency_and_conflicting_duplicate(databases):
    ctx=databases
    first=send(ctx);second=send(ctx)
    assert first.status_code==second.status_code==200
    assert first.json()['id']==second.json()['id']
    assert ctx.shop.query(AfterSaleMessage).filter_by(sender_role='staff').count()<=1
    assert send(ctx,content='changed').status_code==409
    from app.models.support_bridge import SupportMessageDelivery
    assert ctx.shop.query(SupportMessageDelivery).count()==1


def test_authentication_not_bypassed(databases):
    ctx=databases
    response=ctx.client.post(f'/api/internal/support/after-sales/{ctx.sale.id}/messages',json={'client_message_id':'bad','content':'test'})
    assert response.status_code==403


def test_config_failure_does_not_block_newer_messages(databases,monkeypatch):
    ctx=databases;t=ticket(ctx);other=ticket(ctx,2)
    rows=[message(ctx,t,'first'),message(ctx,t,'second'),message(ctx,other,'other')]
    calls=[]
    def request(path,body):
        calls.append(body['content'])
        if body['content']=='first':raise HTTPException(503,'请配置有效的客服集成操作账号')
        return {'id':100+len(calls)}
    now=datetime(2026,1,1)
    queue.run(ctx.db,commerce.queue_replies,request,now=now)
    queue.run(ctx.db,commerce.queue_replies,request,now=now+timedelta(days=1))
    # A terminal failure is an audit record, not a permanent per-ticket lock.
    assert calls==['first','second','other']
    assert rows[0].delivery_status=='blocked' and rows[0].delivery_metadata['attempts']==1
    assert rows[1].delivery_status=='sent' and rows[2].delivery_status=='sent'


def test_backoff_fifo_and_success_updates_status(databases):
    ctx=databases;t=ticket(ctx);rows=[message(ctx,t,'first'),message(ctx,t,'second')];calls=[]
    def request(path,body):
        calls.append(body['content'])
        if len(calls)==1:raise HTTPException(503,'temporary unavailable')
        return {'id':100+len(calls)}
    now=datetime(2026,1,1)
    queue.run(ctx.db,commerce.queue_replies,request,now=now)
    assert rows[0].delivery_status=='retrying';assert calls==['first']
    queue.run(ctx.db,commerce.queue_replies,request,now=now+timedelta(seconds=7))
    assert calls==['first']
    queue.run(ctx.db,commerce.queue_replies,request,now=now+timedelta(seconds=8))
    assert calls==['first','first','second']
    assert all(r.delivery_status=='sent' for r in rows)


@pytest.mark.parametrize('status',[401,403,409,422,429,503])
def test_error_classification_and_bounded_retries(databases,status):
    ctx=databases;t=ticket(ctx);row=message(ctx,t);calls=[]
    def request(path,body): calls.append(body['client_message_id']);raise HTTPException(status,'isolated failure')
    now=datetime(2026,1,1)
    for i in range(12):queue.run(ctx.db,commerce.queue_replies,request,now=now+timedelta(hours=i))
    assert len(calls)==(6 if status in {429,503} else 1)
    assert len(set(calls))==1
    assert row.delivery_status==('blocked' if status in {401,403} else 'failed')
    assert row.ecommerce_delivery.retry_state.next_retry_at is None
    assert len(row.ecommerce_delivery.retry_state.history)>=2


def test_legacy_backlog_is_held_and_not_replayed(databases):
    ctx=databases;t=ticket(ctx);row=message(ctx,t)
    commerce.queue_replies(ctx.db,t.id)  # Old process wrote this row, no retry metadata.
    old_key=row.ecommerce_delivery.client_message_id
    def never(*args):pytest.fail('legacy message must not be resent')
    queue.run(ctx.db,commerce.queue_replies,never)
    assert row.delivery_status=='held' and row.ecommerce_delivery.client_message_id==old_key
    assert row.delivery_metadata['attempts']==0


def test_restart_persists_retry_and_key(databases):
    ctx=databases;t=ticket(ctx);row=message(ctx,t);row_id=row.id;now=datetime(2026,1,1)
    def failed(*args):raise HTTPException(503,'timeout')
    queue.run(ctx.db,commerce.queue_replies,failed,now=now)
    key=row.ecommerce_delivery.client_message_id
    ctx.db.close()
    with Session(ctx.engine) as restarted:
        calls=[]
        queue.run(restarted,commerce.queue_replies,lambda p,b:calls.append(b) or {'id':900},now=now+timedelta(seconds=8))
        assert calls[0]['client_message_id']==key
        assert restarted.get(models.Message,row_id).delivery_status=='sent'


def test_sent_but_ack_commit_fails_retries_same_key_without_duplicate(databases,monkeypatch):
    ctx=databases;t=ticket(ctx,ctx.sale.id);row=message(ctx,t,'only once',ai=True);original=ctx.db.commit;lost=[False]
    request=live_request(ctx)
    def fail_ack():
        if row.ecommerce_delivery and row.ecommerce_delivery.source_message_id and not lost[0]:
            lost[0]=True;raise RuntimeError('isolated commit failure')
        original()
    monkeypatch.setattr(ctx.db,'commit',fail_ack)
    now=datetime(2026,1,1)
    with pytest.raises(RuntimeError):queue.run(ctx.db,commerce.queue_replies,request,now=now)
    monkeypatch.setattr(ctx.db,'commit',original)
    assert row.ecommerce_delivery.source_message_id is None
    queue.run(ctx.db,commerce.queue_replies,request,now=now+timedelta(seconds=8))
    assert row.delivery_status=='sent'
    assert ctx.shop.query(AfterSaleMessage).filter_by(sender_role='assistant').count()==1


def test_ai_then_manual_preserves_order_and_handoff(databases):
    ctx=databases;t=ticket(ctx,ctx.sale.id)
    rows=[message(ctx,t,'AI',ai=True),message(ctx,t,'manual'),message(ctx,t,'obsolete AI',ai=True)]
    queue.run(ctx.db,commerce.queue_replies,live_request(ctx))
    assert [r.delivery_status for r in rows]==['sent','sent','failed']
    assert '人工' in rows[2].delivery_error
    assert [m.content for m in ctx.shop.query(AfterSaleMessage).order_by(AfterSaleMessage.id).all() if m.sender_role!='system']==['AI','manual']


def test_independent_ai_cannot_overtake_pending_support(databases,monkeypatch):
    ctx=databases
    conversation=support.for_after_sale(ctx.shop,ctx.sale)
    last=support.add_message(ctx.shop,conversation,'customer','question')
    ctx.shop.add(SupportAIRequest(request_key='isolated-request',conversation_id=conversation.id,last_message_id=last.id));ctx.shop.commit()
    monkeypatch.setattr(support,'delivery_ready',lambda c:False)
    with pytest.raises(HTTPException,match='未发送'):
        support.finish_ai(ctx.shop,conversation,'isolated-request','late AI','test-model')
    assert ctx.shop.query(AfterSaleMessage).filter_by(sender_role='assistant').count()==0
    monkeypatch.setattr(support,'delivery_ready',lambda c:True)
    support.finish_ai(ctx.shop,conversation,'isolated-request','late AI','test-model');ctx.shop.commit()
    assert ctx.shop.query(AfterSaleMessage).filter_by(sender_role='assistant').count()==1


def test_entrypoint_head_failure_does_not_block_other_ticket(databases,monkeypatch):
    ctx=databases;a=ticket(ctx);b=ticket(ctx,2)
    message(ctx,a,'first');message(ctx,b,'other');calls=[]
    def request(path,body):
        calls.append(body['content'])
        if body['content']=='first':raise HTTPException(503,'请配置有效的客服集成操作账号')
        return {'id':201}
    monkeypatch.setattr(commerce,'request',request)
    commerce.deliver_replies(ctx.db)
    assert calls==['first','other']


def test_entrypoint_invalid_config_not_retried_forever(databases,monkeypatch):
    ctx=databases;t=ticket(ctx);message(ctx,t);calls=[]
    def request(path,body):calls.append(body);raise HTTPException(503,'请配置有效的客服集成操作账号')
    monkeypatch.setattr(commerce,'request',request)
    commerce.deliver_replies(ctx.db);commerce.deliver_replies(ctx.db)
    assert len(calls)==1


def test_entrypoint_legacy_backlog_not_automatically_replayed(databases,monkeypatch):
    ctx=databases;t=ticket(ctx);message(ctx,t);commerce.queue_replies(ctx.db,t.id)
    calls=[];monkeypatch.setattr(commerce,'request',lambda p,b:calls.append(b) or {'id':202})
    commerce.deliver_replies(ctx.db)
    assert calls==[]


def test_readonly_gate_requires_token_and_never_flushes_queue(databases):
    from services.agent_model_bridge import router
    ctx=databases;t=ticket(ctx,ctx.sale.id);message(ctx,t)
    ctx.client.app.include_router(router)
    url=f'/api/internal/customer-delivery-state?after_sale_id={ctx.sale.id}'
    assert ctx.client.get(url).status_code==403
    before=ctx.db.query(models.EcommerceMessage).count()
    # Override the support router dependency with its own isolated session.
    from database import get_db as support_db
    def dependency():yield ctx.db
    ctx.client.app.dependency_overrides[support_db]=dependency
    result=ctx.client.get(url,headers={'X-Support-Token':'isolated-delivery-token'})
    assert result.status_code==200 and result.json()['ready'] is False
    assert ctx.db.query(models.EcommerceMessage).count()==before


def test_ack_reconciliation_updates_persistent_audit_status(databases):
    ctx=databases;t=ticket(ctx);row=message(ctx,t);now=datetime(2026,1,1)
    def request(*args):raise HTTPException(503,'lost acknowledgement')
    queue.run(ctx.db,commerce.queue_replies,request,now=now)
    row.ecommerce_delivery.source_message_id=777;row.ecommerce_delivery.error=None;ctx.db.commit()
    queue.run(ctx.db,commerce.queue_replies,lambda *a:pytest.fail('must not send an acknowledged message'),now=now)
    assert row.ecommerce_delivery.retry_state.status=='sent'


def test_outbox_survives_fresh_python_process(databases,tmp_path):
    import subprocess
    ctx=databases;path=tmp_path/'isolated-outbox.sqlite'
    engine=create_engine('sqlite:///'+path.as_posix());models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        standalone=SimpleNamespace(db=db);t=ticket(standalone);row=message(standalone,t)
        def failed(*a):raise HTTPException(503,'temporary outage')
        queue.run(db,commerce.queue_replies,failed,now=datetime(2026,1,1))
        row_id=row.id;key=row.ecommerce_delivery.client_message_id
    engine.dispose()
    code="""import sys
from datetime import datetime
sys.path.insert(0,sys.argv[1])
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
import models
from services import ecommerce_integration as commerce,delivery_queue as queue
with Session(create_engine('sqlite:///'+sys.argv[2])) as db:
    queue.run(db,commerce.queue_replies,lambda p,b:{'id':901},now=datetime(2026,1,2))
    row=db.get(models.Message,int(sys.argv[3]))
    assert row.delivery_status=='sent' and row.ecommerce_delivery.client_message_id==sys.argv[4]
"""
    result=subprocess.run([sys.executable,'-B','-c',code,str(SUPPORT_ROOT),path.as_posix(),str(row_id),key],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stderr


def test_model_completion_does_not_claim_queued_reply_was_delivered(databases,monkeypatch):
    from services import agent_model_bridge
    ctx=databases;t=ticket(ctx)
    last=models.Message(ticket=t,role=models.MessageRole.USER,content='isolated question')
    ctx.db.add(last);ctx.db.flush()
    ctx.db.add(models.AgentReplyRequest(id='isolated-model-request',ticket_id=t.id,last_message_id=last.id));ctx.db.commit()
    monkeypatch.setattr(commerce,'sync',lambda *a,**k:None)
    monkeypatch.setattr(agent_model_bridge,'generate_summary',lambda *a:SimpleNamespace(id=1))
    def request(*a):raise HTTPException(503,'请配置有效的客服集成操作账号')
    monkeypatch.setattr(commerce,'request',request)
    result=agent_model_bridge.complete(t.id,agent_model_bridge.ModelReply(request_id='isolated-model-request',content='isolated answer',model_name='test-model'),ctx.db)
    assert result['action']=='queued'
    assert '尚未确认送达' in result['steps'][-1]


@pytest.mark.parametrize('bad',[{}, {'id':0}, {'id':True}])
def test_invalid_delivery_ack_cannot_mark_sent(databases,bad):
    ctx=databases;t=ticket(ctx);row=message(ctx,t)
    queue.run(ctx.db,commerce.queue_replies,lambda *a:bad)
    assert row.delivery_status=='retrying' and row.ecommerce_delivery.source_message_id is None


def test_additive_schema_preserves_legacy_messages(databases):
    # Model startup create_all adds only the new table to an old schema.
    engine=create_engine('sqlite://')
    models.Base.metadata.create_all(engine,tables=[t for t in models.Base.metadata.sorted_tables if t.name!='ecommerce_outbox_state'])
    with Session(engine) as db:
        ctx=SimpleNamespace(db=db);t=ticket(ctx);row=message(ctx,t,'keep history')
        commerce.queue_replies(db,t.id);message_id=row.id;key=row.ecommerce_delivery.client_message_id
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        queue.run(db,commerce.queue_replies,lambda *a:pytest.fail('schema upgrade must not replay'))
        row=db.get(models.Message,message_id)
        assert row.content=='keep history' and row.delivery_status=='held'
        assert row.ecommerce_delivery.client_message_id==key
    engine.dispose()


def test_blocked_queue_stops_before_model_request_and_records_reason(databases,monkeypatch):
    import app.database as shop_database
    ctx=databases;conversation=support.for_after_sale(ctx.shop,ctx.sale)
    last=support.add_message(ctx.shop,conversation,'customer','question')
    ctx.shop.add(SupportAIRequest(request_key='paused-job',conversation_id=conversation.id,last_message_id=last.id));ctx.shop.commit()
    monkeypatch.setattr(shop_database,'SessionLocal',lambda:ctx.shop)
    monkeypatch.setattr(support,'delivery_ready',lambda c:False)
    monkeypatch.setattr(support,'prepare_ai',lambda *a:pytest.fail('must stop before preparing/calling model'))
    assert support._claim_ai_request('paused-job') is None
    job=ctx.shop.query(SupportAIRequest).filter_by(request_key='paused-job').one()
    assert '未送达' in job.error and '重试' in job.error


def test_persisted_rate_budget_covers_repeated_publish_cycles(databases):
    ctx=databases;t=ticket(ctx);calls=[];now=datetime(2026,1,1)
    for index in range(6):message(ctx,t,str(index))
    def request(path,body):calls.append(body);return {'id':500+len(calls)}
    queue.run(ctx.db,commerce.queue_replies,request,now=now)
    assert len(calls)==5
    message(ctx,ticket(ctx,2),'other')
    queue.run(ctx.db,commerce.queue_replies,request,now=now+timedelta(seconds=1))
    assert len(calls)==5
    queue.run(ctx.db,commerce.queue_replies,request,now=now+timedelta(seconds=8))
    assert len(calls)==7
