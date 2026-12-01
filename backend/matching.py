from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

from backend.llm import TIPS
from backend.resumes import evidence, normalize, similarity, vector

DEGREES = ['大专', '本科', '硕士', '博士']
LABELS = {'degree': '学历', 'major': '专业', 'graduation_year': '毕业年份', 'experience_years': '工作年限'}
SHANGHAI = ZoneInfo('Asia/Shanghai')
ROLE_TERMS = ('前端', '后端', '全栈', '数据分析', '数据工程', '嵌入式', '软件测试', '算法', '电气', '产品', '运营', '安全', '运维')
ROLE_ALIASES = {'后端': ('服务端', '后台开发'), '前端': ('客户端界面', '网页开发'), '软件测试': ('测试开发', '质量保障')}
SALARY_K = re.compile(r'(\d+(?:\.\d+)?)\s*[kK千]')
SALARY_WAN = re.compile(r'(\d+(?:\.\d+)?)\s*万')


def salary_floor(text):
    """解析岗位薪资描述的下限，统一折算成月薪（元）。无法解析返回 None。"""
    if not text:
        return None
    compact = text.replace(' ', '').replace('，', ',')
    day = re.search(r'(\d+(?:\.\d+)?)-\d+(?:\.\d+)?元/天', compact)
    if day:
        return float(day.group(1)) * 21
    month_k = re.search(r'(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)[kK]', compact)
    if month_k:
        return float(month_k.group(1)) * 1000
    year_wan = re.search(r'(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)万/年', compact)
    if year_wan:
        return float(year_wan.group(1)) * 10000 / 12
    return None


def salary_intent(message):
    """从自然语言里识别期望月薪下限。"""
    match = SALARY_K.search(message)
    if match:
        return int(float(match.group(1)) * 1000)
    match = SALARY_WAN.search(message)
    if match:
        return int(float(match.group(1)) * 10000)
    return None


def matches_role(role, title, category):
    terms = (role, *ROLE_ALIASES.get(role, ()))
    return any(normalize(term) in normalize(title) or normalize(term) in normalize(category) for term in terms)


def evaluate(job, profile, demo, now):
    """只拦截已经关闭或截止的岗位；个人信息缺省时不再阻断推荐。

    岗位要求作为信息展示给用户，由用户自行判断，不作为推荐的硬门槛。
    """
    today = now.astimezone(SHANGHAI).date()
    if job.status == 'closed' or (job.deadline and job.deadline < today):
        return 'excluded', [{'label': '报名窗口', 'state': 'fail', 'detail': '岗位已关闭或截止日期已过'}]
    checks = [{'label': req.label, 'state': 'pass', 'detail': '岗位要求，请自行核对'} for req in job.requirements]
    return 'eligible', checks


class Catalog:
    def __init__(self, dataset):
        self.dataset = dataset
        self.demo = dataset.mode == 'demo'
        self.jobs = {job.id: job for job in dataset.jobs}
        self.vectors = {
            job.id: vector(' '.join([job.title, job.category, job.description, *job.skills]))
            for job in dataset.jobs
        }

    def options(self):
        options = {field: sorted({getattr(job, field) for job in self.jobs.values()})
                   for field in ('category', 'city', 'recruiting', 'employer_type')}
        options['recruiting'] = ['校招', '实习', '社招']
        # An explicit direction still constrains search when today's catalog has no matching jobs.
        options['role'] = sorted(set(ROLE_TERMS).union(options['category']))
        return options

    def search(self, profile, prefs, resume, now=None):
        results = {key: [] for key in ('eligible', 'review', 'excluded')}
        chunks = resume['chunks'] if resume else []
        now = now or datetime.now(SHANGHAI)
        for job in self.jobs.values():
            if prefs.city and normalize(prefs.city.removesuffix('市')) != normalize(job.city.removesuffix('市')):
                continue
            if any(getattr(prefs, field) and normalize(getattr(prefs, field)) != normalize(getattr(job, field))
                   for field in ('recruiting', 'employer_type')):
                continue
            if prefs.role and not matches_role(prefs.role, job.title, job.category):
                continue
            if prefs.salary_min:
                floor = salary_floor(job.salary)
                if floor is not None and floor < prefs.salary_min:
                    continue
            state, checks = evaluate(job, profile, self.demo, now)
            citations = evidence(chunks, self.vectors[job.id])
            score = citations[0][0] if citations else 0
            row = job.model_dump(mode='json', exclude={'requirements', 'requirements_reviewed'})
            row.update(state=state, checks=checks, evidence=[snippet for _, snippet in citations], demo=self.demo)
            results[state].append((score, row))
        return {key: [row for _, row in sorted(rows, key=lambda pair: (-pair[0], pair[1]['id']))[:12]]
                for key, rows in results.items()}


def question_intent(message, selected):
    if selected:
        if '截止' in message or '什么时候' in message:
            return 'deadline'
        if '链接' in message or '如何报名' in message:
            return 'application'
        if any(word in message for word in ('报名', '条件', '适合', '为什么', '这个')):
            return 'eligibility'
    if any(word in message for word in ('简历', '准备', '面试')) and not any(word in message for word in ('找', '推荐', '筛选')):
        return 'advice'
    if any(word in message for word in ('岗位', '推荐', '找', '筛选', '匹配', '只看', '改成', '换', '校招', '实习', '社招', '不限')):
        return 'search'
    return 'help'


def answer(route, prefs, results, selected, demo, tips=()):
    if route in {'eligibility', 'deadline', 'application'} and not selected:
        return '请先在岗位卡片点「追问这个岗位」，我会用该岗位的条件和来源回答。'
    if route in {'eligibility', 'deadline', 'application'}:
        job = selected
        if route == 'deadline':
            return f"{job['title']}：{next(check['detail'] for check in job['checks'] if check['label'] == '报名窗口')}。"
        if route == 'application':
            return '这是合成演示岗位，没有报名入口。' if demo else '请在该岗位的证据卡片打开原始报名页，并在提交前核对公告。'
        pending = [check['label'] for check in job['checks'] if check['state'] != 'pass']
        if pending:
            return f"{job['title']}已关闭或截止，暂不推荐。"
        suffix = f"简历相关片段：{job['evidence'][0]}" if job['evidence'] else '简历索引中目前没有召回相关片段。'
        return f"{job['title']}的岗位要求在卡片中列出，请对照原公告核对。{suffix}"

    if route == 'advice':
        if tips:
            return '\n'.join(TIPS[key] for key in dict.fromkeys(tips))
        return '先选定一个岗位方向。将最相关的项目放在前面，逐条写清你负责的工作、使用的方法和可核实的结果。上传或粘贴简历后，我会在结果卡片显示召回的原文片段，方便你核对。'
    if route == 'help':
        return '我可以按岗位方向、城市和招聘类型筛选，解释报名条件，或给出简历准备建议。可以先问「帮我找校招岗位」，再说「只看北京」。'
    criteria = '、'.join(filter(None, [prefs.role, prefs.city, prefs.recruiting, prefs.employer_type,
                                       f'月薪 {prefs.salary_min // 1000}K 以上' if prefs.salary_min else ''])) or '不限方向和地区'
    lead = '按' + criteria + '筛选。'
    if results['eligible']:
        titles = '、'.join(job['title'] for job in results['eligible'][:3])
        return lead + f"为你找到 {len(results['eligible'])} 个{'示例' if demo else ''}岗位：{titles}。点开岗位可查看岗位要求和简历证据。"
    return lead + '当前筛选下没有匹配岗位，换个方向或城市试试，也可以直接告诉我你的期望城市和薪资。'
