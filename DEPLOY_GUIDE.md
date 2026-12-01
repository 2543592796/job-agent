# 部署指南：腾讯云 Windows Server + Docker

> 本项目的 `compose.yaml` / `Dockerfile` 是为 **Linux 容器** 设计的。在 Windows Server 上跑 Docker，需确保 Docker 使用 **Linux 容器模式（WSL2 后端）**，本指南按此前提编写。

---

## 一、前置准备（一次性）

### 1. 确认 Docker 是 Linux 容器模式

在服务器 PowerShell 里执行：

```powershell
docker info --format '{{.OSType}}'
```

- 输出 `linux` ✅ 可以继续。
- 输出 `windows` ⚠️ 说明当前是 Windows 容器模式，需要切换。

切换方法（Docker Desktop）：托盘 Docker 图标 → `Switch to Linux containers...`。
如果是 Docker Engine + WSL2 后端，检查默认后端：

```powershell
wsl -l -v
# 应有 docker-desktop 发行版，且 Docker Desktop 设置里选中 WSL2 后端
```

### 2. 准备域名（用于 HTTPS）

Caddy 会自动申请 Let's Encrypt 证书，需要一个**真实域名**解析到服务器公网 IP。

- 在腾讯云 DNSPod 添加一条 A 记录，例如 `job.example.com` → 服务器公网 IP
- 该域名必须能公网访问到这台服务器的 80/443 端口

> 没有域名？可以用服务器公网 IP 直接跑（跳过 Caddy，见「附录 B」），但浏览器会提示不安全，且简历上传等功能建议走 HTTPS。

### 3. 放行安全组端口

腾讯云控制台 → 云服务器 → 安全组 → 入站规则，添加：

| 来源 | 协议端口 | 用途 |
|---|---|---|
| `0.0.0.0/0` | TCP:80 | HTTP + 证书验证 |
| `0.0.0.0/0` | TCP:443 | HTTPS 公网访问 |

（SSH/RDP 按需保留，如用 22 部署则单独放行你的本机 IP）

---

## 二、部署步骤

### 1. 把项目传到服务器

**方式 A：本机打包上传**

在本机（Windows）项目根目录执行，先构建前端再打包：

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
```

然后把整个项目目录（含 `frontend/dist`）上传到服务器，例如通过 RDP 复制，或本机用 scp：

```powershell
scp -r C:\path\to\job-agent 用户名@服务器IP:C:\career-agent
```

**方式 B：服务器上直接 git clone（推荐）**

如果代码在 GitHub 仓库，直接在服务器上：

```powershell
git clone <你的仓库地址> C:\career-agent
cd C:\career-agent
```

### 2. 配置环境变量

在项目根目录创建 `.env`：

```powershell
cd C:\career-agent
@"
SITE_DOMAIN=job.example.com
APP_VERSION=v1
DEEPSEEK_API_KEY=sk-你的key
"@ | Set-Content -Encoding ASCII .env
```

> 字段说明：
> - `SITE_DOMAIN`：你的域名（**必填**，Caddy 需要）
> - `DEEPSEEK_API_KEY`：DeepSeek API Key（模型识别简历意向需要；不填则模型功能不可用，但本地检索仍可用）
> - 可选 `LLM_BASE_URL` / `LLM_MODEL` 切换其他兼容模型

### 3. 构建并启动

```powershell
cd C:\career-agent
docker compose --env-file .env up -d --build
```

### 4. 验证

```powershell
# 查看容器状态（应显示 api 和 caddy 两个服务 running）
docker compose ps

# 本机健康检查
curl http://localhost:8000/api/health

# 查看日志
docker compose logs -f
```

浏览器访问 `https://job.example.com`，应看到「职点迷津 · AI 求职 Agent」工作台。

---

## 三、更新部署（后续改代码后）

```powershell
cd C:\career-agent
git pull          # 若用 git
docker compose up -d --build
```

---

## 四、常见问题排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `docker info` 输出 windows | 容器模式不对 | 切到 Linux 容器模式 |
| 启动后 caddy 报错退出 | 域名没解析 / 80 端口被占 | 检查 DNS、安全组、端口占用 |
| 无法申请证书 | 80 端口公网不可达 | 放行安全组 80 端口，确认域名解析 |
| 模型功能不工作 | 没配 `DEEPSEEK_API_KEY` 或余额不足 | 检查 `.env` 和 DeepSeek 余额 |
| 前端能开但接口 404 | 前端没构建 | 先 `npm run build` 再 `--build` |

---

## 附录 A：Windows 原生部署（不用 Docker）

项目另提供一套 Windows 原生方案（`windows-release.ps1`），适合不想用 Docker 的场景：

1. 本机构建前端：`npm --prefix frontend run build`
2. 本机打包：`python deploy/package_windows.py windows-release.zip`
3. 服务器装 Python 3.12/3.13，管理员 PowerShell 执行：

```powershell
.\windows-release.ps1 -Version <40位Git SHA> -Archive .\windows-release.zip
.\windows-https.ps1 -SiteAddress job.example.com -CaddyExe 'C:\Tools\Caddy\caddy.exe'
```

详见项目 `README.md` 的「腾讯云 Windows Server 2025」章节。

## 附录 B：无域名、用公网 IP 快速跑通（仅测试）

```powershell
docker run -d --name career-agent -p 8000:8000 `
  -e APP_VERSION=test `
  -e AGENT_DB=/app/runtime/sessions.sqlite `
  -e JOB_DATASET=/app/data/demo.json `
  -v career-sessions:/app/runtime `
  career-agent:local
```

访问 `http://服务器公网IP:8000`（安全组放行 8000 端口）。仅用于功能验证，不建议正式使用。
