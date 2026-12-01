import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from zipfile import BadZipFile

from docx.opc.exceptions import PackageNotFoundError
from fastapi import Cookie, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from lxml.etree import XMLSyntaxError
from pydantic import BaseModel, Field
from pypdf.errors import PdfReadError

from backend.domain import Dataset, Preferences, Profile
from backend.llm import ModelAgent
from backend.matching import Catalog
from backend.resumes import index_resume, read_resume
from backend.store import TTL, Sessions
from backend.workflow import CareerWorkflow

ROOT = Path(__file__).resolve().parent.parent
MAX_UPLOAD = 5 * 1024 * 1024
COOKIE = 'career_session'
SAMPLE = '''求职意向：北京校招后端开发
学历：本科
专业：计算机科学与技术
预计 2027 年毕业
工作年限：0 年
校园项目：使用 Python、FastAPI 和 SQL 开发课程查询服务，负责接口、数据库设计及自动化测试。
实习项目：使用 React 和 TypeScript 搭建数据看板，负责数据可视化与接口联调。'''


class ChatInput(BaseModel):
    message: str = Field(min_length=1, max_length=400)
    job_id: str | None = Field(default=None, max_length=64)
    allow_model: bool = False
    preferences: Preferences | None = None


class ResumeInput(BaseModel):
    text: str = Field(min_length=15, max_length=26_000)


class IntentInput(BaseModel):
    allow_model: bool = False


def create_app(dataset_path=None, db_path=None, model_agent=None):
    demo_dataset = ROOT / 'data/demo.json'
    fallback = demo_dataset if demo_dataset.exists() else ROOT / 'data/technical-jobs.json'
    dataset_path = Path(dataset_path or os.getenv('JOB_DATASET') or fallback)
    db_path = Path(db_path or os.getenv('AGENT_DB', ROOT / 'runtime/sessions.sqlite'))
    secure = os.getenv('SECURE_COOKIE', '0') == '1'
    catalog = Catalog(Dataset.model_validate_json(dataset_path.read_bytes()))
    sessions = Sessions(db_path)
    model_agent = model_agent or ModelAgent.configured(ROOT / '.model.local.json')

    workflow = CareerWorkflow(catalog, sessions, model_agent)

    @asynccontextmanager
    async def lifespan(_app):
        async def purge_expired():
            while True:
                await asyncio.to_thread(sessions.purge)
                await asyncio.sleep(300)

        cleanup = asyncio.create_task(purge_expired())
        try:
            yield
        finally:
            cleanup.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup

    api = FastAPI(title='职点迷津 API', version='0.1.0', lifespan=lifespan)

    api.state.career_workflow = workflow

    @api.middleware('http')
    async def response_policy(request: Request, call_next):
        length = request.headers.get('content-length', '')
        if request.url.path.startswith('/api/') and length.isdecimal() and int(length) > MAX_UPLOAD + 16384:
            response = JSONResponse({'detail': '上传内容超过 5 MB'}, status_code=413)
        else:
            response = await call_next(request)
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Frame-Options'] = 'DENY'
        return response

    @api.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        return JSONResponse({'detail': '输入格式或长度有误，请检查后重试'}, status_code=422)

    def update(token, mutate):
        return workflow.snapshot(workflow.change(token, mutate))

    def save_resume(token, parsed):
        return workflow.run(token, {'operation': 'import_resume', 'parsed_resume': parsed})

    @api.get('/api/health')
    def health():
        return {'status': 'ok', 'version': os.getenv('APP_VERSION', 'local'),
                'data_mode': catalog.dataset.mode, 'jobs': len(catalog.jobs), 'model_configured': model_agent is not None}

    @api.get('/api/session')
    def session(response: Response, career_session: str | None = Cookie(default=None)):
        state = sessions.load(career_session)
        if state is None:
            token, state = sessions.create()
            response.set_cookie(COOKIE, token, max_age=TTL, httponly=True, secure=secure, samesite='strict')
        return workflow.snapshot(state)

    @api.delete('/api/session', status_code=204)
    def clear(response: Response, career_session: str | None = Cookie(default=None)):
        sessions.delete(career_session)
        response.delete_cookie(COOKIE, httponly=True, secure=secure, samesite='strict')

    @api.post('/api/resume/file')
    def upload(file: UploadFile, career_session: str | None = Cookie(default=None)):
        if sessions.load(career_session) is None:
            raise HTTPException(401, '会话已过期，请刷新页面')
        content = file.file.read(MAX_UPLOAD + 1)
        if len(content) > MAX_UPLOAD:
            raise HTTPException(413, '文件超过 5 MB')
        try:
            parsed = read_resume(file.filename or '', content)
        except (ValueError, IndexError, KeyError, PdfReadError, BadZipFile, PackageNotFoundError, XMLSyntaxError) as exc:
            raise HTTPException(422, str(exc) if type(exc) is ValueError else '文件无法解析，请检查格式或粘贴文本') from exc
        return save_resume(career_session, parsed)

    @api.post('/api/resume/text')
    def paste(payload: ResumeInput, career_session: str | None = Cookie(default=None)):
        try:
            parsed = index_resume(payload.text)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return save_resume(career_session, parsed)

    @api.post('/api/resume/sample')
    def sample(career_session: str | None = Cookie(default=None)):
        return save_resume(career_session, index_resume(SAMPLE))

    @api.post('/api/resume/intent')
    def resume_intent(payload: IntentInput, career_session: str | None = Cookie(default=None)):
        return workflow.run(career_session, {'operation': 'resume_intent', 'allow_model': payload.allow_model})

    @api.put('/api/profile')
    def profile(payload: Profile, career_session: str | None = Cookie(default=None)):
        return update(career_session, lambda state: state.update(profile=payload.model_dump()))

    @api.put('/api/preferences')
    def preferences(payload: Preferences, career_session: str | None = Cookie(default=None)):
        return update(career_session, lambda state: state.update(preferences=payload.model_dump(), selected=None))

    @api.post('/api/chat')
    def chat(payload: ChatInput, career_session: str | None = Cookie(default=None)):
        message = payload.message.strip()
        if not message:
            raise HTTPException(422, '请输入问题')
        return workflow.run(career_session, {
            'operation': 'chat', 'question': message, 'job_id': payload.job_id,
            'draft': payload.preferences.model_dump() if payload.preferences else None,
            'allow_model': payload.allow_model,
        })

    dist = ROOT / 'frontend/dist'
    if (dist / 'index.html').is_file():
        api.mount('/assets', StaticFiles(directory=dist / 'assets'), name='assets')

        @api.get('/', include_in_schema=False)
        def home():
            return FileResponse(dist / 'index.html', headers={'Cache-Control': 'no-cache'})

    return api


app = create_app()
