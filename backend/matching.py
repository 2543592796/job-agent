from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

from backend.llm import TIPS
from backend.resumes import evidence, normalize, similarity, vector

DEGREES = ['大专', '本科', '硕士', '博士']
LABELS = {'degree': '学历', 'major': '专业', 'graduation_year': '毕业年份', 'experience_years': '工作年限'}
SHANGHAI = ZoneInfo('Asia/Shanghai')
# 覆盖信息技术、工程制造、财经、文教传媒、医卫等多行业的岗位方向词表。
# key 即岗位方向（与岗位数据的 category 对齐），value 为该方向在简历/对话中常见的说法。
ROLE_KEYWORDS = {
    '后端开发': ('后端', '服务端', '后台开发', 'java', 'spring', 'golang', 'django', '微服务', '接口开发'),
    '前端开发': ('前端', 'web前端', '网页开发', 'vue', 'react', 'h5', '微信小程序', '客户端界面'),
    '移动开发': ('移动端', '安卓开发', 'android开发', 'ios开发', '鸿蒙开发', '移动端开发'),
    '全栈开发': ('全栈工程师', '前后端一体'),
    '算法研发': ('算法', '机器学习', '深度学习', '推荐算法', '计算机视觉', '自然语言处理', '搜索算法'),
    '大模型研发': ('大模型', 'llm', 'aigc', 'rag', '提示词工程', '生成式'),
    '数据分析': ('数据挖掘', '商业分析', '经营分析', '数据运营', '业务分析'),
    '数据工程': ('数据仓库', '数仓', 'etl', '大数据开发', 'hadoop', 'spark', 'flink'),
    '软件测试': ('测试', '测试开发', '质量保障', '自动化测试', '功能测试'),
    '运维': ('运维工程师', 'sre', 'devops', '系统运维', '云运维'),
    '网络安全': ('信息安全', '渗透测试', '等级保护', '安全运营'),
    '嵌入式软件': ('嵌入式', '固件开发', '单片机', '驱动开发', 'fpga'),
    '产品经理': ('产品', '产品设计', '需求分析', '产品专员', '产品运营'),
    '电气工程': ('电气', '电气设计', '电气自动化', '配电', 'plc', '电力系统'),
    '机械工程': ('机械', '机械设计', '机械结构', '数控', '模具设计', '设备工程', '机加工艺', '装配工艺'),
    '土木建筑': ('土木', '土木工程', '施工管理', '工程造价', '工程监理', '建筑学', '土建施工'),
    '化工材料': ('化工', '化学工程', '化工工艺', '材料研发', '高分子', '冶金工程', '化验分析'),
    '环境工程': ('环境工程', '环保工程', '水处理', '环境影响评价', '固废处理'),
    '生物医药': ('生物技术', '药物', '药学', '药理', '临床研究', '生物工程'),
    '医学护理': ('护理', '护士', '临床医学', '医学检验', '康复治疗'),
    '财务会计': ('会计', '财务', '审计', '出纳', '成本核算', '税务'),
    '金融投研': ('金融', '行业研究', '投资分析', '风险管理', '证券', '银行', '基金', '保险'),
    '人力资源': ('人力', '人事', '招聘', 'hrbp', '薪酬绩效', '员工关系'),
    '市场营销': ('市场', '营销', '品牌推广', '市场专员', '广告策划', '新媒体运营', '用户增长'),
    '销售': ('销售代表', '客户经理', '商务拓展', '渠道销售', '大客户销售'),
    '法务': ('法学', '法律', '法务专员', '法律事务', '合规', '律师'),
    '行政': ('行政', '行政管理', '文秘', '办公室文员', '后勤管理'),
    '供应链物流': ('供应链', '物流', '采购专员', '仓储管理', '关务'),
    '教师教育': ('教师', '老师', '教研', '课程设计', '讲师', '教育培训', '班主任'),
    '翻译外语': ('翻译', '日语', '英语翻译', '英语专业', '英语笔译', '口译', '笔译', '外贸业务'),
    '视觉设计': ('视觉传达', 'ui设计', '平面设计', '交互设计', '工业设计', '插画', '设计岗位', '设计类岗位'),
    '新闻传媒': ('新闻学', '内容编辑', '新媒体编辑', '记者', '内容策划', '传媒', '影视编导'),
}
ROLE_TERMS = tuple(ROLE_KEYWORDS)
ROLE_ALIASES = {role: tuple(word for word in words if word != role) for role, words in ROLE_KEYWORDS.items()}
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


def infer_role(text):
    """从简历或对话文本推断岗位方向；没有任何线索时返回空字符串。

    打分规则：命中的最长关键词优先（更具体），命中数量作为次要依据，
    避免「有 Java 但整体是销售」这类简历被单个词带偏。
    """
    if not text:
        return ''
    haystack = normalize(text)
    best_role, best_score = '', (0, 0)
    for role, words in ROLE_KEYWORDS.items():
        hits = [len(word) for word in (role, *words) if (token := normalize(word)) and token in haystack]
        if hits and (max(hits), len(hits)) > best_score:
            best_role, best_score = role, (max(hits), len(hits))
    return best_role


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


def answer(route, prefs, results, selected, demo, tips=(), cities=()):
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
    if cities and prefs.role:
        return lead + f"当前没有匹配岗位。「{prefs.role}」方向目前有岗位的城市：{'、'.join(cities[:6])}，可以说「只看{cities[0]}」或「城市不限」。"
    return lead + '当前筛选下没有匹配岗位，换个方向或城市试试，也可以直接告诉我你的期望城市和薪资。'
