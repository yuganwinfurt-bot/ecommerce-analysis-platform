"""Public product discovery and administrator-authorized buyer session handoff.

Existing authenticated commerce endpoints and transaction rules stay in place.
"""
import secrets
import threading
import time
from fastapi import APIRouter, Query, Response as HttpResponse
from pydantic import BaseModel, Field
from app.common.exceptions import BusinessException
from app.common.response import Response
from app.dependencies.auth import CurrentAdmin, DbSession
from app.models.mall import MallContent
from app.models.product import Product
from app.models.user import User
from app.schemas.auth import LoginResponse
from app.schemas.user import UserResponse
from app.services import ecommerce_service, mall_service as svc
from app.services.platform_log_service import record_changes
from app.utils.jwt import create_access_token

router=APIRouter(prefix='/store',tags=['优选商城入口'])
_tickets:dict[str,tuple[int,int,float]]={}
_lock=threading.Lock()

@router.get('/catalog')
def catalog(db:DbSession,page:int=Query(1,ge=1),page_size:int=Query(12,ge=1,le=100),keywords:str|None=Query(None,max_length=100),category:str|None=Query(None,max_length=100),sort_by:str=Query('default',pattern='^(default|price_asc|price_desc|sales_asc|sales_desc)$')):
    # The existing storefront projection contains product information and aggregate
    # sales/review counts only, never order IDs, buyer identities or personal data.
    return Response.success(data=ecommerce_service.list_storefront_products(db,page,page_size,keywords,category,sort_by))

@router.get('/portal')
def portal(db:DbSession):
    kinds=('ads','topics','keywords','faqs','notices','brands','coupons','group-rules')
    result={kind:[] for kind in kinds}
    for entry in db.query(MallContent).filter(MallContent.kind.in_(kinds),MallContent.enabled.is_(True)).order_by(MallContent.sort_order,MallContent.id.desc()):
        if not svc.active(entry):continue
        if entry.kind=='notices' and entry.data.get('audience','all') not in ('all','customer'):continue
        result[entry.kind].append(svc.content_data(db,entry))
    shop=svc.settings_data(db,'mall')
    result.update(shop={k:shop.get(k) for k in ('name','description','phone','email')},shipping=svc.settings_data(db,'shipping'),order=svc.settings_data(db,'order'))
    return Response.success(data=result)

@router.get('/topics/{topic_id}')
def topic(topic_id:int,db:DbSession):
    entry=db.query(MallContent).filter_by(id=topic_id,kind='topics').first()
    if not entry or not entry.enabled or not svc.active(entry):raise BusinessException(message='专题已下线',code=404)
    rows=db.query(Product).filter(Product.id.in_(entry.data.get('product_ids',[])),Product.shelf_status=='on_sale',Product.review_status=='normal').all()
    return Response.success(data={'list':[dict(id=p.id,name=p.name,description=p.description,price=float(p.price),stock=p.stock,has_variants=bool(p.variants),image_url=p.image_url) for p in rows]})

@router.post('/handoff/users/{user_id}')
def issue_handoff(user_id:int,admin:CurrentAdmin,db:DbSession,response:HttpResponse):
    user=db.query(User).filter_by(id=user_id,status=1,role='customer').first()
    if not user:raise BusinessException(message='只能授权登录启用的买家账号',code=403)
    ticket=secrets.token_urlsafe(32)
    # A short-lived opaque ticket is held in this worker's memory. Restarting the
    # local single-worker service invalidates pending tickets rather than tokens.
    record_changes(db,admin,'买家会话',user.username,[('授权登录',None,'一次性授权（60秒内有效）')],verb='创建了')
    db.commit()
    now=time.monotonic()
    with _lock:
        for k in list(_tickets):
            if _tickets[k][2]<=now:del _tickets[k]
        if len(_tickets)>=1024:raise BusinessException(message='授权请求过多，请稍后再试',code=429)
        _tickets[ticket]=(user.id,admin.id,now+60)
    response.headers['Cache-Control']='no-store'
    return Response.success(data={'ticket':ticket,'expires_in':60})

class Exchange(BaseModel):
    ticket:str=Field(min_length=32,max_length=100)

@router.post('/handoff/exchange')
def exchange_handoff(payload:Exchange,db:DbSession,response:HttpResponse):
    with _lock:grant=_tickets.pop(payload.ticket,None)
    if not grant or grant[2]<=time.monotonic():raise BusinessException(message='授权已失效或已使用，请从后台重新打开',code=401)
    user=db.query(User).filter_by(id=grant[0],status=1,role='customer').first()
    actor=db.query(User).filter_by(id=grant[1],status=1,role='admin').first()
    if not user or not actor:raise BusinessException(message='授权账号状态已变更，请重新验证',code=403)
    record_changes(db,actor,'买家会话',user.username,[('授权兑换',None,'一次性授权已兑换')],verb='登录了')
    db.commit()
    response.headers['Cache-Control']='no-store'
    return Response.success(data=LoginResponse(token=create_access_token(user.id),user=UserResponse.from_user(user)))
