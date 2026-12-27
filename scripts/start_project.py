"""Unified local startup; reuses listening services and keeps logs in .local/logs."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from setup_local import python_path
from dotenv import dotenv_values
ROOT=Path(__file__).resolve().parents[1]
LOGS=ROOT/'.local/logs'
LOGS.mkdir(parents=True,exist_ok=True)

def listening(port):
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=1): return True
    except OSError: return False

def start(label,port,command,cwd):
    if listening(port):
        print(f'{label}: already running on {port}');return
    with (LOGS/f'{label}.out.log').open('a',encoding='utf-8') as out, (LOGS/f'{label}.err.log').open('a',encoding='utf-8') as err:
        subprocess.Popen(command,cwd=cwd,stdout=out,stderr=err,
            env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0,
            start_new_session=os.name!='nt')
    print(f'{label}: starting; logs in {LOGS}')

python=python_path()
if not python.exists():raise SystemExit('Run project initialization first.')
portable_node=ROOT/'.local/node-v22.24.0-win-x64/node.exe'
node=str(portable_node) if portable_node.is_file() else shutil.which('node')
if not node:
    candidates=[ROOT/'.local/node-v22.16.0-darwin-arm64/bin/node', Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe']
    node=next((str(path) for path in candidates if path.exists()),None)
if not node:raise SystemExit('Install Node.js LTS first.')
settings = {**dotenv_values(ROOT / 'backend/.env'), **os.environ}
if settings.get('AMAP_API_KEY'):
    start('backend',8000,[str(python),'-m','uvicorn','app.api.main:app','--host','127.0.0.1','--port','8000'],ROOT/'backend')
else:
    print('AMAP_API_KEY is empty. Starting the frontend only (VITE_DEMO_MODE=true).')
start('frontend',5173,[node,'node_modules/vite/bin/vite.js','--host','127.0.0.1','--port','5173','--strictPort'],ROOT/'frontend')
if ('--without-xhs' not in sys.argv and settings.get('XIAOHONGSHU_PROVIDER') == 'mcp'
        and settings.get('XIAOHONGSHU_MCP_TOKEN')):
    start('xiaohongshu',18060,[str(python),str(ROOT/'scripts/start_xhs_mcp.py')],ROOT)
print('Open http://127.0.0.1:5173 ; Xiaohongshu status: /connect/xiaohongshu')
