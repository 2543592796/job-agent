# 职点迷津 · AI 求职 Agent

求职工作台面向大学生。学生可导入简历、确认个人条件、设定岗位偏好，并在同一会话继续筛选或追问岗位。默认打开本次考题采集的[技术岗位快照](data/technical-jobs.json)。数据来自职点迷津公开岗位列表，三个岗位均待招聘单位核验。八条合成岗位单独保存在 `data/demo.json`，供可重复测试使用。

## 本地运行

使用 Python 3.12 或 3.13 和 Node.js 22。在项目根目录运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

浏览器打开 [工作台](http://127.0.0.1:8000/) 或 [API 文档](http://127.0.0.1:8000/docs)。在默认快照中输入「找算法岗位」，进入待补证页签可查看中金公司的岗位和职点迷津来源。输入「只找后端」返回空结果，因为当前快照没有后端开发岗。

开发前端时可用 `npm --prefix frontend run dev`，Vite 将 `/api` 代理到本机 8000 端口。

## 后端工作流

FastAPI 接收简历和求职对话，每个应用实例编译一次 LangGraph `StateGraph`。上传简历时，系统解析文件、切片、建立稀疏索引，并把识别到的明确方向用于首次筛选。学生随后可以手动更改岗位偏好。

对话与「用 AI 识别并筛选岗位」共用一张图。图先读取当前会话和用户选择，再按请求决定是否通过 LangChain 的 `ChatDeepSeek` 识别意图。例如学生问“只看北京”时，系统沿用已有岗位方向，更新城市，然后检索。对于“帮我推荐岗位”这样的明确动作，图直接进入检索。岗位方向和城市是硬筛选条件，资格判断和简历相关性排序都在筛出的候选中进行。

搜索获得候选后，若学生允许模型辅助，图可调用 DeepSeek 生成带岗位编号的解释。服务端校验结构和引用，再将解释附到对应的对话消息上。追问截止日期时，系统从选中岗位的记录取值。会话和简历继续使用带有效期的 SQLite 存储，工作流状态仅在单次请求期间使用。见 [工作流代码](backend/workflow.py)、[模型适配器](backend/llm.py)、[LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) 和 [LangChain DeepSeek 集成](https://docs.langchain.com/oss/python/integrations/chat/deepseek)。

## 启用 DeepSeek 与简历意向识别

默认接入 DeepSeek Flash（`deepseek-flash`）。在项目根目录执行 `.\deploy\configure-model.ps1`，按照提示隐藏输入 API Key，再重启服务。也可由服务进程设置 `DEEPSEEK_API_KEY`。其他兼容 Chat Completions JSON 输出的服务可通过 `LLM_BASE_URL`、`LLM_API_KEY` 和 `LLM_MODEL` 指定。 [DeepSeek API 文档](https://api-docs.deepseek.com/)

上传自己的简历后，左侧显示「简历求职意向」。点击「用 AI 识别并筛选岗位」，模型把意向映射为岗位方向、城市、招聘类型和单位性质。确认个人条件后，查看推荐岗位与简历证据。缺少明确意向时，可直接选择岗位偏好。开启模型辅助对话后，模型也会理解自然语言追问。岗位和报名事实始终来自本地岗位库与资格规则。

RAG 流程从本地简历索引召回证据。系统先按用户明确的岗位方向、城市和其他条件缩小候选范围，再核验资格并按简历相关性排序。只有用户主动点击 AI 筛选或勾选同意后，DeepSeek 才会收到当前问题或脱敏意向、筛选条件，以及最多 3 个候选岗位摘要和相关证据片段。生成的相关性解释和引用会显示在对话中，引用可跳到对应岗位卡片。报名资格仍由后端规则决定。简历全文和个人资格资料留在本地索引。

模型不可用或生成内容未通过引用校验时，页面仍显示本地检索结果。每进程每分钟默认允许 12 次模型调用，可设置 `LLM_CALLS_PER_MINUTE`。

## 需求与实现

| 需求 | 实现 |
| --- | --- |
| 简历解析质量可核对 | PDF 文本层、DOCX 段落和表格、UTF-8 TXT 与 Markdown。可在页面回看识别字段的原文并更正。 |
| 简历检索与岗位匹配 | 简历按段落与长度切片，建立稀疏向量索引。岗位预计算稀疏向量，按偏好过滤，再按岗位与简历片段的余弦相似度排序。 |
| 资格与相关性 | 学历、专业、届别、工作年限及逐岗位确认事项分别核查。任一条件不符则排除，关键字段缺失、岗位未核验、链接不足或状态过旧则待补证。 |
| 连续对话 | DeepSeek 可将求职意向和自然语言转为受校验的检索或追问动作。保留最近 24 条消息和选中岗位，用数据和资格规则回答报名、截止、筛选和简历准备问题。 |
| 岗位数据刷新与溯源 | 配置授权 JSON 快照更新，岗位卡片展示职点迷津来源和原始报名入口。授权岗位需要保留获取范围、时间和最近核验时间。 |
| 简历保护 | 匿名会话按随机口令隔离。会话保留 24 小时，支持主动清除。数据库保存文本切片及个人确认项，常见邮箱、手机号、证件号和有标签的姓名在切片前遮蔽。部署后通过 HTTPS 使用。 |

客户对话是讨论记录，其中关于多租户、并发、多路检索、OCR 和持续采集的建议列入后续范围。图片型简历需先转换为可复制文本。稀疏检索受词面匹配限制。SQLite 单节点没有开展真实简历质量评估、并发压测或多租户后台验收。

## 数据导入

本次评审的首批真实数据来自 [职点迷津找岗位](https://www.zhidianmijin.com.cn/jobs) 首屏。JSON 记录采集时间、原站岗位链接、岗位方向、单位、城市、列表上的学历及可见的截止日期。只有详情或原公告能确定的字段留待核验。页面显示的招聘类型缺失时记录为“类型待核实”。本批没有可确认报名的岗位。

在获准的评审范围内，可用以下命令重新读取公开首页并写入快照。采集器只请求 robots.txt 和公开列表，按标题筛选技术岗，不翻页。重新启动后端后加载新快照。

```powershell
.\.venv\Scripts\python.exe -m backend.collect_jobs --output data/technical-jobs.json --authorization-reference "本次考题的数据使用依据"
.\.venv\Scripts\python.exe -m backend.validate_dataset data/technical-jobs.json
```

`data/demo.json` 提供全量 8 条合成样本，覆盖北京、上海、深圳、广州的央企和地方国企校招、实习场景，生成时间是 2026-12-01 12:00（北京时间）。正式模式要求来自职点迷津的授权数据快照。按平台授权范围处理岗位内容，保留来源，复查官方公告和报名页面。 [职点迷津数据使用与权利保护声明](https://www.zhidianmijin.com.cn/data-rights-statement)

参考 `data/demo.json` 和 `backend/domain.py` 的字段结构。将 `mode` 设为 `authorized`，填写授权凭证引用、获取时间和覆盖范围。每条岗位须有唯一 `id` 和职点迷津 `source_page`。设置官方 `application_url`、`verified_at` 和 `deadline`，人工核对全部硬门槛后才填写 `requirements_reviewed: true`。任何无法可靠结构化的硬性条款应作为逐岗确认事项，或者整条标记待核验。默认日期粒度为天，今天截止的授权岗位会要求回到原公告核对具体时点。

```powershell
.\.venv\Scripts\python.exe -m backend.validate_dataset C:\path\to\jobs.json
$env:JOB_DATASET = 'C:\path\to\jobs.json'
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

浏览器冒烟测试使用固定演示岗位。启动测试服务前设置 `$env:JOB_DATASET='data/demo.json'`。测试需要本机 Chrome 和 Playwright，可将 `PLAYWRIGHT_PACKAGE` 指向已安装的 Playwright `node_modules/playwright`，将 `AGENT_URL` 设为该服务地址，然后运行 `node tests/browser-smoke.cjs`。

## 腾讯云 Windows Server 2025

1. 在本地构建前端后，运行 `python deploy/package_windows.py windows-release.zip`。发布版本取 `git rev-parse HEAD`。将压缩包与 `deploy/windows-release.ps1`、`deploy/windows-https.ps1` 传入指定 Windows 实例。
2. 在服务器全局安装 Python 3.12 或 3.13。用管理员 PowerShell 执行应用发布脚本。脚本使用 LocalService 运行 FastAPI，监听回环地址，创建开机计划任务并核对首页和版本。失败时会尝试恢复上次的应用任务。
3. 提供 Caddy 2.11 或更新版本的 Windows 二进制后执行 HTTPS 脚本，并在实例安全组和 Windows 防火墙允许站点访问 80 和 443。配置评审域名指向实例公网 IP。使用裸 IP 时脚本为 Caddy 配置 Let’s Encrypt 短期 IP 证书，须实际核验签发、自动续期和公网访问。 [Caddy TLS 文档](https://caddyserver.com/docs/caddyfile/directives/tls)、[Let’s Encrypt IP 证书说明](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability)

```powershell
.\windows-release.ps1 -Version <完整的40位Git提交号> -Archive .\windows-release.zip
.\windows-https.ps1 -SiteAddress review.example.com -CaddyExe 'C:\Tools\Caddy\caddy.exe'
```

正式数据保存到 `C:\ProgramData\CareerAgent\authorized\jobs.json` 后重启 `CareerAgentApi` 计划任务。公网上线完成后核对 `https://评审地址/api/health` 中的 `version` 与 Git SHA，并从外部网络测试首页、上传与会话。

在 Windows 服务器上用管理员 PowerShell 运行 `deploy\configure-model.ps1 -Server`，然后重启 `CareerAgentApi`。服务任务通过受限目录读取配置。Docker Compose 可在服务器部署用的 `.env` 设置 `DEEPSEEK_API_KEY`，重建容器后生效。

`.github/workflows/cvm.yml` 可在 GitHub 上自动验证 `main` 更新和经配置的发布。设置 `CVM_OS=windows`、`CVM_REVIEW_URL`，配置 `CVM_HOST`、`CVM_USER`、`CVM_SSH_KEY` 与 `CVM_KNOWN_HOSTS` 仓库 Secrets，最后设置 `CVM_DEPLOY_ENABLED=true`。SSH 必须从部署执行环境可达，并以可信指纹建立主机校验。Linux 实例可使用附带的 Docker Compose 路径，按 `deploy/cvm.env.example` 准备部署主机配置。
