import json
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import httpx
from docx import Document
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables.config import merge_configs
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError
from pypdf import PdfWriter

from backend.domain import Dataset, Preferences, Profile
from backend.llm import ModelAgent
from backend.main import SAMPLE, create_app
from backend.matching import Catalog, SHANGHAI, evaluate


DATA = Path(__file__).resolve().parent.parent / 'data/demo.json'
CONFIRMED = {'degree': '本科', 'major': '计算机科学与技术', 'graduation_year': 2027, 'experience_years': 0}


class AgentTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        with patch.object(ModelAgent, 'configured', return_value=None):
            self.app = create_app(DATA, self.directory / 'sessions.sqlite')
        self.client = self.enterContext(TestClient(self.app))
        self.client.get('/api/session').raise_for_status()

    def model_session(self, *replies):
        requests = []

        def handle(request):
            index = len(requests)
            requests.append(request)
            if index >= len(replies):
                return httpx.Response(500, json={'error': {'message': 'unexpected request'}})
            reply = replies[index]
            if isinstance(reply, int):
                return httpx.Response(reply, json={'error': {'message': 'provider unavailable'}})
            return httpx.Response(200, json={
                'object': 'chat.completion', 'id': 'test-completion', 'model': 'deepseek-flash', 'created': 1,
                'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {
                    'role': 'assistant', 'content': json.dumps(reply, ensure_ascii=False),
                }}],
            })

        http = self.enterContext(httpx.Client(transport=httpx.MockTransport(handle)))
        model = ModelAgent('https://api.deepseek.com', 'test-credential', 'deepseek-flash', http_client=http)
        app = create_app(DATA, self.directory / 'model.sqlite', model_agent=model)
        client = self.enterContext(TestClient(app))
        client.get('/api/session').raise_for_status()

        def verify_requests():
            self.assertEqual(len(requests), len(replies))
            for request in requests:
                self.assertEqual(str(request.url), 'https://api.deepseek.com/chat/completions')
                self.assertEqual(request.headers['authorization'], 'Bearer test-credential')
                body = json.loads(request.content)
                self.assertEqual(body['model'], 'deepseek-flash')
                self.assertEqual(body['thinking'], {'type': 'disabled'})

        self.addCleanup(verify_requests)
        return client, requests

    def test_parsed_hints_require_confirmation_before_ranking(self):
        upload = self.client.post('/api/resume/sample').json()
        self.assertEqual(upload['resume']['hints']['graduation_year']['value'], '2027')
        self.assertEqual(upload['results']['eligible'], [])
        state = self.client.put('/api/profile', json=CONFIRMED).json()
        self.assertIn('backend-bj', [j['id'] for j in state['results']['eligible']])
        backend = next(j for j in state['results']['eligible'] if j['id'] == 'backend-bj')
        self.assertTrue(any('FastAPI' in snippet for snippet in backend['evidence']))
        self.assertTrue(backend['demo'])
        self.assertFalse(backend['application_url'])

    def test_closed_and_inadequate_degree_are_not_recommended(self):
        results = self.client.put('/api/profile', json=CONFIRMED).json()['results']
        self.assertTrue({'research-bj', 'data-bj-closed'} <= {j['id'] for j in results['excluded']})
        self.assertIn('platform-bj', {j['id'] for j in results['review']})

    def test_condition_confirmation_is_scoped_to_one_job(self):
        def save(conditions):
            payload = {**CONFIRMED, 'confirmed_conditions': conditions}
            return self.client.put('/api/profile', json=payload).json()['results']
        self.assertIn('test-bj', [j['id'] for j in save(['wrong-id:可完成北京现场笔试'])['review']])
        self.assertIn('test-bj', [j['id'] for j in save(['test-bj:可完成北京现场笔试'])['eligible']])

    def test_chat_retains_preferences_and_selected_job(self):
        self.client.post('/api/resume/sample').raise_for_status()
        self.client.put('/api/profile', json=CONFIRMED).raise_for_status()
        self.client.post('/api/chat', json={'message': '帮我找校招岗位'}).raise_for_status()
        response = self.client.post('/api/chat', json={'message': '只看北京'}).json()
        self.assertEqual(response['preferences']['recruiting'], '校招')
        self.assertEqual(response['preferences']['city'], '北京')
        self.assertTrue(all(j['city'] == '北京' for j in response['results']['eligible']))
        self.client.post('/api/chat', json={'message': '这个岗位的条件是什么？', 'job_id': 'backend-bj'}).raise_for_status()
        followup = self.client.post('/api/chat', json={'message': '什么时候截止？'}).json()
        self.assertEqual(followup['selected'], 'backend-bj')
        self.assertIn('后端开发工程师', followup['messages'][-1]['text'])

    def test_sessions_are_isolated_and_deletion_invalidates_old_cookie(self):
        other = TestClient(self.app)
        self.addCleanup(other.close)
        response = self.client.post('/api/resume/sample')
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertIsNone(other.get('/api/session').json()['resume'])
        cookie = self.client.cookies.get('career_session')
        self.assertEqual(self.client.delete('/api/session').status_code, 204)
        self.client.cookies.set('career_session', cookie)
        self.assertEqual(self.client.put('/api/profile', json=CONFIRMED).status_code, 401)

    def test_txt_redaction_and_docx_table_extraction(self):
        resume = SAMPLE + '\n使用 Python 完成接口开发，联系邮箱：private@example.com'
        response = self.client.post('/api/resume/file', files={'file': ('resume.txt', resume.encode(), 'text/plain')})
        response.raise_for_status()
        found = self.client.put('/api/profile', json=CONFIRMED).json()
        self.assertNotIn('private@example.com', str(found))
        document = Document()
        row = document.add_table(rows=1, cols=2).rows[0]
        row.cells[0].text = '学历：本科'
        row.cells[1].text = '参与 Python 接口开发与自动化测试'
        stream = BytesIO()
        document.save(stream)
        word = self.client.post('/api/resume/file', files={'file': ('resume.docx', stream.getvalue())})
        self.assertEqual(word.json()['resume']['hints']['degree']['value'], '本科')
        self.assertEqual(word.json()['results']['eligible'], [])

    def test_empty_pdf_and_bad_upload_are_reported(self):
        writer = PdfWriter()
        writer.add_blank_page(420, 420)
        stream = BytesIO()
        writer.write(stream)
        response = self.client.post('/api/resume/file', files={'file': ('blank.pdf', stream.getvalue())})
        self.assertEqual(response.status_code, 422)
        self.assertIn('可用文字', response.json()['detail'])
        self.assertEqual(self.client.post('/api/resume/file', files={'file': ('bad.exe', b'bad')}).status_code, 422)

    def test_authorized_jobs_require_fresh_open_window_and_source(self):
        dataset = Dataset.model_validate_json(DATA.read_bytes())
        now = datetime(2026, 12, 1, 12, tzinfo=SHANGHAI)
        job = dataset.jobs[0].model_copy(update={'verified_at': now, 'application_url': 'https://recruit.example.org/apply'})
        profile = Profile.model_validate(CONFIRMED)
        self.assertEqual(evaluate(job, profile, False, now)[0], 'eligible')
        self.assertEqual(evaluate(job, profile, False, now + timedelta(days=8))[0], 'review')
        self.assertEqual(evaluate(job.model_copy(update={'deadline': now.date()}), profile, False, now)[0], 'review')
        self.assertEqual(evaluate(job.model_copy(update={'application_url': ''}), profile, False, now)[0], 'review')
        with self.assertRaises(ValidationError):
            Dataset.model_validate({**dataset.model_dump(), 'mode': 'authorized', 'authorization_reference': 'fixture'})

    def test_resume_intent_filters_jobs_and_cannot_confirm_eligibility(self):
        self.client.post('/api/resume/sample').raise_for_status()
        state = self.client.post('/api/resume/intent', json={}).json()
        self.assertEqual(state['preferences']['role'], '后端')
        self.assertEqual(state['preferences']['city'], '北京')
        self.assertEqual(state['results']['eligible'], [])
        confirmed = self.client.put('/api/profile', json=CONFIRMED).json()
        self.assertEqual([job['id'] for job in confirmed['results']['eligible']], ['backend-bj'])

    def test_model_receives_only_consented_excerpt_and_cannot_invent_filters(self):
        client, calls = self.model_session(
            {'intent': 'search', 'filters': {'role': '电气工程', 'city': '北京'}},
            {'summary': '候选岗位主要涉及内部平台接口开发，和服务端方向一致。', 'references': ['backend-bj']},
            {'intent': 'search', 'filters': {'city': '不存在的城市'}},
        )
        text = '求职意向：希望做服务端接口，邮箱 private@example.com\n姓名：测试人\n项目内容：只允许本地保存的项目原文'
        client.post('/api/resume/text', json={'text': text}).raise_for_status()
        client.post('/api/resume/intent', json={}).raise_for_status()
        recommendation = client.post('/api/chat', json={'message': '你好 帮我推荐岗位'}).json()
        self.assertEqual(calls, [])
        self.assertEqual(recommendation['messages'][-1]['intent'], 'search')
        self.assertIn('待补证岗位', recommendation['messages'][-1]['text'])
        self.assertEqual(recommendation['results']['eligible'], [])

        result = client.post('/api/resume/intent', json={'allow_model': True}).json()
        prompt = json.loads(calls[0].content)['messages'][1]['content']
        self.assertIn('服务端接口', prompt)
        self.assertNotIn('private@example.com', prompt)
        self.assertNotIn('项目原文', prompt)
        self.assertNotIn('测试人', prompt)
        self.assertTrue(result['messages'][-1]['model_assisted'])
        self.assertFalse(result['results']['eligible'])
        self.assertEqual(result['preferences']['role'], '后端')
        self.assertEqual(result['messages'][-1]['grounding']['sources'][0]['id'], 'backend-bj')
        self.assertNotIn('电气设计工程师', json.loads(calls[1].content)['messages'][1]['content'])
        result = client.post('/api/chat', json={'message': '只看上海', 'allow_model': True}).json()
        self.assertEqual(result['preferences']['city'], '上海')
        self.assertFalse(result['messages'][-1]['model_assisted'])

    def test_explicit_role_and_pending_dropdown_apply_across_result_groups(self):
        state = self.client.post('/api/chat', json={'message': '帮我推荐岗位', 'preferences': {'role': '后端'}}).json()
        self.assertEqual(state['preferences']['role'], '后端')
        self.assertEqual({job['id'] for rows in state['results'].values() for job in rows}, {'backend-bj', 'backend-hz-intern'})
        state = self.client.post('/api/chat', json={'message': '只看广州'}).json()
        self.assertEqual((state['preferences']['role'], state['preferences']['city']), ('后端', '广州'))
        self.assertFalse(any(state['results'].values()))
        state = self.client.post('/api/chat', json={'message': '方向不限'}).json()
        self.assertEqual([job['id'] for job in state['results']['review']], ['electrical-gz'])

    def test_role_match_is_not_inferred_from_skill_mentions(self):
        dataset = Dataset.model_validate_json(DATA.read_bytes())
        electrical = next(job for job in dataset.jobs if job.id == 'electrical-gz')
        electrical.skills.append('了解后端开发')
        results = Catalog(dataset).search(Profile(), Preferences(role='后端'), None)
        self.assertEqual({job['id'] for job in results['review']}, {'backend-bj', 'backend-hz-intern'})

    def test_model_only_sees_retrieved_candidates_and_must_cite_them(self):
        client, calls = self.model_session(
            {'intent': 'help'},
            {'summary': '这个岗位的工作与接口开发有直接关联。', 'references': ['electrical-gz']},
        )
        state = client.post('/api/chat', json={'message': '我想做后端开发', 'allow_model': True}).json()
        self.assertEqual(state['preferences']['role'], '后端')
        self.assertEqual(state['messages'][-1]['intent'], 'search')
        self.assertNotIn('grounding', state['messages'][-1])
        prompt = json.loads(calls[-1].content)['messages'][1]['content']
        self.assertIn('backend-bj', prompt)
        self.assertNotIn('electrical-gz', prompt)

    def test_provider_failure_keeps_local_matches(self):
        client, _ = self.model_session(503, 429)
        response = client.post('/api/chat', json={'message': '我想做后端开发', 'allow_model': True})
        response.raise_for_status()
        state = response.json()
        matches = {job['id'] for rows in state['results'].values() for job in rows}
        self.assertEqual(matches, {'backend-bj', 'backend-hz-intern'})
        reply = state['messages'][-1]
        self.assertFalse(reply['model_assisted'])
        self.assertNotIn('grounding', reply)
        self.assertEqual(client.get('/api/session').json()['messages'][-1], reply)

    def test_replacing_resume_during_planning_discards_stale_turn(self):
        client, _ = self.model_session()
        client.post('/api/resume/sample').raise_for_status()

        def replace_during_plan(*args):
            replacement = {'text': '求职意向：广州电气工程师\n参与电气制图与电路设计。'}
            client.post('/api/resume/text', json=replacement).raise_for_status()

        with patch.object(ModelAgent, 'plan', side_effect=replace_during_plan):
            stale = client.post('/api/resume/intent', json={'allow_model': True})
        self.assertEqual(stale.status_code, 409)
        current = client.get('/api/session').json()
        self.assertIn('广州', current['resume']['intent_excerpt'])
        self.assertEqual(current['messages'], [])

    def test_graph_routes_import_retrieval_and_consented_generation(self):
        client, _ = self.model_session(
            {'summary': '该岗位的接口开发职责与求职方向相关。', 'references': ['backend-bj']},
            {'intent': 'search', 'filters': {'city': '广州'}},
        )
        visited = []
        chat_models = []

        class RouteObserver(BaseCallbackHandler):
            def on_chain_start(self, serialized, inputs, *, metadata=None, name=None, **kwargs):
                if name and not name.startswith('__') and name == (metadata or {}).get('langgraph_node'):
                    visited.append(name)

            def on_chat_model_start(self, serialized, messages, *, metadata=None, **kwargs):
                chat_models.append((metadata or {}).get('langgraph_node'))

        observer = RouteObserver()
        invoke = CompiledStateGraph.invoke

        def observe(graph, inputs, config=None, **kwargs):
            config = merge_configs(config, {'callbacks': [observer]})
            return invoke(graph, inputs, config, **kwargs)

        with patch.object(CompiledStateGraph, 'invoke', observe):
            client.post('/api/resume/sample').raise_for_status()
            self.assertIn('store_resume', visited)
            visited.clear()
            client.post('/api/resume/intent', json={}).raise_for_status()
            self.assertEqual(visited, ['prepare', 'retrieve_and_reply'])
            self.assertEqual(chat_models, [])

            visited.clear()
            response = client.post('/api/chat', json={'message': '帮我推荐岗位', 'allow_model': True})
            response.raise_for_status()
            self.assertEqual(visited, ['prepare', 'retrieve_and_reply', 'generate_grounding', 'attach_grounding'])
            self.assertEqual(chat_models, ['generate_grounding'])
            reply = response.json()['messages'][-1]
            self.assertEqual([s['id'] for s in reply['grounding']['sources']], ['backend-bj'])

            visited.clear()
            response = client.post('/api/chat', json={'message': '只看广州', 'allow_model': True})
            response.raise_for_status()
            self.assertFalse(any(response.json()['results'].values()))
            self.assertEqual(visited, ['prepare', 'plan_intent', 'retrieve_and_reply'])
            self.assertEqual(chat_models, ['generate_grounding', 'plan_intent'])
