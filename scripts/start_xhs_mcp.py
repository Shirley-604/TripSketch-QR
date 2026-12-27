"""用项目隔离会话启动本机小红书 MCP。"""
import os
import sys
from pathlib import Path
from dotenv import dotenv_values
from install_xhs import install

root = Path(__file__).resolve().parents[1]
local = root / '.local' / 'xiaohongshu'
local.mkdir(parents=True, exist_ok=True)
local.chmod(0o700)
settings = dotenv_values(root / 'backend' / '.env')
env = {**os.environ, 'AUTH_TOKEN': settings.get('XIAOHONGSHU_MCP_TOKEN', ''),
       'COOKIES_PATH': str(local / 'personal-cookies.json')}
# The verified Windows browser is installed within this delivery package.
browser_cache = root / '.local' / 'browser-cache'
if os.name == 'nt' and not (local / 'xiaohongshu-mcp-direct.exe').is_file() and (browser_cache / 'xiaohongshu-mcp' / 'browser' / '148.0.7778.215' / 'browser' / 'chrome.exe').is_file():
    env['LOCALAPPDATA'] = str(browser_cache)
if os.name == 'nt':
    env.pop('TRIPSKETCH_CHROME', None)
    for var in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        if os.environ.get(var):
            chrome = Path(os.environ[var]) / 'Google/Chrome/Application/chrome.exe'
            if chrome.is_file():
                env['TRIPSKETCH_CHROME'] = str(chrome)
                break
os.umask(0o077)
os.chdir(local)
import subprocess

login = '--login' in sys.argv
name = 'xiaohongshu-login' if login else 'xiaohongshu-mcp'
if login:
    raise SystemExit('请先启动全部服务，再访问 http://127.0.0.1:5173/connect/xiaohongshu 扫码。')
direct = local / 'xiaohongshu-mcp-direct.exe'
executable = direct if os.name == 'nt' and direct.is_file() else install(name, local)
sys.exit(subprocess.call([str(executable), '-headless=true', '-port', '127.0.0.1:18060'], env=env))
