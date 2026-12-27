"""从指定官方 Release 获取当前操作系统的小红书程序，校验 SHA256。"""
import hashlib
import json
import os
from pathlib import Path
import platform
import urllib.request

VERSION = 'v2.7.4'


def asset_name(name, system=None, machine=None):
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    if system == 'Windows' and machine in {'amd64', 'x86_64'}:
        return name + '-windows-amd64.exe'
    if system == 'Darwin' and machine in {'arm64', 'aarch64'}:
        return name + '-darwin-arm64'
    if system == 'Linux' and machine in {'amd64', 'x86_64'}:
        return name + '-linux-amd64'
    raise ValueError(f'当前固定版本不支持 {system}/{machine}，请查看官方 Release 支持的平台。')


def install(name, directory):
    filename = asset_name(name)
    destination = Path(directory) / (name + ('.exe' if platform.system() == 'Windows' else ''))
    if destination.exists():
        return destination
    print(f'首次安装 {filename}，请等待官方安装包下载……', flush=True)
    request = urllib.request.Request(f'https://api.github.com/repos/xpzouying/xiaohongshu-mcp/releases/tags/{VERSION}', headers={'User-Agent': 'trip-planner-setup'})
    with urllib.request.urlopen(request, timeout=30) as response:
        release = json.load(response)
    asset = next(a for a in release['assets'] if a['name'] == filename)
    expected = asset.get('digest', '')
    if not expected.startswith('sha256:'):
        raise ValueError('官方 Release 未提供 SHA256，停止自动安装，请人工核对。')
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + '.download')
    try:
        with urllib.request.urlopen(asset['browser_download_url'], timeout=600) as response, temporary.open('wb') as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
        if hashlib.sha256(temporary.read_bytes()).hexdigest() != expected.split(':', 1)[1]:
            raise ValueError('安装包 SHA256 不匹配，停止安装。')
        temporary.chmod(0o700)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination
