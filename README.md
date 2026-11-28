# 电商分析平台

面向管理员与运营人员的交易管理和自然语言分析应用。Vue 3 后台与独立优选商城共享本仓库的 FastAPI 后端、SQLAlchemy 业务模型和 MySQL；两套页面保持独立定位。

## 已实现能力

- 商品、分类、品牌、多规格、库存和上下架；订单、物流、评价和售后。
- 优惠券、拼团、通知、反馈、平台配置、操作日志及运营角色权限。
- 自然语言查询由模型规划证据范围与只读 SQL，经字段/表/函数及结果数量限制后执行。
- LangGraph 组织查询、检索、证据、诊断与审批；MCP 暴露只读查询工具。
- 需确认的业务操作通过同一工作人员的确认流程执行；普通查询不自动触发报告或风险操作。
- 对接客服会话、真实售后状态及脱敏 RAG 业务快照。

## 目录与依赖

```text
backend/app/api/             认证、交易、商城运营、客服桥接、语义接口
backend/app/services/        事务、权限、库存、模型与审批
backend/app/agent/           模型查询规划和 LangGraph
backend/app/mcp_server/      MCP stdio 查询工具
backend/data/                行政区参考与可选演示种子代码
backend/tests/               业务、权限、SQL、并发和联动测试
frontend/src/                Vue 3 / Element Plus 运营后台
```

保留 [LITEMALL-NOTICE.txt](LITEMALL-NOTICE.txt) 的资料来源说明。仓库不包含数据库、上传图片、向量库或真实凭据。

## 本地启动

Python 依赖见 backend/requirements.txt；Node 版本遵循 frontend/package.json。先创建自用 MySQL 数据库，并首次根据 backend/.env.example 填写 DATABASE_URL、长随机 JWT 密钥及所需集成配置。已有数据库和配置不要重新初始化。

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

另开终端：

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 35173 --strictPort
```

API 文档在 8001/docs。启动会建立缺失表及兼容字段，不会创建一个可公开使用的通用管理员口令。全新空库的首个管理员需要由维护者使用自选凭据创建；现有库直接使用其原账号。普通买家注册不能得到管理员权限。

只在全新数据库已建表、且 users 表为空时，可在 backend 的 Python 交互环境中创建首个管理员；口令通过 getpass 输入，不写入文件或命令历史：

```python
from getpass import getpass
from app.database import SessionLocal
from app.models import User
from app.schemas.user import UserCreateRequest
from app.services.user_service import hash_password
db = SessionLocal()
assert db.query(User).count() == 0, "Existing users: stop initialization"
name = input("New admin username: ").strip()
password = getpass("New admin password: ")
UserCreateRequest(username=name, password=password)
db.add(User(username=name, name=name, password=hash_password(password), role="admin", status=1))
db.commit()
db.close()
```

## 跨应用配置

| 配置 | 对应服务 |
|---|---|
| SUPPORT_API_URL / SUPPORT_BRIDGE_TOKEN | 客服 API 与双方一致的桥接令牌 |
| AGENT_SERVICE_URL | Agent 的受保护模型中继 |
| RAG_BASE_URL / RAG_SYNC_TOKEN | RAG API 与电商集成令牌 |
| DATABASE_URL / JWT_SECRET_KEY | 自备 MySQL 与电商认证 |

优选商城默认 36173，后台 35173，电商 API 8001；客服 API 8002、Agent 8020、RAG API 8000。管理员的买家授权使用一次性票据。后台与买家的 Token、请求世代及退出处理分离。

RAG 同步使用稳定业务记录 ID，过滤凭据与个人信息；精确实时状态仍以电商数据库为准。客服自动回复和聊天结束均不能代替售后审核。模拟支付/退款不会真实扣款。

## 测试与部署边界

```powershell
cd backend
python -m pytest tests -q
# 在 frontend 中：npm test；npm run build
```

测试前必须把 DATABASE_URL 指向隔离数据库，并隔离向量目录和服务端口；不能只换测试端口。当前后端 235 项测试已核对通过；另有真实下单、售后、拼团、权限与浏览器验收。

Linux 部署按实际进程与代理配置，前端 base/API 前缀需要一致。原集合的 Compose 文件依赖父目录构建上下文，不属于本仓库的独立运行命令。本仓库采用以上手动启动方式，跨项目服务分别按对应仓库配置。

[优选商城](https://github.com/yuganwinfurt-bot/customer-store) · [客服系统](https://github.com/yuganwinfurt-bot/ai-customer-service-agent) · [集合索引](https://github.com/yuganwinfurt-bot/one-project)
