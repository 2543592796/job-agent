import re
import secrets
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from typing_extensions import TypedDict

from backend.domain import Preferences, Profile
from backend.llm import Plan
from backend.matching import ROLE_ALIASES, answer, question_intent, salary_intent

FILTER_ALIASES = {
    'role': ROLE_ALIASES,
    'recruiting': {'校招': ('应届生招聘', '毕业生招聘', '校园招聘'), '社招': ('社会招聘',)},
}
DIRECT_RECOMMEND = re.compile(r'(?:你好[，,！!\s]*)?(?:请\s*)?(?:帮我\s*)?推荐(?:一些|几个)?(?:合适的)?岗位[。！!？?\s]*')
AMBIGUOUS_ROLE = re.compile(r'不考虑|不想|不希望|不接受|不要|不看|不是|排除|除了|或者|或是')
COMMON_CITIES = ('北京', '上海', '广州', '深圳', '杭州', '成都', '武汉', '南京', '西安', '重庆',
                 '天津', '苏州', '青岛', '郑州', '长沙', '合肥')


def preference_updates(message, options):
    updates = {}
    clears = {'role': '岗位', 'city': '城市', 'recruiting': '类型', 'employer_type': '单位性质'}
    if any(word in message for word in ('清空筛选', '重置筛选', '全部不限')):
        return Preferences().model_dump()
    for name, kind in clears.items():
        labels = (kind, '方向') if name == 'role' else (kind,)
        if any(f'{label}不限' in message or f'不限{label}' in message for label in labels):
            updates[name] = ''
            continue
        if name == 'role' and AMBIGUOUS_ROLE.search(message):
            continue
        for choice in sorted(options[name], key=len, reverse=True):
            alias = choice.removesuffix('市') if name == 'city' else choice
            aliases = (alias, *FILTER_ALIASES.get(name, {}).get(choice, ()))
            if any(term and term in message for term in aliases):
                updates[name] = choice
                break
    if 'city' not in updates and not AMBIGUOUS_ROLE.search(message):
        for city in COMMON_CITIES:
            if city in message:
                updates['city'] = city
                break
    if any(word in message for word in ('薪资不限', '不限薪资', '薪资都行', '工资都行')):
        updates['salary_min'] = None
    elif not AMBIGUOUS_ROLE.search(message):
        salary = salary_intent(message)
        if salary:
            updates['salary_min'] = salary
    return updates


@dataclass(frozen=True)
class SessionContext:
    token: str | None


class Turn(TypedDict, total=False):
    operation: Literal['chat', 'resume_intent', 'import_resume']
    question: str
    job_id: str | None
    draft: dict | None
    allow_model: bool
    parsed_resume: dict
    resume_revision: str | None
    explicit: dict
    direct_recommend: bool
    plan_preferences: dict
    has_selected: bool
    plan: Plan | None
    response: dict
    message_id: str
    can_explain: bool
    grounding: dict | None


class CareerWorkflow:
    def __init__(self, catalog, sessions, model_agent):
        self.catalog = catalog
        self.options = catalog.options()
        self.sessions = sessions
        self.model = model_agent
        builder = StateGraph(Turn, context_schema=SessionContext)
        builder.add_node('store_resume', self.store_resume)
        builder.add_node('prepare', self.prepare)
        builder.add_node('plan_intent', self.plan_intent)
        builder.add_node('retrieve_and_reply', self.retrieve_and_reply)
        builder.add_node('generate_grounding', self.generate_grounding)
        builder.add_node('attach_grounding', self.attach_grounding)
        builder.add_conditional_edges(START, lambda turn: 'store_resume' if turn['operation'] == 'import_resume' else 'prepare',
                                      ['store_resume', 'prepare'])
        builder.add_edge('store_resume', END)
        builder.add_conditional_edges('prepare', self.after_prepare, ['plan_intent', 'retrieve_and_reply'])
        builder.add_edge('plan_intent', 'retrieve_and_reply')
        builder.add_conditional_edges('retrieve_and_reply', self.after_retrieval, ['generate_grounding', END])
        builder.add_conditional_edges('generate_grounding', lambda turn: 'attach_grounding' if turn['grounding'] else END,
                                      ['attach_grounding', END])
        builder.add_edge('attach_grounding', END)
        self.graph = builder.compile()

    def run(self, token, turn: Turn):
        # A student's consent covers the selected model, not external tracing services.
        with tracing_context(enabled=False):
            result = self.graph.invoke(turn, context=SessionContext(token))
        return result['response']

    def matches(self, state):
        return self.catalog.search(Profile.model_validate(state['profile']),
                                   Preferences.model_validate(state['preferences']), state['resume'])

    def snapshot(self, state, results=None):
        resume = state['resume']
        options = dict(self.options)
        for field, value in state['preferences'].items():
            if field in options and value and value not in options[field]:
                options[field] = [*options[field], value]
        return {
            'profile': state['profile'], 'preferences': state['preferences'], 'messages': state['messages'],
            'selected': state['selected'], 'options': options,
            'results': self.matches(state) if results is None else results,
            'resume': {'chunks': len(resume['chunks']), 'hints': resume['hints'],
                       'intent_excerpt': resume.get('intent_excerpt', '')} if resume else None,
            'model': {'configured': self.model is not None},
            'data': {'mode': self.catalog.dataset.mode, 'coverage': self.catalog.dataset.coverage,
                     'collected_at': self.catalog.dataset.collected_at, 'total': len(self.catalog.jobs)},
        }

    def change(self, token, mutate):
        state = self.sessions.change(token, mutate)
        if state is None:
            raise HTTPException(401, '会话已过期，请刷新页面')
        return state

    def store_resume(self, turn: Turn, runtime: Runtime[SessionContext]):
        parsed = turn['parsed_resume']

        def replace(state):
            state.update(resume=parsed, resume_revision=secrets.token_hex(8), profile=Profile().model_dump(),
                         messages=[], selected=None)
            if not state['preferences']['role']:
                role = preference_updates(parsed.get('intent_excerpt', ''), self.options).get('role')
                if role:
                    state['preferences']['role'] = role

        return {'response': self.snapshot(self.change(runtime.context.token, replace))}

    def prepare(self, turn: Turn, runtime: Runtime[SessionContext]):
        prior = self.sessions.load(runtime.context.token)
        if prior is None:
            raise HTTPException(401, '会话已过期，请刷新页面')
        query = turn.get('question', '')
        if turn['operation'] == 'resume_intent':
            text = (prior['resume'] or {}).get('intent_excerpt')
            if not text:
                raise HTTPException(422, '简历中未找到明确的求职意向，请手动选择岗位偏好')
            query = f'根据这段简历求职意向筛选岗位：{text}'
        else:
            text = query
        return {'question': query, 'explicit': preference_updates(text, self.options),
                'resume_revision': prior.get('resume_revision'),
                'direct_recommend': DIRECT_RECOMMEND.fullmatch(query) is not None,
                'plan_preferences': turn.get('draft') or prior['preferences'],
                'has_selected': turn['operation'] == 'chat' and bool(turn.get('job_id') or prior['selected'])}

    def after_prepare(self, turn: Turn):
        if self.model and turn['allow_model'] and not turn['direct_recommend']:
            return 'plan_intent'
        return 'retrieve_and_reply'

    def plan_intent(self, turn: Turn):
        return {'plan': self.model.plan(turn['question'], turn['plan_preferences'], self.options, turn['has_selected'])}

    def chat_preferences(self, turn, session):
        plan = turn.get('plan')
        local_intent = question_intent(turn['question'], turn.get('job_id') or session['selected'])
        explicit_search = not turn.get('job_id') and turn['explicit'] and local_intent in {'search', 'help'}
        if turn['direct_recommend'] or explicit_search:
            intent = 'search'
        else:
            intent = plan.intent if plan else local_intent
        if intent != 'search':
            return intent, Preferences.model_validate(session['preferences'])
        base = turn.get('draft') or session['preferences']
        filters = dict(plan.filters) if plan and plan.intent == 'search' else {}
        if base['role'] or turn.get('draft') is not None:
            filters.pop('role', None)
        return intent, Preferences.model_validate({**base, **filters, **turn['explicit']})

    def retrieve_and_reply(self, turn: Turn, runtime: Runtime[SessionContext]):
        # Resolve preferences and append the reply against the latest session in one SQLite transaction.
        message_id = secrets.token_hex(8)
        results = None
        can_explain = True
        plan = turn.get('plan')

        def mutate(state):
            nonlocal results, can_explain
            if state.get('resume_revision') != turn['resume_revision']:
                raise HTTPException(409, '简历已更新，请重试')
            if turn['operation'] == 'resume_intent':
                intent = 'search'
                model_filters = {k: v for k, v in plan.filters.items() if v} if plan and plan.intent == 'search' else {}
                inferred = {**model_filters, **turn['explicit']}
                prefs = Preferences.model_validate({**state['preferences'], **inferred})
                can_explain = bool(inferred)
                model_assisted = bool(model_filters)
                messages = []
            else:
                intent, prefs = self.chat_preferences(turn, state)
                model_assisted = plan is not None
                messages = [{'role': 'user', 'text': turn['question']}]
            state['preferences'] = prefs.model_dump()
            results = self.matches(state)
            target = turn.get('job_id') or (None if intent == 'search' else state['selected'])
            selected = next((row for rows in results.values() for row in rows if row['id'] == target), None)
            state['selected'] = selected['id'] if selected else None
            if can_explain:
                reply = answer(intent, prefs, results, selected, self.catalog.demo, plan.tips if plan else ())
            else:
                reply = '暂未将这段意向对应到可用筛选项，请手动选择岗位偏好。'
            messages.append({'role': 'agent', 'text': reply, 'model_assisted': model_assisted, 'intent': intent, 'id': message_id})
            state['messages'] = [*state['messages'], *messages][-24:]

        session = self.change(runtime.context.token, mutate)
        return {'response': self.snapshot(session, results), 'message_id': message_id, 'can_explain': can_explain}

    def after_retrieval(self, turn: Turn):
        response = turn['response']
        candidates = response['results']['eligible'] or response['results']['review']
        if self.model and turn['allow_model'] and turn['can_explain'] and candidates and response['messages'][-1]['intent'] == 'search':
            return 'generate_grounding'
        return END

    def generate_grounding(self, turn: Turn):
        response = turn['response']
        return {'grounding': self.model.summarize(turn['question'], response['preferences'], response['results'])}

    def attach_grounding(self, turn: Turn, runtime: Runtime[SessionContext]):
        def attach(session):
            for message in reversed(session['messages']):
                if message.get('id') == turn['message_id']:
                    message.update(grounding=turn['grounding'], model_assisted=True)
                    break

        return {'response': self.snapshot(self.change(runtime.context.token, attach))}
