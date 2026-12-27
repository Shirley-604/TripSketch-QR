# 旅绘协作指南

[@Shirley-604](https://github.com/Shirley-604) 和 [@zzy111000](https://github.com/zzy111000) 共同开发旅绘。初次运行请看 [README](./README.md#在线运行)。每个人在自己的电脑上配置密钥和小红书登录状态。

## 从一个小改动开始

1. 在 [Issues](https://github.com/Shirley-604/TripSketch-QR/issues) 说明要解决的问题、预期效果和验证方式。两人同时改同一页面时，先商量各自负责的文件。
2. 确认 `git status` 中没有未处理的改动，从最新的 `main` 创建分支。功能用 `feat/`，修复用 `fix/`，文档用 `docs/`。以下以修改首页说明为例。

```bash
git switch main
git pull --ff-only origin main
git switch -c docs/quick-start
```

3. 完成修改后只暂存相关文件。先看差异，再提交并推送。

```bash
git add README.md
git diff --cached --check
git diff --cached
git commit -m "补充首次启动步骤"
git push -u origin docs/quick-start
```

4. 在 GitHub 发起指向 `main` 的 Pull Request，按模板写明影响范围和测试结果。建议请另一位开发者检查，确认后合并。合并后切回 `main` 并再次运行 `git pull --ff-only origin main`。

**主分支保护**　`main` 禁止删除和强制推送。普通推送仍可用，Pull Request 和同伴审核是建议流程。需要撤销已发布的普通提交时，使用 `git revert` 创建反向提交并复查差异，保留队友的历史。

## 提交前检查

| 改动 | 如何验证 |
| --- | --- |
| 前端 | 在 `frontend` 中运行 `node scripts/check-function-repairs.cjs` 和 `npm run build`。 |
| 后端 | 在 `backend` 中运行 `./.venv/Scripts/python.exe -m pytest -q`（Windows）或 `.venv/bin/python -m pytest -q`（macOS / Linux）。 |
| 规划流程 | 用上海或北京创建行程，选几个地点，生成行程，检查每天的时间、地点和复制结果。用手机宽度检查按钮是否可用。 |
| 外部服务 | 说明是否在本机实际测试了高德、千问或小红书。未启用的服务请标注“未测试”。 |
| 文档 | 在 GitHub 预览表格、图片和链接，核对命令的执行目录与示例变量。 |

## 保护个人数据

- 只提交空白的 `.env.example`。请勿上传真实 `.env`、`.local/`、Cookie、二维码、日志、数据库、私有行程或整包备份。
- 截图和复现步骤使用示例行程，避开账号资料、酒店地址和密钥。检查 Issue、PR 的正文与附件。
- 若发现凭据误传，请立即在服务提供方撤销或轮换，并私下告知队友。不要在公开讨论中粘贴原值。
