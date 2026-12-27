# 旅绘 TripSketch · 智能旅行规划助手

旅绘把你选中的景点、餐厅和活动排进每天的时间表。出发前可以核对路线、天气和预算，旅途中遇到下雨、晚到或临时改主意，可以保留已完成的安排，只重排剩余行程。

由 [@Shirley-604](https://github.com/Shirley-604) 和 [@zzy111000](https://github.com/zzy111000) 共同开发。我们把行前选点、每日路线和旅途中的临时调整放在同一份可编辑的行程里。

**[界面预览](#界面预览) · [无密钥体验](#无密钥体验) · [在线运行](#在线运行) · [高德地图](#高德地图) · [通义千问](#通义千问) · [小红书登录](#小红书登录) · [常见问题](#常见问题) · [协作指南](./CONTRIBUTING.md)**

## 界面预览

下面是用内置数据生成的上海三日游。两位旅客选了四个地点，旅绘把外滩和上海博物馆安排在第一天，留出午餐和转场时间。点击图片可以放大查看。

[![挑选地点页面，左侧切换分类，中间浏览上海植物园卡片，右侧保存想去的地点](./docs/screenshots/discover.png)](./docs/screenshots/discover.png)

| 设置日期、预算和出行节奏 | 核对每日时间表和路线 |
| --- | --- |
| [![上海三日游的出行设置](./docs/screenshots/create.png)](./docs/screenshots/create.png) | [![每日行程、地点时间与路线示意图](./docs/screenshots/itinerary.png)](./docs/screenshots/itinerary.png) |

**和同行人分享**　在结果页点击“复制行程”，即可粘贴所有日期的时间表。摘要只包含城市、天数、人数、每天的日期、时间和地点名称。若浏览器禁止自动复制，可在弹窗里手动选取文字。

<details>
<summary>查看复制效果</summary>

```text
上海 3 日行程 · 2 人同行（演示）

第 1 天 · 2027-04-16
09:00  外滩
11:30  午餐时间
12:48  上海博物馆(人民广场馆)

第 2 天 · 2027-04-17
09:00  东方明珠
11:30  午餐时间

第 3 天 · 2027-04-18
09:00  上海城隍庙
11:30  午餐时间
```

</details>

## 项目功能

| 使用场景 | 可以做什么 |
| --- | --- |
| 创建旅行计划 | 设置目的地、日期、抵离时间、人数、同行伙伴、步行偏好和每日出行时段。也可以用文字补充要求，例如“第二天晚上去外滩”。 |
| 挑选地点 | 按美食、景点、活动和探索分类浏览地点卡片，搜索想去的地方。连接小红书后，可以查看笔记中的推荐理由、避雷提醒和原文链接。 |
| 生成每日行程 | 查看每天的游览顺序、停留时长、交通方式、天气提示和预算明细。全体预算涵盖所选项目、餐饮和市内交通，不含住宿和往返大交通。 |
| 途中调整 | 在结果页点“重新规划剩余行程”，选定日期和当前时间，标记“已去”“没去”或“待定”，添加新地点后重新安排。支持对比和回退历史版本。 |
| 保存与分享 | 在同一浏览器继续上次行程，点击“复制行程”分享文字时间表，也可以导出长图或 PDF。 |

## 无密钥体验

只需安装 [Node.js 22](https://nodejs.org/) 和随附的 npm。首次安装依赖需要联网。可以用 Git 克隆项目，也可以在 GitHub 点击 **Code → Download ZIP**，解压后从项目根目录开始。

```bash
git clone https://github.com/Shirley-604/TripSketch-QR.git
cd TripSketch-QR
```

在项目根目录运行以下命令。请保留完整仓库，演示页面也会读取 `backend/app/data/` 中的示例数据。

```bash
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

打开 [旅绘首页](http://127.0.0.1:5173/)，选择 **上海** 或 **北京**，填好日期、人数和预算，点击“下一步，挑选心动地点”。选中至少一个地点后点击“生成行程”，即可查看时间表并尝试导出。

演示模式提供上海、北京的内置地点和示例摘要，无需启动 Python 后端或登录小红书。离线模式只列出有示例数据的城市。实时查询、模型规划和行中重规划需要在线模式。切换前先在当前终端按 `Ctrl+C` 停止演示服务。

## 在线运行

### 1. 初始化项目

安装 [Python 3.12 或 3.13](https://www.python.org/downloads/) 和 Node.js 22。在含有 `START.cmd` 的项目根目录打开终端。后文的启动命令都从这个目录执行。

| 系统 | 首次初始化 | 配置完成后启动 |
| --- | --- | --- |
| Windows | `py -3.13 scripts/setup_local.py` | 双击 `START.cmd` |
| macOS / Linux | `python3 scripts/setup_local.py` | `backend/.venv/bin/python scripts/start_project.py` |

Windows 使用 Python 3.12 时把 `-3.13` 改为 `-3.12`。没有 `py` 命令时，确认 `python --version` 后用 `python scripts/setup_local.py`。也可以双击 `初始化项目.cmd`。

初始化会创建 `backend/.venv`、安装前后端依赖，并在配置文件不存在时复制[后端模板](./backend/.env.example)和[前端模板](./frontend/.env.example)。**接下来编辑两个实际的 `.env` 文件，保留模板中的其余配置。** 如果已有同名变量，请修改原值，避免重复添加。

### 2. 配置在线服务

| 需要的能力 | 需要准备的内容 | 配置文件 |
| --- | --- | --- |
| 启动后端，查询地点、天气和路线 | 高德 Web 服务 Key | `backend/.env` |
| 使用千问规划行程、总结笔记 | 阿里云百炼 API Key、接口地址和模型名 | `backend/.env` |
| 显示高德交互地图（可选） | 高德 Web 端 JS API Key 和配套的安全配置 | `frontend/.env` |
| 读取小红书笔记（可选） | 本机 MCP 令牌和本人扫码登录 | 两个 `.env` 文件 |

先按下面两节配置高德和千问。示例中的中文占位文字请替换为自己的值。需要小红书笔记时，建议在首次启动前一并完成[小红书令牌配置](#小红书登录)。

### 高德地图

**后端必填。** 登录[高德开放平台控制台](https://console.amap.com/)，在“应用管理 → 我的应用”创建或选择应用，点击“添加 Key”，服务平台选 **Web 服务**。将生成的 Key 填入 `backend/.env`。可参照[高德 Web 服务申请指南](https://lbs.amap.com/api/webservice/create-project-and-key)。

```dotenv
AMAP_API_KEY=替换为你的高德Web服务Key
AMAP_TRANSPORT=rest
```

在 `frontend/.env` 中关闭演示模式并启用后端地图查询。

```dotenv
VITE_DEMO_MODE=false
VITE_API_BASE_URL=http://127.0.0.1:8000
VITE_AMAP_REST_ENABLED=true
VITE_XIAOHONGSHU_ENABLED=false
```

**浏览器交互地图可选。** 在高德控制台另建一个 **Web 端（JS API）** 类型的 Key。仅在本机调试时，可以把这组 Key 和配套安全密钥填入 `frontend/.env`。

```dotenv
VITE_AMAP_WEB_JS_KEY=替换为你的高德JS端Key
VITE_AMAP_SECURITY_JS_CODE=替换为该JS端Key配套的安全密钥
VITE_AMAP_SERVICE_HOST=
```

所有 `VITE_*` 变量都会对浏览器可见。公开部署时请按[高德安全密钥指南](https://lbs.amap.com/api/javascript-api-v2/guide/abc/jscode)配置服务端代理，清空 `VITE_AMAP_SECURITY_JS_CODE`，将 `VITE_AMAP_SERVICE_HOST` 设为已部署的代理地址，例如 `https://maps.example.com/_AMapService`。高德 Web 服务 Key、千问 API Key 和小红书令牌只放在后端。

### 通义千问

1. 登录[阿里云百炼](https://bailian.console.aliyun.com/)，开通模型服务，选择地域和业务空间，在 **API Key** 页面创建密钥并保存。详见[获取与配置 API Key](https://help.aliyun.com/zh/model-studio/get-api-key)。
2. 在该业务空间确认可调用的千问模型，复制对应的 **OpenAI 兼容接口 Base URL**。下面以华北 2（北京）和 `qwen-plus` 为例。
3. 编辑 `backend/.env`，同时替换模板中的密钥、地址和模型名。将下方的 `{WorkspaceId}` 连同花括号替换为业务空间 ID，或直接粘贴控制台给出的完整 Base URL。

```dotenv
LLM_API_KEY=替换为你的百炼APIKey
LLM_BASE_URL=https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
LLM_MODEL_ID=qwen-plus
LLM_TIMEOUT=120
```

密钥、接口地址与模型权限要对应同一地域和业务空间。若控制台提供北京地域通用地址，也可使用 `https://dashscope.aliyuncs.com/compatible-mode/v1`。地址填到 `/v1` 即可，客户端会补全请求路径。其他地域请查阅[百炼 OpenAI 兼容接口文档](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope)。

### 3. 启动并检查

在 Windows 双击 `START.cmd`，在 macOS 或 Linux 运行 `backend/.venv/bin/python scripts/start_project.py`。Windows 的 `START.cmd` 会自动打开首页。未填写 `AMAP_API_KEY` 时，统一启动脚本会跳过后端。

| 入口 | 如何确认 |
| --- | --- |
| [旅绘首页](http://127.0.0.1:5173/) | 能打开“创建旅行计划”，选好地点后可以生成行程 |
| [后端健康检查](http://127.0.0.1:8000/health) | 返回的 `status` 为 `healthy` 表示后端已启动 |
| [接口文档](http://127.0.0.1:8000/docs) | 可查看规划、地图和小红书接口 |

健康检查只确认服务在运行。实际生成一次行程并检查页面提示，可以进一步判断外部服务是否可用。在线调用可能消耗高德或百炼的配额。

## 小红书登录

旅绘通过本机的 **xiaohongshu-mcp** 服务获取登录二维码和读取笔记。只使用地图和行程规划时可以跳过本节。

如果连接页显示“小红书笔记尚未启用”，请先完成以下配置。关闭前端小红书开关时，挑选地点页会跳过小红书笔记查询与预加载。

### 1. 生成本机令牌

旅绘后端通过随机令牌与本机 MCP 服务通信。无需提供小红书密码或手动复制 Cookie。在项目根目录运行下面的命令，复制输出的随机字符串。

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Windows 可将 `python` 改为 `py`，macOS / Linux 可改为 `python3`。在 `backend/.env` 中把原来的 `XIAOHONGSHU_PROVIDER` 改为 `mcp`，并填写其余三项。

```dotenv
XIAOHONGSHU_PROVIDER=mcp
XIAOHONGSHU_MCP_URL=http://127.0.0.1:18060
XIAOHONGSHU_MCP_TOKEN=替换为刚才生成的随机字符串
XIAOHONGSHU_MANAGED_COOKIES=.local/xiaohongshu/personal-cookies.json
```

在 `frontend/.env` 中改为 `VITE_XIAOHONGSHU_ENABLED=true`。完成配置后[启动或重启服务](#如何重启和查看日志)。统一启动脚本检测到 `mcp` 和非空令牌后会启动小红书服务。首次运行会下载并校验 [xiaohongshu-mcp v2.7.4](https://github.com/xpzouying/xiaohongshu-mcp/releases/tag/v2.7.4)。自动安装支持 Windows x64、macOS Apple Silicon 和 Linux x64。

### 2. 扫码并确认

1. 在挑选地点页点击“小红书连接（可选）”，或直接打开[连接小红书](http://127.0.0.1:5173/connect/xiaohongshu)。
2. 看到“本地服务已连接”后点击 **获取登录二维码**。用手机上的小红书 App 扫码并确认本人发起的登录。
3. 页面会自动检查状态。二维码过期时点击“刷新二维码”，登录后应显示 **小红书已登录**。遇到额外验证时按小红书官方提示完成。
4. 点击“前往挑选地点”，在地点卡片上选择“点击读取小红书推荐与避雷”。有可用笔记时，可以查看摘要并打开原文。页面显示“模型已配置”仅代表已填写模型密钥。

登录状态保存在本机 `.local/xiaohongshu/`。如需清除本项目的登录记录，先停止小红书服务，再移除该目录下的 `personal-cookies.json` 和旧版本可能保留的 `web-profile/`。请勿分享登录二维码、令牌或会话文件。

## 常见问题

| 现象 | 排查方法 |
| --- | --- |
| 修改配置后仍显示演示数据 | 确认修改的是 `frontend/.env`，且 `VITE_DEMO_MODE=false`。停止旧的前端进程后再启动。 |
| 无法连接后端 | 先打开健康检查页。核对 `backend/.env` 中的 `AMAP_API_KEY` 和前端的 `VITE_API_BASE_URL`。 |
| 能查地点，交互地图却不显示 | 检查 JS API Key 类型、配套安全密钥或代理地址，以及 `VITE_AMAP_REST_ENABLED`。 |
| 千问返回 401 或找不到模型 | 核对百炼密钥、地域、业务空间和模型权限，确认已替换模板中原有的模型名与地址。 |
| 小红书一直显示“等待本地服务” | 检查后端和 MCP 是否已启动、令牌是否一致、端口 `18060` 是否被占用。首次下载失败时检查 GitHub 访问情况。 |
| 扫码后仍在等待 | 在手机上完成确认，再点击“检查连接状态”。遇到平台风险提示时停止反复刷新，按官方指引处理。 |

### 如何重启和查看日志

统一启动脚本会复用已监听的端口。修改配置后，请先停止对应的旧进程。使用统一启动时，日志在 `.local/logs/`。在 Windows 上可用 `netstat -ano | findstr LISTENING` 查看端口对应的 PID，在任务管理器的“详细信息”中确认进程属于本项目后再结束它。调试时也可以分别打开终端，从项目根目录执行以下命令，用 `Ctrl+C` 停止各服务。

| 服务 | Windows PowerShell | macOS / Linux |
| --- | --- | --- |
| 后端 | `.\backend\.venv\Scripts\python.exe scripts/run_local.py backend` | `backend/.venv/bin/python scripts/run_local.py backend` |
| 前端 | `.\backend\.venv\Scripts\python.exe scripts/run_local.py frontend` | `backend/.venv/bin/python scripts/run_local.py frontend` |
| 小红书（可选） | `.\backend\.venv\Scripts\python.exe scripts/run_local.py xiaohongshu` | `backend/.venv/bin/python scripts/run_local.py xiaohongshu` |

**提交代码前**，用 `git status` 检查文件清单。仓库只提供空白配置模板，请勿提交真实 `.env`、`.local/`、数据库、日志、私人行程或包含这些文件的压缩包。

## 开发与测试

欢迎通过 [Issues](https://github.com/Shirley-604/TripSketch-QR/issues) 反馈问题。提交改动前请阅读[协作指南](./CONTRIBUTING.md)。建议在独立分支上开发，通过 Pull Request 互相检查。主分支允许普通推送，禁止强制推送和删除。

前端使用 Vue 3、TypeScript 和 Vite，后端使用 FastAPI、LangGraph 和 SQLite。规划流程并行收集景点、天气、住宿与旅行灵感，再生成和校验行程，通过 SSE 向页面推送进度。详见[工作流架构与并行实验](./README_ZH.md)。

- **后端测试**　进入 `backend`，Windows 运行 `.\.venv\Scripts\python.exe -m pytest -q`，macOS / Linux 运行 `.venv/bin/python -m pytest -q`。
- **前端构建**　进入 `frontend`，先运行 `node scripts/check-function-repairs.cjs`，再运行 `npm run build`。
