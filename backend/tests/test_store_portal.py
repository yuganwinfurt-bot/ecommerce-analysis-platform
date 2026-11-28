"""Isolated tests for public catalog and one-use buyer session authorization."""
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.api import store_portal as portal
from app.database import Base
from app.dependencies.auth import get_db
from app.models import User, Product
from app.models.platform_log import PlatformLog
from app.common.exceptions import BusinessException, business_exception_handler
from app.utils.jwt import create_access_token

@pytest.fixture()
def shop(tmp_path):
    engine=create_engine('sqlite:///'+str(tmp_path/'store.db'),connect_args={'check_same_thread':False})
    Base.metadata.create_all(engine)
    sessions=sessionmaker(engine)
    with sessions() as db:
        admin=User(username='admin-test',name='Admin',password='not-a-real-password',role='admin',status=1)
        buyer=User(username='buyer-test',name='Buyer',password='not-a-real-password',role='customer',status=1)
        product=Product(name='Public product',category='Category',description='Public description',price=20,stock=3,shelf_status='on_sale',review_status='normal')
        db.add_all([admin,buyer,product]);db.commit();admin_id,buyer_id=admin.id,buyer.id
    def database():
        with sessions() as db:yield db
    app=FastAPI();app.include_router(portal.router,prefix='/api');app.dependency_overrides[get_db]=database
    app.add_exception_handler(BusinessException,business_exception_handler)
    with portal._lock:portal._tickets.clear()
    with TestClient(app) as client:
        yield SimpleNamespace(client=client,sessions=sessions,admin={'Authorization':'Bearer '+create_access_token(admin_id)},buyer={'Authorization':'Bearer '+create_access_token(buyer_id)},buyer_id=buyer_id)
    engine.dispose()

def grant(shop):
    response=shop.client.post(f'/api/store/handoff/users/{shop.buyer_id}',headers=shop.admin)
    assert response.status_code==200
    return response.json()['data']['ticket']

def test_catalog_is_public_but_personal_endpoints_are_not_exposed(shop):
    response=shop.client.get('/api/store/catalog')
    assert response.status_code==200
    item=response.json()['data']['list'][0]
    assert item['name']=='Public product' and item['stock']==3
    assert not {'buyer_user_id','password','username','token'} & item.keys()
    assert shop.client.post(f'/api/store/handoff/users/{shop.buyer_id}').status_code==401
    assert shop.client.post(f'/api/store/handoff/users/{shop.buyer_id}',headers=shop.buyer).json()['code']==403

def test_grant_is_one_use_and_audit_contains_no_credentials(shop):
    ticket=grant(shop)
    result=shop.client.post('/api/store/handoff/exchange',json={'ticket':ticket})
    assert result.status_code==200 and result.json()['data']['user']['id']==shop.buyer_id
    assert shop.client.post('/api/store/handoff/exchange',json={'ticket':ticket}).json()['code']==401
    with shop.sessions() as db:
        rows=db.query(PlatformLog).all()
        assert len(rows)==2
        assert all(ticket not in (row.after_value or '') and result.json()['data']['token'] not in (row.after_value or '') for row in rows)

def test_expired_or_disabled_grant_cannot_create_a_session(shop,monkeypatch):
    now=[100.0];monkeypatch.setattr(portal,'time',SimpleNamespace(monotonic=lambda:now[0]))
    ticket=grant(shop);now[0]=161.0
    assert shop.client.post('/api/store/handoff/exchange',json={'ticket':ticket}).json()['code']==401
    ticket=grant(shop)
    with shop.sessions() as db:
        db.get(User,shop.buyer_id).status=0;db.commit()
    assert shop.client.post('/api/store/handoff/exchange',json={'ticket':ticket}).json()['code']==403

def test_concurrent_exchange_has_only_one_success(shop):
    ticket=grant(shop)
    def exchange(_):return shop.client.post('/api/store/handoff/exchange',json={'ticket':ticket}).json()['code']
    with ThreadPoolExecutor(max_workers=2) as pool:codes=list(pool.map(exchange,range(2)))
    assert sorted(codes)==[200,401]
