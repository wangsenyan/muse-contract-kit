"""Installer and full-stack Git pre-commit hook tests; run with `python3 -B -m unittest -v test_install.py`."""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from install import HOOK_BLOCK, RULE, install, uninstall, verify

EXAMPLE_MODEL = Path(__file__).resolve().parent / 'payload' / 'examples' / 'contract-hub.meta.json'


def _git(repo, args, env=None, check=True):
    merged_env = dict(os.environ)
    if env:
        merged_env.update(env)
    return subprocess.run(
        ['git', '-C', str(repo)] + args,
        capture_output=True, text=True, env=merged_env, check=check,
    )


def _init_git_repo(repo):
    _git(repo, ['init'])
    _git(repo, ['config', 'user.name', 'Muse Tester'])
    _git(repo, ['config', 'user.email', 'muse@example.com'])
    _git(repo, ['config', 'core.hooksPath', '.git/hooks'])


class InstallAndFullStackHookTests(unittest.TestCase):
    def test_non_git_install_verify_uninstall_preserves_existing_agents(self):
        for original in ('# Existing Rules', '# Existing Rules\n', '# Existing Rules\n\n'):
            with self.subTest(repr(original)), tempfile.TemporaryDirectory() as root:
                target = Path(root)
                (target / 'AGENTS.md').write_text(original, encoding='utf-8')
                with contextlib.redirect_stdout(io.StringIO()):
                    install(target)
                    verify(target)
                    self.assertTrue((target / 'muse-contracts' / 'UI-DESIGN.md').is_file())
                    self.assertTrue((target / 'muse-contracts' / 'tools' / 'ui_check.py').is_file())
                    install(target)  # Idempotent
                    uninstall(target)
                self.assertEqual((target / 'AGENTS.md').read_text(encoding='utf-8'), original)
                self.assertFalse((target / 'muse-contracts').exists())

    def test_modified_managed_file_refuses_uninstall(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root)
            with contextlib.redirect_stdout(io.StringIO()):
                install(target)
            ui_doc = target / 'muse-contracts' / 'UI-DESIGN.md'
            ui_doc.write_text(ui_doc.read_text(encoding='utf-8') + '\nCUSTOM\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '中止'):
                uninstall(target)
            self.assertIn(RULE, (target / 'AGENTS.md').read_text(encoding='utf-8'))

    def test_edited_hook_config_does_not_block_verify_or_uninstall(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root)
            with contextlib.redirect_stdout(io.StringIO()):
                install(target, engine_dirs=['src/backend/engine'])
            cfg = target / 'muse-contracts' / 'hook-config.json'
            cfg_data = json.loads(cfg.read_text(encoding='utf-8'))
            cfg_data['engine_dirs'].append('src/frontend/engine')
            cfg.write_text(json.dumps(cfg_data), encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                verify(target)
                uninstall(target)
            self.assertTrue(cfg.is_file())
            self.assertFalse((target / 'AGENTS.md').exists())

    def test_global_hooks_path_isolated_and_multi_repo_local_hook_works(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            global_hooks = root / 'global-hooks'
            global_hooks.mkdir()
            global_cfg = root / 'gitconfig'
            global_cfg.write_text(
                f'[core]\n\thooksPath = {global_hooks}\n[user]\n\tname = T\n\temail = t@e.com\n',
                encoding='utf-8',
            )
            env = {'GIT_CONFIG_GLOBAL': str(global_cfg)}
            repo_a, repo_b = root / 'repoA', root / 'repoB'
            repo_a.mkdir()
            repo_b.mkdir()
            _git(repo_a, ['init'], env=env)
            _git(repo_b, ['init'], env=env)

            old_env = os.environ.get('GIT_CONFIG_GLOBAL')
            os.environ['GIT_CONFIG_GLOBAL'] = str(global_cfg)
            try:
                # Without --local-hook, refuse to touch shared global hooksPath
                with self.assertRaisesRegex(ValueError, '全局 core.hooksPath'):
                    install(repo_a)
                self.assertEqual([], list(global_hooks.iterdir()))

                # With local_hook=True, both repos install cleanly and global-hooks stays untouched
                with contextlib.redirect_stdout(io.StringIO()):
                    install(repo_a, local_hook=True)
                    install(repo_b, local_hook=True)
                    verify(repo_a)
                    verify(repo_b)
                    self.assertEqual([], list(global_hooks.iterdir()))
                    uninstall(repo_a)
                    uninstall(repo_b)
                self.assertEqual([], list(global_hooks.iterdir()))
            finally:
                if old_env is None:
                    os.environ.pop('GIT_CONFIG_GLOBAL', None)
                else:
                    os.environ['GIT_CONFIG_GLOBAL'] = old_env

    def test_real_git_pre_commit_guards_fullstack_engines_and_model_deletion(self):
        with tempfile.TemporaryDirectory() as root:
            repo = Path(root)
            _init_git_repo(repo)
            (repo / 'src/backend/engine').mkdir(parents=True)
            (repo / 'src/frontend/engine').mkdir(parents=True)
            (repo / 'src/backend/engine/runtime.py').write_text('def run(entity):\n    return entity\n', encoding='utf-8')
            (repo / 'src/frontend/engine/renderer.ts').write_text(
                'export function render(entity: string) { return entity; }\n', encoding='utf-8'
            )
            model_path = repo / 'app.meta.json'
            model_path.write_text(EXAMPLE_MODEL.read_text(encoding='utf-8'), encoding='utf-8')

            with contextlib.redirect_stdout(io.StringIO()):
                install(repo, engine_dirs=['src/backend/engine', 'src/frontend/engine'])
                verify(repo)

            # 1. Valid initial commit succeeds
            _git(repo, ['add', 'app.meta.json', 'src/backend/engine/runtime.py', 'src/frontend/engine/renderer.ts'])
            res_ok = _git(repo, ['-c', 'commit.gpgsign=false', 'commit', '-m', 'init valid fullstack model'], check=False)
            self.assertEqual(0, res_ok.returncode, res_ok.stdout + res_ok.stderr)

            # 2. Weakening required: true -> false is blocked
            data = json.loads(model_path.read_text(encoding='utf-8'))
            data['entities']['contract']['fields']['title']['required'] = False
            model_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            _git(repo, ['add', 'app.meta.json'])
            res_weak = _git(repo, ['-c', 'commit.gpgsign=false', 'commit', '-m', 'weaken required'], check=False)
            self.assertNotEqual(0, res_weak.returncode)

            # 3. Breaking std type blocked unless MUSE_ALLOW_BREAKING_STD=1
            data['entities']['contract']['fields']['title']['required'] = True
            data['entities']['contract']['fields']['signed_date']['type'] = 'string'
            model_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            _git(repo, ['add', 'app.meta.json'])
            res_type_blocked = _git(repo, ['-c', 'commit.gpgsign=false', 'commit', '-m', 'change std type'], check=False)
            self.assertNotEqual(0, res_type_blocked.returncode)

            res_type_allowed = _git(
                repo,
                ['-c', 'commit.gpgsign=false', 'commit', '-m', 'approved std type change'],
                env={'MUSE_ALLOW_BREAKING_STD': '1'},
                check=False,
            )
            self.assertEqual(0, res_type_allowed.returncode, res_type_allowed.stdout + res_type_allowed.stderr)

            # 4. Hardcoded entity name with backticks in frontend generic engine is blocked by pre-commit
            (repo / 'src/frontend/engine/renderer.ts').write_text(
                'export function render(entity: string) {\n'
                '  if (entity === `contract`) return "custom";\n'
                '  return entity;\n'
                '}\n',
                encoding='utf-8',
            )
            _git(repo, ['add', 'src/frontend/engine/renderer.ts'])
            res_fe_dirty = _git(repo, ['-c', 'commit.gpgsign=false', 'commit', '-m', 'dirty frontend engine'], check=False)
            self.assertNotEqual(0, res_fe_dirty.returncode)
            self.assertIn('M05_ENGINE_PURITY', res_fe_dirty.stdout + res_fe_dirty.stderr)

            # Restore clean engine, then verify git rm app.meta.json is blocked by pre-commit
            _git(repo, ['reset', 'HEAD', 'src/frontend/engine/renderer.ts'])
            (repo / 'src/frontend/engine/renderer.ts').write_text(
                'export function render(entity: string) { return entity; }\n', encoding='utf-8'
            )
            _git(repo, ['rm', 'app.meta.json'])
            res_rm = _git(repo, ['-c', 'commit.gpgsign=false', 'commit', '-m', 'delete model'], check=False)
            self.assertNotEqual(0, res_rm.returncode)
            self.assertIn('MUSE_ALLOW_BREAKING_STD=1', res_rm.stderr)

    def test_existing_pre_commit_hook_preserved_and_restored_on_uninstall(self):
        with tempfile.TemporaryDirectory() as root:
            repo = Path(root)
            _init_git_repo(repo)
            hook = repo / '.git/hooks/pre-commit'
            orig_hook = '#!/bin/sh\necho "existing-custom-hook"\n'
            hook.write_text(orig_hook, encoding='utf-8')
            os.chmod(hook, 0o755)

            with contextlib.redirect_stdout(io.StringIO()):
                install(repo)
                verify(repo)
            self.assertIn(HOOK_BLOCK, hook.read_text(encoding='utf-8'))
            self.assertIn('existing-custom-hook', hook.read_text(encoding='utf-8'))

            with contextlib.redirect_stdout(io.StringIO()):
                uninstall(repo)
            self.assertEqual(orig_hook, hook.read_text(encoding='utf-8'))
            self.assertFalse((repo / 'muse-contracts').exists())


if __name__ == '__main__':
    unittest.main()
