import { useEffect, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ArrowUpRight, BriefcaseBusiness, CalendarDays, Check, ChevronDown, CircleHelp, Coins, Compass,
  FileText, Filter, MapPin, Send, ShieldCheck, Sparkles, Trash2, UploadCloud,
} from 'lucide-react';
import './style.css';

type Profile = {degree: string | null; major: string; graduation_year: number | null; experience_years: number | null; confirmed_conditions: string[]};
type Preferences = {role: string; city: string; salary_min: number | null; recruiting: string; employer_type: string};
type Group = 'eligible' | 'review' | 'excluded';
type Grounding = {summary: string; sources: {id: string; title: string}[]};
type Job = {id: string; title: string; employer: string; employer_type: string; city: string; salary: string; recruiting: string;
  description: string; deadline: string | null; skills: string[]; demo: boolean; source_page: string;
  application_url: string; checks: {label: string; state: 'pass' | 'fail' | 'unknown'; detail: string}[]; evidence: string[]};
type Snapshot = {profile: Profile; preferences: Preferences; selected: string | null;
  resume: {chunks: number; intent_excerpt: string; hints: Partial<Record<keyof Profile, {value: string; text: string}>>} | null;
  model: {configured: boolean};
  options: Record<'role' | 'city' | 'recruiting' | 'employer_type', string[]>;
  data: {mode: 'demo' | 'authorized'; total: number; coverage: string; collected_at: string};
  results: Record<Group, Job[]>; messages: {role: 'user' | 'agent'; text: string; model_assisted?: boolean; intent?: string; grounding?: Grounding}[]};

type ChatQuestion = {message: string; jobId?: string};

const groups: Record<Group, string> = {eligible: '推荐岗位', review: '待补证', excluded: '条件不符'};

class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

async function api<T>(path: string, method = 'GET', body?: object): Promise<T> {
  const form = body instanceof FormData;
  const deadline = AbortSignal.timeout(form ? 45000 : path === '/chat' || path === '/resume/intent' ? 25000 : 15000);
  let response: Response;
  try {
    response = await fetch('/api' + path, {
      method, body: form ? body : body ? JSON.stringify(body) : undefined, signal: deadline,
      headers: body && !form ? {'Content-Type': 'application/json'} : undefined,
    });
  } catch (e) {
    if (deadline.aborted) throw new Error('请求超时，请重试。');
    if (e instanceof TypeError) throw new Error('连接不到求职助手，请确认服务已启动，再重试。');
    throw e;
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new ApiError(detail.detail || `请求失败（${response.status}）`, response.status);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

function visibleResult(results: Snapshot['results']): Group {
  // 统一只展示推荐列表，不再区分待补证 / 条件不符
  return 'eligible';
}

function PanelTitle({icon, children}: {icon: ReactNode; children: ReactNode}) {
  return <h2 className="panel-title"><span className="section-icon">{icon}</span>{children}</h2>;
}

function App() {
  const [state, setState] = useState<Snapshot>();
  const [prefs, setPrefs] = useState<Preferences>();
  const [group, setGroup] = useState<Group>('eligible');
  const [draft, setDraft] = useState('');
  const [paste, setPaste] = useState('');
  const [showPaste, setShowPaste] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [allowModel, setAllowModel] = useState(false);
  const [pendingChat, setPendingChat] = useState<ChatQuestion>();
  const [chatFailure, setChatFailure] = useState<{question: ChatQuestion; reason: string}>();
  const fileRef = useRef<HTMLInputElement>(null);
  const chatRef = useRef<HTMLDivElement>(null);

  function load(next: Snapshot) {
    setState(next);
    setPrefs(next.preferences);
  }

  useEffect(() => { api<Snapshot>('/session').then(load).catch(e => setError(e.message)); }, []);
  useEffect(() => { if (chatRef.current) chatRef.current.scrollTop = chatRef.current.scrollHeight; }, [state?.messages, pendingChat]);

  async function run(action: () => Promise<Snapshot>, done?: (next: Snapshot) => void, failed: (reason: string) => void = setError) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const next = await action();
      setState(next);
      done?.(next);
    } catch (e) {
      failed(e instanceof Error ? e.message : '操作失败，请重试');
    } finally {
      setBusy(false);
    }
  }

  function resumeReady(next: Snapshot) {
    setPrefs(next.preferences);
    setGroup('eligible');
    setShowPaste(false);
    setPaste('');
    setNotice('简历已入库，已按简历意向推荐岗位。');
  }

  function upload(file?: File) {
    if (!file || busy) return;
    const body = new FormData();
    body.set('file', file);
    void run(() => api('/resume/file', 'POST', body), resumeReady);
  }

  function send(message: string, jobId?: string) {
    message = message.trim();
    if (!message || busy) return;
    const question = {message, jobId};
    setChatFailure(undefined);
    setPendingChat(question);
    const draftPrefs = !jobId && prefs && state && (Object.keys(prefs) as (keyof Preferences)[])
      .some(field => prefs[field] !== state.preferences[field]) ? prefs : undefined;
    const post = () => api<Snapshot>('/chat', 'POST', {message, job_id: jobId, allow_model: allowModel, preferences: draftPrefs});
    void run(async () => {
      try {
        return await post();
      } catch (e) {
        if (!(e instanceof ApiError) || e.status !== 401) throw e;
        load(await api('/session'));
        return post();
      }
    }, next => {
      if (!draftPrefs || next.messages.at(-1)?.intent === 'search') setPrefs(next.preferences);
      setDraft(current => current.trim() === message ? '' : current);
      if (next.messages.at(-1)?.intent === 'search') setGroup(visibleResult(next.results));
    }, reason => setChatFailure({question, reason})).finally(() => setPendingChat(undefined));
  }

  function showSource(jobId: string) {
    const target = (Object.keys(groups) as Group[]).find(key => state?.results[key].some(job => job.id === jobId));
    if (!target) return;
    setGroup(target);
    requestAnimationFrame(() => document.getElementById(`job-${jobId}`)?.scrollIntoView({block: 'nearest'}));
  }

  function reset() {
    if (!window.confirm('删除本次会话的简历索引、个人条件和对话记录？')) return;
    void run(async () => { await api('/session', 'DELETE'); return api('/session'); }, next => {
      load(next); setDraft(''); setPaste(''); setShowPaste(false); setAllowModel(false); setChatFailure(undefined); setGroup('eligible'); setNotice('会话数据已清除。');
    });
  }

  return <>
    <header className="topbar"><div className="layout header-inner">
      <div className="brand"><span className="brand-icon"><Compass size={23}/></span><div><strong>职点迷津</strong><small>AI 求职助手</small></div></div>
      <div className="header-actions">
        {state && <span className="mode"><span className="mode-dot" />{state.data.mode === 'demo' ? '演示环境' : '授权岗位库'}</span>}
        <button className="quiet" disabled={busy || !state} onClick={reset}><Trash2 size={15}/>清除会话</button>
      </div>
    </div></header>

    <main className="layout">
      <section className="hero">
        <div className="orbit orbit-one"/><div className="orbit orbit-two"/><div className="orbit orbit-three"/>
        <div className="hero-text"><div className="hero-kicker"><Sparkles size={15}/> 大学生求职工作台</div>
          <h1>职点迷津</h1><p>导入简历，按求职方向找岗位，查看匹配证据与报名条件。</p></div>
        <div className="hero-icon" aria-hidden="true"><Compass size={78} strokeWidth={1.2}/></div>
      </section>

      {error && <div className="flash error" role="alert">{error}</div>}
      {notice && <div className="flash" role="status">{notice}</div>}
      {!state || !prefs ? <p className="panel loading">{error ? '请刷新页面后重试。' : '正在加载岗位库…'}</p> : <div className="workspace">
        <aside className="sidebar" aria-label="简历与匹配设置">
          <section className="panel side-panel">
            <PanelTitle icon={<FileText size={17}/>}>简历知识库</PanelTitle>
            <input ref={fileRef} type="file" accept=".pdf,.docx,.txt,.md" hidden onChange={e => { upload(e.target.files?.[0]); e.target.value = ''; }}/>
            <button type="button" className="upload" disabled={busy} onClick={() => fileRef.current?.click()} onDragOver={e => e.preventDefault()} onDrop={e => {e.preventDefault(); upload(e.dataTransfer.files[0]);}}>
              <span className="upload-icon">{state.resume ? <Check size={22}/> : <UploadCloud size={22}/>}</span>
              <strong>{state.resume ? '已入库，可更换简历' : '点击或拖入简历'}</strong>
              <span>{state.resume ? `已索引 ${state.resume.chunks} 个文本片段` : 'PDF / DOCX / TXT / Markdown · 5 MB'}</span>
            </button>
            <div className="resume-actions"><button className="text-button" disabled={busy} onClick={() => setShowPaste(!showPaste)}>粘贴文本</button>
              <button className="text-button" disabled={busy} onClick={() => void run(() => api('/resume/sample', 'POST'), resumeReady)}>使用示例简历</button></div>
            {showPaste && <form onSubmit={e => {e.preventDefault(); void run(() => api('/resume/text', 'POST', {text: paste}), resumeReady);}}>
              <label>简历文本<textarea value={paste} onChange={e => setPaste(e.target.value)} rows={5} maxLength={26000} required minLength={15}/></label>
              <button className="button primary full" disabled={busy}>导入文本</button>
            </form>}
            {state.resume && <div className="resume-intent">
              <strong>简历求职意向</strong>
              {state.resume.intent_excerpt ? <>
                <p>{state.resume.intent_excerpt}</p>
                {state.model.configured && <span className="muted">点击 AI 筛选会向模型发送脱敏意向、筛选条件和检索命中的证据片段。</span>}
                <button className="button outline full" disabled={busy} onClick={() => void run(
                  () => api('/resume/intent', 'POST', {allow_model: state.model.configured}), next => {
                    setPrefs(next.preferences); setGroup(visibleResult(next.results));
                  })}>{state.model.configured ? '用 AI 识别并筛选岗位' : '按简历意向筛选岗位'}</button>
              </> : <p className="muted">{state.preferences.role
                ? `简历里没写明求职意向，已按简历内容推测方向为「${state.preferences.role}」，可在下方调整。`
                : '未识别到明确意向，可在下方选择目标岗位。'}</p>}
            </div>}
            <p className="muted privacy"><ShieldCheck size={14}/>会话有效期 24 小时，可随时清除。请先移除不必要的身份信息。</p>
          </section>

          <section className="panel side-panel">
            <PanelTitle icon={<Filter size={17}/>}>岗位偏好</PanelTitle>
            <p className="muted section-note">也可以直接在对话里说，比如「北京的后端岗位，20K 以上」。</p>
            <form onSubmit={e => {e.preventDefault(); void run(() => api('/preferences', 'PUT', prefs), next => {setPrefs(next.preferences); setGroup(visibleResult(next.results));});}}>
              <div className="fields">
                {([['role', '岗位方向'], ['city', '城市'], ['recruiting', '招聘类型'], ['employer_type', '单位性质']] as const).map(([field, label]) =>
                  <label key={field}>{label}<select aria-label={label} disabled={busy} value={prefs[field]} onChange={e => setPrefs({...prefs, [field]: e.target.value})}>
                    <option value="">不限</option>{state.options[field].map(value => <option key={value}>{value}</option>)}</select></label>)}
              </div><button className="button outline full" disabled={busy}>应用筛选</button>
            </form>
          </section>
        </aside>

        <div className="main-column">
          <section className="panel chat">
            <div className="chat-heading"><PanelTitle icon={<Sparkles size={18}/>}>求职对话</PanelTitle>{state.selected && <span className="muted">正在讨论选中的岗位</span>}</div>
            <div ref={chatRef} className="chat-log" role="log" aria-label="对话记录">
              <div className="message agent"><span className="avatar"><Sparkles size={16}/></span><div>你好！可以先告诉我你想找什么岗位，也可以导入简历，从我的推荐里进一步筛选。</div></div>
              {state.messages.map((entry, i) => <div className={`message ${entry.role}`} key={`${i}-${entry.role}`}>
                {entry.role === 'agent' && <span className="avatar"><Sparkles size={16}/></span>}
                <div>{entry.model_assisted && <small>AI 模型辅助</small>}{entry.text}
                  {entry.grounding && <section className="rag-summary" aria-label="DeepSeek 检索解读">
                    <strong>DeepSeek 检索解读</strong><p>{entry.grounding.summary}</p>
                    <ul>{entry.grounding.sources.map(source => <li key={source.id}>
                      {Object.values(state.results).some(jobs => jobs.some(job => job.id === source.id)) ?
                        <button type="button" className="text-button" onClick={() => showSource(source.id)}>{source.title}</button> : source.title}
                    </li>)}</ul>
                  </section>}
                </div></div>)}
              {pendingChat && <div className="message user"><div>{pendingChat.message}</div></div>}
            </div>
            <div className="suggestions">{['北京的后端岗位', '上海的会计岗位', '成都的教师岗位', '只看校招'].map(question => <button key={question} disabled={busy} onClick={() => send(question)}>{question}</button>)}</div>
            <form className="composer" onSubmit={(e: FormEvent) => {e.preventDefault(); send(draft);}}>
              <input aria-label="求职问题" placeholder="问岗位条件、报名截止或简历准备…" value={draft} maxLength={400} onChange={e => setDraft(e.target.value)}/>
              <button className="send" aria-label="发送问题" disabled={!draft.trim() || busy}><Send size={16}/>发送</button>
            </form>
            {pendingChat && <p className="chat-status" role="status">正在处理你的问题…</p>}
            {chatFailure && <div className="chat-error" role="alert"><span>{chatFailure.reason}</span><button className="text-button" disabled={busy} onClick={() => send(chatFailure.question.message, chatFailure.question.jobId)}>重试发送</button></div>}
            {!pendingChat && !chatFailure && state.messages.at(-1)?.intent === 'search' && <a className="chat-result-link" href="#matches" onClick={() => setGroup(visibleResult(state.results))}>查看岗位结果</a>}
            {state.model.configured && <label className="model-opt-in"><input type="checkbox" checked={allowModel} onChange={e => setAllowModel(e.target.checked)}/>允许模型辅助对话。本轮消息、筛选条件及检索命中的证据片段会发送给模型。请勿填写个人信息。</label>}
          </section>

          <section className="panel results" id="matches">
            <div className="result-heading"><PanelTitle icon={<BriefcaseBusiness size={18}/>}>岗位匹配</PanelTitle>
              <span className="muted" title={state.data.coverage}>共 {state.data.total} 条{state.data.mode === 'demo' ? '示例' : '授权'}数据</span></div>
            <div className="active-filters" aria-label="已生效的筛选条件">
              <span>{state.preferences.role ? `方向：${state.preferences.role}` : '方向不限'}</span>
              {[state.preferences.city, state.preferences.recruiting, state.preferences.employer_type].filter(Boolean).map(value => <span key={value}>{value}</span>)}
              {state.preferences.salary_min ? <span>月薪 {state.preferences.salary_min / 1000}K 以上</span> : null}
            </div>
            {state.data.mode === 'demo' && <p className="demo-note"><CircleHelp size={16}/>这些岗位为合成数据，仅用于体验匹配流程，无法报名。</p>}
            {state.results[group].length ? <div className="job-list">{state.results[group].map(job => <article className="job" id={`job-${job.id}`} key={job.id}>
              <div className="job-top"><div><h3>{job.title}</h3><p>{job.employer}</p></div><span className="badge eligible">推荐</span></div>
              <div className="job-meta"><span><MapPin size={14}/>{job.city}</span><span><BriefcaseBusiness size={14}/>{job.recruiting} · {job.employer_type}</span>
                {job.salary && <span className="salary"><Coins size={14}/>{job.salary}</span>}<span><CalendarDays size={14}/>{job.deadline || '截止待核实'}</span></div>
              <p className="job-copy">{job.description}</p>
              <div className="skills">{job.skills.map((skill, i) => <span key={`${skill}-${i}`}>{skill}</span>)}</div>
              <details className="job-details"><summary>查看岗位要求与简历证据 <ChevronDown size={16}/></summary>
                <ul className="checks">{job.checks.map((check, i) => <li key={`${check.label}-${i}`}><span className={`check-mark ${check.state}`}>{check.state === 'pass' ? '✓' : check.state === 'fail' ? '×' : '?'}</span><span><strong>{check.label}</strong><small>{check.detail}</small></span></li>)}</ul>
                {job.evidence.length > 0 && <div className="evidence"><strong>简历证据</strong>{job.evidence.map((text, i) => <blockquote key={i}>{text}</blockquote>)}</div>}
                {!job.demo && <div className="source-links">{job.source_page && <a href={job.source_page} target="_blank" rel="noreferrer">职点迷津来源 <ArrowUpRight size={14}/></a>}
                  {job.application_url && <a href={job.application_url} target="_blank" rel="noreferrer">原始报名页 <ArrowUpRight size={14}/></a>}</div>}
              </details>
              <div className="job-actions"><button className="text-button" disabled={busy} onClick={() => {send('这个岗位的报名条件是什么？', job.id); chatRef.current?.scrollIntoView({block: 'nearest', behavior: 'smooth'});}}>追问这个岗位</button></div>
            </article>)}</div> : <div className="empty"><span><BriefcaseBusiness size={25}/></span><h3>暂无匹配岗位</h3>
              <p>当前筛选下没有岗位，换个方向或城市试试，也可以直接在对话里说「北京的后端岗位」。</p></div>}
          </section>
        </div>
      </div>}
      {state && <footer>{state.data.coverage}　·　{state.data.mode === 'demo' ? '样本生成日期' : '岗位数据获取日期'} {state.data.collected_at.slice(0, 10)}</footer>}
    </main>
  </>;
}

createRoot(document.getElementById('root')!).render(<App/>);
