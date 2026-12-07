#!/usr/bin/env python3
"""Install Muse v3.2 full-stack contracts, UI design spec & Git pre-commit checker (Python 3.9+, stdlib only)."""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BUNDLE = Path(__file__).resolve().parent / 'payload'
TARGET_NAME = 'muse-contracts'
STATE_NAME = '.installation.json'
CONFIG_NAME = 'hook-config.json'

AGENTS_BEGIN = '<!-- BEGIN MUSE-CONTRACT-KIT v3.2 -->'
AGENTS_END = '<!-- END MUSE-CONTRACT-KIT v3.2 -->'
RULE = (
    f'{AGENTS_BEGIN}\n'
    '本项目使用 `muse-contracts/SKILL.md` 与 `muse-contracts/UI-DESIGN.md` 作为 Muse 全栈元数据与前端体验规范。\n'
    '开发前必须先定义/读取项目 `*.meta.json` 单一真相源元模型（标准对象/语义字段/关系/规则/视图6态/语义Token）。\n'
    '提交时 `pre-commit` 钩子会自动运行 `muse-contracts/tools/check.py --pre-commit`；\n'
    '不得修改校验器、配置或绕过门禁伪造 PASS；前端界面需经 `ui_check.py` 与真实截图验收。\n'
    f'{AGENTS_END}\n'
)

HOOK_BEGIN = '# BEGIN MUSE-CONTRACT-PRE-COMMIT v3.2'
HOOK_END = '# END MUSE-CONTRACT-PRE-COMMIT v3.2'
HOOK_BLOCK = (
    f'{HOOK_BEGIN}\n'
    '_MUSE_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"\n'
    'if [ -f "$_MUSE_ROOT/muse-contracts/tools/check.py" ]; then\n'
    '  python3 -B "$_MUSE_ROOT/muse-contracts/tools/check.py" --pre-commit || exit 1\n'
    'fi\n'
    f'{HOOK_END}\n'
)

DEFAULT_IGNORE_DIRS = [
    'muse-contracts', 'node_modules', '.git', 'dist',
    'build', 'target', '.venv', 'venv', '__pycache__',
]


def sha256(file):
    h = hashlib.sha256()
    with file.open('rb') as f:
        for part in iter(lambda: f.read(65536), b''):
            h.update(part)
    return h.hexdigest()


def managed_files(base):
    return {
        str(p.relative_to(base)).replace('\\', '/'): sha256(p)
        for p in sorted(base.rglob('*'))
        if p.is_file() and p.name not in (STATE_NAME, CONFIG_NAME) and '__pycache__' not in p.parts
    }


def read_state(dest):
    statefile = dest / STATE_NAME
    if not statefile.is_file():
        raise ValueError('目录已存在但没有安装清单，不允许覆盖或删除。')
    state = json.loads(statefile.read_text(encoding='utf-8'))
    if state.get('version') != 32 or not isinstance(state.get('files'), dict):
        raise ValueError('安装清单格式或版本不受支持。')
    return state


def _resolve_git_hook_context(target):
    hooks_res = subprocess.run(
        ['git', '-C', str(target), 'rev-parse', '--git-path', 'hooks'],
        capture_output=True, text=True, check=False,
    )
    common_res = subprocess.run(
        ['git', '-C', str(target), 'rev-parse', '--git-common-dir'],
        capture_output=True, text=True, check=False,
    )
    if hooks_res.returncode != 0 or common_res.returncode != 0:
        return None, None
    raw_hooks = Path(hooks_res.stdout.strip())
    raw_common = Path(common_res.stdout.strip())
    hooks_dir = raw_hooks.resolve() if raw_hooks.is_absolute() else (target / raw_hooks).resolve()
    common_dir = raw_common.resolve() if raw_common.is_absolute() else (target / raw_common).resolve()
    return hooks_dir, common_dir


def _has_trailing_unconditional_exit(content):
    lines = [ln.strip() for ln in content.splitlines() if ln.strip() and not ln.strip().startswith('#')]
    if not lines:
        return False
    return bool(re.match(r'^exit(?:\s+\d+)?$', lines[-1]))


def inspect(target, dest, state):
    errors = []
    for rel, expected in state['files'].items():
        p = dest / rel
        if '..' in Path(rel).parts or p.is_symlink() or not p.is_file():
            errors.append(f'文件缺失或不安全：{rel}')
        elif sha256(p) != expected:
            errors.append(f'文件被修改：{rel}')
    agents = target / 'AGENTS.md'
    if not agents.is_file() or RULE not in agents.read_text(encoding='utf-8'):
        errors.append('项目根目录 AGENTS.md 缺少或改变了安装声明。')
    if state.get('hook_installed'):
        hook_path = Path(state['hook_path'])
        if hook_path.is_symlink() or not hook_path.is_file():
            errors.append(f'Git pre-commit 钩子缺失或不安全：{hook_path}')
        else:
            if not os.access(hook_path, os.X_OK):
                errors.append(f'Git pre-commit 钩子缺少可执行权限：{hook_path}')
            if HOOK_BLOCK not in hook_path.read_text(encoding='utf-8'):
                errors.append(f'Git pre-commit 钩子缺少或改变了 Muse 校验片段：{hook_path}')
    return errors


def install(target, engine_dirs=None, no_hook=False, local_hook=False):
    dest = target / TARGET_NAME
    if dest.exists():
        try:
            errors = inspect(target, dest, read_state(dest))
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            raise ValueError(f'已有同名目录，无法安全安装：{exc}') from exc
        if errors:
            raise ValueError('已存在安装但校验未通过：\n' + '\n'.join(errors))
        print('PASS: 已安装且文件完整，无需重复安装。')
        return

    if not BUNDLE.is_dir():
        raise ValueError('安装包不完整：缺少 payload/。')
    for req in ('SKILL.md', 'UI-DESIGN.md', 'meta-model.schema.json', 'tools/check.py', 'tools/ui_check.py'):
        if not (BUNDLE / req).is_file():
            raise ValueError(f'安装包缺少必要文件：{req}')

    agents = target / 'AGENTS.md'
    if agents.is_symlink():
        raise ValueError('为防止修改外部文件，不支持符号链接 AGENTS.md。')
    was_existing_agents = agents.exists()
    if was_existing_agents and not agents.is_file():
        raise ValueError('项目根目录 AGENTS.md 不是普通文件。')
    orig_agents = agents.read_text(encoding='utf-8') if was_existing_agents else ''
    if AGENTS_BEGIN in orig_agents or AGENTS_END in orig_agents:
        raise ValueError('项目根 AGENTS.md 已含相同安装标记，拒绝重复注入。')

    hook_installed = False
    hook_path = None
    was_existing_hook = False
    orig_hook = ''
    orig_hook_mode = 0o755
    hook_prefix = ''
    set_local_hooks_path = False

    hooks_dir, common_dir = (None, None) if no_hook else _resolve_git_hook_context(target)
    if hooks_dir is not None and common_dir is not None:
        is_repo_local = hooks_dir.is_relative_to(target) or hooks_dir.is_relative_to(common_dir)
        if not is_repo_local:
            if local_hook:
                local_hooks = (common_dir / 'hooks').resolve()
                cfg_val = local_hooks.relative_to(target).as_posix() if local_hooks.is_relative_to(target) else str(local_hooks)
                res_cfg = subprocess.run(
                    ['git', '-C', str(target), 'config', '--local', 'core.hooksPath', cfg_val],
                    capture_output=True, text=True, check=False,
                )
                if res_cfg.returncode != 0:
                    raise ValueError(f'无法为当前仓库设置本地 core.hooksPath：{res_cfg.stderr.strip()}')
                hooks_dir = local_hooks
                set_local_hooks_path = True
            else:
                raise ValueError(
                    f'检测到 Git 全局 core.hooksPath 指向外部目录（{hooks_dir}），为避免多项目相互覆盖，拒绝修改共享全局钩子。'
                    '请加 `--local-hook` 为当前仓库启用本地钩子，或加 `--no-hook` 跳过钩子安装。'
                )

        hook_path = hooks_dir / 'pre-commit'
        if hook_path.is_symlink():
            raise ValueError('为防止修改外部文件，不支持符号链接 pre-commit 钩子。')
        was_existing_hook = hook_path.exists()
        if was_existing_hook and not hook_path.is_file():
            raise ValueError('pre-commit 不是普通文件。')
        if was_existing_hook:
            orig_hook = hook_path.read_text(encoding='utf-8')
            orig_hook_mode = hook_path.stat().st_mode
            if HOOK_BEGIN in orig_hook or HOOK_END in orig_hook:
                raise ValueError('Git pre-commit 钩子已含相同安装标记，拒绝重复注入。')
            if _has_trailing_unconditional_exit(orig_hook):
                raise ValueError('现有 pre-commit 钩子末尾存在无条件 exit，请先手动调整或使用 --no-hook 安装。')
            hook_prefix = '' if not orig_hook or orig_hook.endswith('\n\n') else ('\n' if orig_hook.endswith('\n') else '\n\n')
        else:
            hook_prefix = '#!/bin/sh\nset -e\n\n'
        hook_installed = True

    files = managed_files(BUNDLE)
    norm_engines = [d.strip().strip('/').replace('\\', '/') for d in (engine_dirs or []) if d and d.strip('/')]
    hook_cfg = {
        'meta_suffix': '.meta.json',
        'ignore_dirs': DEFAULT_IGNORE_DIRS,
        'engine_dirs': norm_engines,
        'purity_ignore_entities': [],
        'check_baseline': True,
    }
    cfg_text = json.dumps(hook_cfg, ensure_ascii=False, indent=2) + '\n'

    try:
        shutil.copytree(BUNDLE, dest, symlinks=False, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        cfg_file = dest / CONFIG_NAME
        cfg_file.write_text(cfg_text, encoding='utf-8')
        config_sha = sha256(cfg_file)

        agents_prefix = '' if not orig_agents or orig_agents.endswith('\n\n') else ('\n' if orig_agents.endswith('\n') else '\n\n')
        state = {
            'version': 32,
            'files': files,
            'created_root_agents': not was_existing_agents,
            'agents_separator': agents_prefix,
            'config_sha256': config_sha,
            'hook_installed': hook_installed,
            'hook_path': str(hook_path) if hook_path else '',
            'created_hook': hook_installed and not was_existing_hook,
            'hook_prefix': hook_prefix,
            'set_local_hooks_path': set_local_hooks_path,
        }
        (dest / STATE_NAME).write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        agents.write_text(orig_agents + agents_prefix + RULE, encoding='utf-8')

        if hook_installed and hook_path is not None:
            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text(orig_hook + hook_prefix + HOOK_BLOCK, encoding='utf-8')
            os.chmod(hook_path, orig_hook_mode | 0o111)
    except Exception:
        if dest.exists():
            shutil.rmtree(dest)
        try:
            if was_existing_agents:
                agents.write_text(orig_agents, encoding='utf-8')
            elif agents.exists():
                agents.unlink()
        except OSError:
            pass
        if hook_installed and hook_path is not None:
            try:
                if was_existing_hook:
                    hook_path.write_text(orig_hook, encoding='utf-8')
                    os.chmod(hook_path, orig_hook_mode)
                elif hook_path.exists():
                    hook_path.unlink()
            except OSError:
                pass
        if set_local_hooks_path:
            subprocess.run(['git', '-C', str(target), 'config', '--local', '--unset', 'core.hooksPath'], check=False)
        raise

    print(f'PASS: 已安装到 {dest}')
    print(f'PASS: 项目规则已登记到 {agents}')
    print(f'PASS: 钩子配置已写入 {dest / CONFIG_NAME} (engine_dirs={norm_engines})')
    if hook_installed and hook_path is not None:
        print(f'PASS: Git pre-commit 钩子已安装到 {hook_path}')
    elif no_hook:
        print('INFO: 已按 --no-hook 跳过 Git pre-commit 钩子安装。')
    else:
        print('WARN: 目标目录不是 Git 仓库，已跳过 Git pre-commit 钩子安装。')
    if importlib.util.find_spec('jsonschema') is None:
        print("提示：尚未检测到 jsonschema，请运行 `python3 -m pip install 'jsonschema>=4.19,<5'` 后再触发 pre-commit 校验。")


def verify(target):
    dest = target / TARGET_NAME
    state = read_state(dest)
    errors = inspect(target, dest, state)
    if errors:
        raise ValueError('\n'.join(errors))
    msg = f'PASS: {len(state["files"])} 个托管文件的 SHA-256 与根目录规则均匹配'
    if state.get('hook_installed'):
        msg += '，pre-commit 钩子已就绪。'
    else:
        msg += '（未安装 Git 钩子）。'
    print(msg)


def uninstall(target):
    dest = target / TARGET_NAME
    state = read_state(dest)
    errors = inspect(target, dest, state)
    if errors:
        raise ValueError('为保护已有修改，卸载已中止；请先处理以下差异：\n' + '\n'.join(errors))

    agents = target / 'AGENTS.md'
    content = agents.read_text(encoding='utf-8')
    fragment = state.get('agents_separator', '') + RULE
    if fragment not in content:
        raise ValueError('根 AGENTS.md 不包含原安装片段，停止卸载以免破坏原文件。')

    if state.get('hook_installed'):
        hook_path = Path(state['hook_path'])
        hook_content = hook_path.read_text(encoding='utf-8')
        hook_fragment = state.get('hook_prefix', '') + HOOK_BLOCK
        if hook_fragment not in hook_content:
            raise ValueError('Git pre-commit 钩子不包含原安装片段，停止卸载以免破坏原文件。')
        rem_hook = hook_content.replace(hook_fragment, '', 1)
        if state.get('created_hook') and not rem_hook:
            hook_path.unlink()
        else:
            hook_path.write_text(rem_hook, encoding='utf-8')
        if state.get('set_local_hooks_path'):
            subprocess.run(['git', '-C', str(target), 'config', '--local', '--unset', 'core.hooksPath'], check=False)

    remaining = content.replace(fragment, '', 1)
    if state['created_root_agents'] and not remaining:
        agents.unlink()
    else:
        agents.write_text(remaining, encoding='utf-8')

    for rel in state['files']:
        (dest / rel).unlink()

    cfg_file = dest / CONFIG_NAME
    preserved_cfg = False
    if cfg_file.is_file():
        if sha256(cfg_file) == state.get('config_sha256'):
            cfg_file.unlink()
        else:
            preserved_cfg = True

    (dest / STATE_NAME).unlink()
    for folder in sorted((p for p in dest.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            folder.rmdir()
        except OSError:
            pass
    try:
        dest.rmdir()
        print('PASS: 托管文件、项目规则与 pre-commit 钩子已安全卸载。')
    except OSError:
        note = '（含已修改的 hook-config.json）' if preserved_cfg else ''
        print(f'PASS: 托管文件与钩子已卸载；用户保留文件{note}位于 {dest}')


def main():
    parser = argparse.ArgumentParser(description='Muse v3.2 全栈契约、UI 规范与 Git pre-commit 安装器（Python 3.9+ 标准库）')
    parser.add_argument('action', choices=['install', 'verify', 'uninstall'])
    parser.add_argument('--target', required=True, help='已有 Muse 工程根目录')
    parser.add_argument('--engine-dir', action='append', default=[], help='通用引擎源码目录（前后端均可多次传入，仅 install 有效）')
    parser.add_argument('--local-hook', action='store_true', help='存在全局 core.hooksPath 时为当前仓库单独启用本地 .git/hooks')
    parser.add_argument('--no-hook', action='store_true', help='仅安装规范与校验器，不安装 Git pre-commit 钩子')
    args = parser.parse_args()

    target = Path(args.target).expanduser().resolve()
    if not target.is_dir():
        parser.error('目标工程目录不存在。请先创建或检出工程，再安装。')
    try:
        if args.action == 'install':
            install(target, engine_dirs=args.engine_dir, no_hook=args.no_hook, local_hook=args.local_hook)
        elif args.action == 'verify':
            verify(target)
        else:
            uninstall(target)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print('FAIL: ' + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
