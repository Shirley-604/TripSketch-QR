import importlib.util
from pathlib import Path
from types import SimpleNamespace
import pytest
from app.config import Settings, PROJECT_ROOT, BACKEND_ROOT

ROOT=Path(__file__).resolve().parents[2]


def load_script(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'scripts'/f'{name}.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def test_correct_platform_programs():
    installer=load_script('install_xhs')
    assert installer.asset_name('xiaohongshu-mcp','Windows','AMD64')=='xiaohongshu-mcp-windows-amd64.exe'
    assert installer.asset_name('xiaohongshu-mcp','Darwin','arm64')=='xiaohongshu-mcp-darwin-arm64'
    with pytest.raises(ValueError):installer.asset_name('xiaohongshu-mcp','Darwin','x86_64')


def test_venv_is_local_to_backend():
    setup=load_script('setup_local')
    assert setup.python_path('nt')==ROOT/'backend/.venv/Scripts/python.exe'
    assert setup.python_path('posix')==ROOT/'backend/.venv/bin/python'


def test_relative_paths_are_independent_of_working_directory():
    assert Settings.resolve_local_path('.local/xiaohongshu/cookies.json',SimpleNamespace(field_name='xiaohongshu_managed_cookies'))==str(PROJECT_ROOT/'.local/xiaohongshu/cookies.json')
    assert Settings.resolve_local_path('data/trip_planner.sqlite3',SimpleNamespace(field_name='sqlite_db_path'))==str(BACKEND_ROOT/'data/trip_planner.sqlite3')


def test_initial_setup_preserves_existing_config(tmp_path,monkeypatch):
    setup=load_script('setup_local');monkeypatch.setattr(setup,'ROOT',tmp_path)
    shared=tmp_path/'.team-private';shared.mkdir()
    (shared/'backend.env').write_text('private=true')
    (shared/'trip_planner.sqlite3').write_bytes(b'private')
    (tmp_path/'backend').mkdir()
    (tmp_path/'backend/.env.example').write_text('example=true')
    setup.copy_initial_config()
    assert not (tmp_path/'backend/data/trip_planner.sqlite3').exists()
    target=tmp_path/'backend/.env';assert target.read_text()=='example=true'
    target.write_text('my-local-config=true')
    setup.copy_initial_config()
    assert target.read_text()=='my-local-config=true'
