"""跨平台启动入口，避免 Windows/Mac 复用虚拟环境。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from setup_local import python_path

ROOT = Path(__file__).resolve().parents[1]
mode = sys.argv[1] if len(sys.argv) > 1 else 'backend'
python = python_path()
if not python.exists():
    raise SystemExit('请先运行“初始化项目”脚本。')
if mode == 'frontend':
    npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
    # 兼容当前 Mac 项目本机安装的 Node；该目录不上传。
    local = ROOT / '.local/node-v22.16.0-darwin-arm64/bin'
    if not npm and (local / 'npm').exists():
        npm = str(local / 'npm')
        os.environ['PATH'] = str(local) + os.pathsep + os.environ.get('PATH', '')
    if not npm:
        raise SystemExit('请安装 Node.js LTS 后再启动前端。')
    command = [npm, 'run', 'dev', '--', '--host', '127.0.0.1', '--port', '5173', '--strictPort']
    cwd = ROOT / 'frontend'
elif mode in {'xiaohongshu', 'login'}:
    command = [str(python), str(ROOT / 'scripts/start_xhs_mcp.py')]
    if mode == 'login':
        command.append('--login')
    cwd = ROOT
elif mode == 'backend':
    command = [str(python), 'run.py']
    cwd = ROOT / 'backend'
else:
    raise SystemExit('未知启动模式')
raise SystemExit(subprocess.call(command, cwd=cwd))
