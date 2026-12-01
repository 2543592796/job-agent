from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.collect_jobs import collect
from backend.llm import ModelAgent
from backend.main import create_app


class CollectionTests(TestCase):
    def test_card_fields_and_unknowns(self):
        card = '''<article data-job-card><h3><a href="/jobs/11111111-1111-1111-1111-111111111111?returnTo=/jobs">后端开发工程师</a></h3>
            <ul aria-label="岗位要求"><li>硕士及以上</li></ul>
            <span><svg class="lucide lucide-map-pin"></svg><span>深圳市</span></span>
            <span data-deadline>2027年2月3日 截止</span>
            <span class="job-result-employer"><span title="测试单位">测试单位</span><span data-slot="badge">央企</span></span></article>'''
        page = '<main>' + card + card.replace('后端开发工程师', '会计') + '</main>'
        dataset = collect(page, 'offline fixture', datetime.now(timezone.utc))
        self.assertEqual(len(dataset.jobs), 1)
        job = dataset.jobs[0]
        self.assertEqual((job.category, job.city, job.recruiting), ('后端开发', '深圳市', '类型待核实'))
        self.assertEqual(job.requirements[0].degree_min, '硕士')
        self.assertEqual(job.deadline.isoformat(), '2027-02-03')
        self.assertEqual(job.status, 'unknown')
        self.assertFalse(job.requirements_reviewed)
        self.assertFalse(job.application_url)
        self.assertNotIn('returnTo', job.source_page)
        with self.assertRaisesRegex(ValueError, '公开岗位卡片'):
            collect('<main>学员登录</main>', 'offline fixture', datetime.now(timezone.utc))

    def test_direction_absent_from_real_snapshot_remains_a_hard_filter(self):
        data = Path(__file__).resolve().parents[1] / 'data' / 'technical-jobs.json'
        with TemporaryDirectory() as tmp, patch.object(ModelAgent, 'configured', return_value=None):
            with TestClient(create_app(data, Path(tmp) / 'test.sqlite')) as client:
                snapshot = client.get('/api/session').json()
                self.assertEqual(snapshot['data']['mode'], 'authorized')
                # This works for future snapshots that also contain backend jobs.
                reply = client.post('/api/chat', json={'message': '只找后端开发'}).json()
                self.assertEqual(reply['preferences']['role'], '后端开发')
                for rows in reply['results'].values():
                    for row in rows:
                        self.assertEqual(row['category'], '后端开发')
                        self.assertFalse(row['demo'])
                narrow = client.post('/api/chat', json={'message': '只看北京校招'}).json()
                self.assertIn(narrow['preferences']['city'], ('北京', '北京市'))
                self.assertEqual(narrow['preferences']['recruiting'], '校招')
