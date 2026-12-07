import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from check import check_model, run_pre_commit

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/contract-hub.meta.json'


class MetaCheckTests(unittest.TestCase):
    def _run_mutated(self, mutator, baseline=None, allow_breaking_std=False, engine_dirs=None, base_dir=None, purity_ignore=None):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            data = json.loads(EXAMPLE.read_text(encoding='utf-8'))
            mutator(data)
            model_file = tmp / 'app.meta.json'
            model_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            base_file = None
            if baseline is not None:
                base_file = tmp / 'base.meta.json'
                base_file.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding='utf-8')
            return check_model(
                model_file,
                schema_path=ROOT / 'meta-model.schema.json',
                baseline_path=base_file,
                allow_breaking_std=allow_breaking_std,
                engine_dirs=engine_dirs,
                base_dir=base_dir,
                purity_ignore_entities=purity_ignore,
            )

    def _assert_check_failed(self, res, check_id):
        self.assertEqual('FAIL', res['overall'], res['checks'])
        self.assertEqual('FAIL', next(c for c in res['checks'] if c['id'] == check_id)['status'], res['checks'])

    def test_example_passes_and_marks_optional_checks_skipped(self):
        res = check_model(EXAMPLE, schema_path=ROOT / 'meta-model.schema.json')
        self.assertEqual('PASS', res['overall'], res['checks'])
        statuses = {c['id']: c['status'] for c in res['checks']}
        self.assertEqual('PASS', statuses['M01_SCHEMA'])
        self.assertEqual('PASS', statuses['M02_DOMAIN_INTEGRITY'])
        self.assertEqual('PASS', statuses['M03_VIEW_PROJECTION'])
        self.assertEqual('SKIPPED', statuses['M04_STD_COMPATIBILITY'])
        self.assertEqual('SKIPPED', statuses['M05_ENGINE_PURITY'])

    def test_garbage_and_empty_parens_formula_rejected(self):
        res_garbage = self._run_mutated(
            lambda d: d['entities']['contract']['fields']['total_amount'].update(
                formula='SUM(nonexistent_table.ghost_col) ???'
            )
        )
        self._assert_check_failed(res_garbage, 'M02_DOMAIN_INTEGRITY')

        res_empty_parens = self._run_mutated(
            lambda d: d['entities']['contract']['fields']['total_amount'].update(formula='()')
        )
        self._assert_check_failed(res_empty_parens, 'M02_DOMAIN_INTEGRITY')

    def test_garbage_rule_and_unknown_field_ref_rejected(self):
        res_syntax = self._run_mutated(
            lambda d: d['entities']['contract']['rules'][0].update(expression='NOT EVEN VALID SYNTAX @@@')
        )
        self._assert_check_failed(res_syntax, 'M02_DOMAIN_INTEGRITY')

        res_ref = self._run_mutated(
            lambda d: d['entities']['contract']['rules'][0].update(expression='ghost_field > 0')
        )
        self._assert_check_failed(res_ref, 'M02_DOMAIN_INTEGRITY')

    def test_bogus_operation_param_type_rejected(self):
        res = self._run_mutated(
            lambda d: d['operations']['create-contract']['input'].update(totally_bogus='banana_type')
        )
        self._assert_check_failed(res, 'M02_DOMAIN_INTEGRITY')

    def test_std_compatibility_blocks_breaking_changes_rules_confirm_and_weakening(self):
        base = json.loads(EXAMPLE.read_text(encoding='utf-8'))

        res_add = self._run_mutated(
            lambda d: d['entities']['contract']['fields'].update(
                priority={'label': '优先级', 'type': 'enum', 'is_std': True, 'required': False, 'values': ['low', 'high']}
            ),
            baseline=base,
        )
        self.assertEqual('PASS', res_add['overall'], res_add['checks'])

        res_req = self._run_mutated(
            lambda d: d['entities']['contract']['fields']['title'].update(required=False),
            baseline=base,
        )
        self._assert_check_failed(res_req, 'M04_STD_COMPATIBILITY')

        res_perm = self._run_mutated(
            lambda d: d['operations']['activate-contract'].update(permission='public:anyone'),
            baseline=base,
        )
        self._assert_check_failed(res_perm, 'M04_STD_COMPATIBILITY')

        res_drop_rules = self._run_mutated(
            lambda d: d['entities']['contract'].pop('rules', None),
            baseline=base,
        )
        self._assert_check_failed(res_drop_rules, 'M04_STD_COMPATIBILITY')

        res_drop_confirm = self._run_mutated(
            lambda d: d['views']['contract-detail']['actions']['close'].pop('confirm', None),
            baseline=base,
        )
        self._assert_check_failed(res_drop_confirm, 'M04_STD_COMPATIBILITY')

        res_type = self._run_mutated(
            lambda d: d['entities']['contract']['fields']['signed_date'].update(type='string'),
            baseline=base,
        )
        self._assert_check_failed(res_type, 'M04_STD_COMPATIBILITY')

        res_auth = self._run_mutated(
            lambda d: d['entities']['contract']['fields']['signed_date'].update(type='string'),
            baseline=base,
            allow_breaking_std=True,
        )
        self.assertEqual('PASS', res_auth['overall'], res_auth['checks'])

    def test_engine_purity_scan_catches_quotes_backticks_and_supports_escape_valves(self):
        with tempfile.TemporaryDirectory() as td:
            eng = Path(td) / 'engine'
            eng.mkdir()
            (eng / 'router.py').write_text(
                '# comment mentioning "contract" is ignored\n'
                'def dispatch(entity_name):\n'
                '    return entity_name\n',
                encoding='utf-8',
            )
            res_clean = check_model(EXAMPLE, schema_path=ROOT / 'meta-model.schema.json', engine_dirs=[eng])
            self.assertEqual('PASS', res_clean['overall'], res_clean['checks'])

            (eng / 'bypass.ts').write_text('export const x = (e: string) => e === `contract` ? 1 : 0;\n', encoding='utf-8')
            res_backtick = check_model(EXAMPLE, schema_path=ROOT / 'meta-model.schema.json', engine_dirs=[eng])
            self._assert_check_failed(res_backtick, 'M05_ENGINE_PURITY')

            (eng / 'bypass.ts').write_text(
                'export const x = (e: string) => e === `contract` ? 1 : 0; // muse-purity-ok\n',
                encoding='utf-8',
            )
            res_opt_out = check_model(EXAMPLE, schema_path=ROOT / 'meta-model.schema.json', engine_dirs=[eng])
            self.assertEqual('PASS', res_opt_out['overall'], res_opt_out['checks'])

            (eng / 'generic.ts').write_text('export const checkRole = (r: string) => r === "user";\n', encoding='utf-8')
            res_ignored = self._run_mutated(
                lambda d: d['entities'].update(
                    user={'label': '用户', 'is_std': True, 'fields': {'id': {'label': 'ID', 'type': 'string', 'is_std': True, 'required': True}}}
                ),
                engine_dirs=[eng],
                purity_ignore=['user'],
            )
            self.assertEqual('PASS', res_ignored['overall'], res_ignored['checks'])

    def test_view_projection_and_design_guards(self):
        res_binding = self._run_mutated(
            lambda d: d['views']['contract-detail']['bindings'].update(title='contract.phantom')
        )
        self._assert_check_failed(res_binding, 'M03_VIEW_PROJECTION')

        res_state = self._run_mutated(
            lambda d: d['views']['contract-detail']['actions']['activate'].update(visible_in=['closed'])
        )
        self._assert_check_failed(res_state, 'M03_VIEW_PROJECTION')

        res_primary = self._run_mutated(
            lambda d: d['views']['contract-detail']['actions']['save'].update(priority='primary')
        )
        self._assert_check_failed(res_primary, 'M03_VIEW_PROJECTION')

        res_missing_states = self._run_mutated(lambda d: d['views']['contract-list'].pop('states'))
        self._assert_check_failed(res_missing_states, 'M01_SCHEMA')

        res_placeholder = self._run_mutated(lambda d: d['views']['contract-list']['states'].update(empty='TBD'))
        self._assert_check_failed(res_placeholder, 'M03_VIEW_PROJECTION')

        res_bad_color = self._run_mutated(lambda d: d['design']['tokens'].update(danger='not-a-color'))
        self._assert_check_failed(res_bad_color, 'M03_VIEW_PROJECTION')

        res_garbage_rgb = self._run_mutated(lambda d: d['design']['tokens'].update(danger='rgb(banana, !!!)'))
        self._assert_check_failed(res_garbage_rgb, 'M03_VIEW_PROJECTION')

        res_missing_proto = self._run_mutated(
            lambda d: d['design'].update(prototype_ref='prototypes/nonexistent.html')
        )
        self._assert_check_failed(res_missing_proto, 'M03_VIEW_PROJECTION')

    def test_pre_commit_checks_staged_index_and_blocks_git_rm_model(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(['git', '-C', str(repo), 'init'], check=True, capture_output=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'core.hooksPath', '.git/hooks'], check=True)
            (repo / 'src/engine').mkdir(parents=True)
            (repo / 'src/engine/runtime.py').write_text('def handle(x):\n    return x\n', encoding='utf-8')
            model_file = repo / 'app.meta.json'
            model_file.write_text(EXAMPLE.read_text(encoding='utf-8'), encoding='utf-8')
            cfg_file = repo / 'hook-config.json'
            cfg_file.write_text(json.dumps({'engine_dirs': ['src/engine']}), encoding='utf-8')

            subprocess.run(['git', '-C', str(repo), 'add', 'app.meta.json', 'src/engine/runtime.py'], check=True)
            model_file.write_text('{broken json', encoding='utf-8')
            rc = run_pre_commit(repo_root=repo, config_path=cfg_file, schema_path=ROOT / 'meta-model.schema.json')
            self.assertEqual(0, rc)

            # Commit valid state, then verify `git rm app.meta.json` is blocked unless authorized
            model_file.write_text(EXAMPLE.read_text(encoding='utf-8'), encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), '-c', 'commit.gpgsign=false', 'commit', '-m', 'init'], check=True, capture_output=True)
            subprocess.run(['git', '-C', str(repo), 'rm', 'app.meta.json'], check=True, capture_output=True)
            rc_rm = run_pre_commit(repo_root=repo, config_path=cfg_file, schema_path=ROOT / 'meta-model.schema.json')
            self.assertEqual(1, rc_rm)
            rc_rm_allowed = run_pre_commit(
                repo_root=repo, config_path=cfg_file, schema_path=ROOT / 'meta-model.schema.json', allow_breaking_std=True
            )
            self.assertEqual(0, rc_rm_allowed)


if __name__ == '__main__':
    unittest.main()
