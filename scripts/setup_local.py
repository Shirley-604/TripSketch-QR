"""初始化本机环境，首次安装只复制示例配置。"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]


def python_path(system_name=None):
    return ROOT / 'backend' / '.venv' / ('Scripts/python.exe' if (system_name or os.name) == 'nt' else 'bin/python')


def copy_initial_config():
    for component in ('backend', 'frontend'):
        target = ROOT / component / '.env'
        if target.exists():
            continue
        original = target.with_name('.env.example')
        if original.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, target)
            if os.name != 'nt':
                target.chmod(0o600)


def main():
    if sys.version_info < (3, 12):
        raise SystemExit('请安装 Python 3.12 或更新版本，再运行初始化脚本。')
    copy_initial_config()
    python = python_path()
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(ROOT / 'backend/.venv')
    pip_command = [str(python), '-m', 'pip', 'install', '-c', str(ROOT / 'backend/constraints.txt'), '-r', str(ROOT / 'backend/requirements.txt')]
    wheelhouse = ROOT / 'installers' / 'wheelhouse'
    if wheelhouse.is_dir() and sys.version_info[:2] == (3, 13):
        installed = subprocess.run([*pip_command, '--no-index', '--find-links', str(wheelhouse)])
        if installed.returncode:
            subprocess.run([*pip_command, '--find-links', str(wheelhouse)], check=True)
    else:
        subprocess.run(pip_command, check=True)
    npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
    if not npm:
        raise SystemExit('后端已安装。请安装 Node.js LTS（含 npm），然后重新初始化。')
    npm_command = [npm, 'ci', '--no-audit', '--no-fund']
    npm_cache = ROOT / 'installers' / 'npm-cache'
    if npm_cache.is_dir():
        npm_command.extend(['--cache', str(npm_cache), '--prefer-offline'])
    subprocess.run(npm_command, cwd=ROOT / 'frontend', check=True)
    print('初始化完成。分别运行启动后端、启动前端、启动小红书脚本；小红书程序按系统自动安装。')


if __name__ == '__main__':
    main()
