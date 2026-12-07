#!/usr/bin/env python3
"""Unified v3.2 full-stack meta-model, UI design token, engine purity, and pre-commit validator (Python 3.9+)."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator

VALID_BASE_TYPES = {
    'string', 'text', 'number', 'money', 'boolean', 'enum',
    'date', 'datetime', 'url', 'user', 'attachment', 'any',
}
EXPR_ALLOWED_RE = re.compile(r"^[A-Za-z0-9_.\s+\-*/()><=!&|,'\"\[\]]+$")
EXPR_KEYWORDS = {
    'SUM', 'AVG', 'MIN', 'MAX', 'COUNT', 'IF', 'COALESCE', 'ROUND', 'LEN',
    'AND', 'OR', 'NOT', 'TRUE', 'FALSE', 'NULL', 'IN',
}
HEX_COLOR_RE = re.compile(r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$')
FUNC_COLOR_RE = re.compile(r'^(?:rgb|rgba|hsl|hsla|oklch|oklab)\(([^()]+)\)$')
FUNC_INNER_RE = re.compile(r'^[0-9.%\s,/+-]+(?:(?:deg|rad|turn)[0-9.%\s,/+-]*)?$')
VAR_COLOR_RE = re.compile(r'^var\(--[A-Za-z0-9_-]+\)$')
PLACEHOLDER_RE = re.compile(r'\b(?:TBD|TODO|PENDING|UNSET)\b', re.IGNORECASE)
ENGINE_EXTS = {'.py', '.ts', '.tsx', '.js', '.jsx', '.java', '.go', '.rs'}
DEFAULT_HOOK_CONFIG = {
    'meta_suffix': '.meta.json',
    'ignore_dirs': [
        'muse-contracts', 'node_modules', '.git', 'dist',
        'build', 'target', '.venv', 'venv', '__pycache__',
    ],
    'engine_dirs': [],
    'purity_ignore_entities': [],
    'check_baseline': True,
}


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def verdict(check_id, problems, ok_msg='Passed', status_override=None):
    status = status_override if status_override else ('FAIL' if problems else 'PASS')
    details = problems if problems else [ok_msg]
    return {'id': check_id, 'status': status, 'details': details}


def _is_valid_css_color(value):
    val = value.strip()
    if HEX_COLOR_RE.match(val) or VAR_COLOR_RE.match(val):
        return True
    m = FUNC_COLOR_RE.match(val)
    if not m:
        return False
    inner = m.group(1).strip()
    if not FUNC_INNER_RE.match(inner):
        return False
    return len(re.findall(r'\d+(?:\.\d+)?', inner)) >= 3


def _find_op_transitions(entities, op_id, preferred_entity=None):
    hits = []
    if preferred_entity and preferred_entity in entities:
        wf = entities[preferred_entity].get('workflow')
        if wf and op_id in wf.get('transitions', {}):
            hits.append((preferred_entity, wf['transitions'][op_id]))
        return hits
    for ename, ent in entities.items():
        wf = ent.get('workflow')
        if wf and op_id in wf.get('transitions', {}):
            hits.append((ename, wf['transitions'][op_id]))
    return hits


def _resolve_dotted_field(entities, start_entity, parts):
    cur_ent = start_entity
    for idx, part in enumerate(parts):
        fields = entities.get(cur_ent, {}).get('fields', {})
        if part not in fields:
            return False
        if idx < len(parts) - 1:
            fdef = fields[part]
            if fdef.get('type') not in ('reference', 'detail_list'):
                return False
            ref_ent = fdef.get('ref_entity')
            if not ref_ent or ref_ent not in entities:
                return False
            cur_ent = ref_ent
    return True


def _validate_expr(entities, ename, expr, context_label, explicit_refs=None):
    problems = []
    if not EXPR_ALLOWED_RE.match(expr):
        problems.append(f'{context_label} contains disallowed syntax characters: {expr}')
        return problems
    depth = 0
    for ch in expr:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth < 0:
                problems.append(f'{context_label} has unbalanced parentheses: {expr}')
                return problems
    if depth != 0:
        problems.append(f'{context_label} has unbalanced parentheses: {expr}')
        return problems

    had_literal = bool(re.search(r"'[^']*'|\"[^\"]*\"|\b\d+(?:\.\d+)?\b", expr))
    cleaned = re.sub(r"'[^']*'|\"[^\"]*\"", ' ', expr)
    if re.search(r'\(\s*\)', cleaned):
        problems.append(f'{context_label} contains empty parentheses: {expr}')
        return problems
    cleaned = re.sub(r'\b\d+(?:\.\d+)?\b', ' ', cleaned)
    tokens = re.findall(r'\b([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\b', cleaned)
    field_tokens = [tok for tok in tokens if tok.upper() not in EXPR_KEYWORDS]
    if not field_tokens and not had_literal:
        problems.append(f'{context_label} has no valid field reference or literal operand: {expr}')
        return problems

    for tok in field_tokens:
        parts = tok.split('.')
        if not _resolve_dotted_field(entities, ename, parts):
            problems.append(f'{context_label} references unknown field path {tok}')

    for ref in (explicit_refs or []):
        parts = ref.split('.')
        if len(parts) == 2 and parts[0] in entities and parts[1] in entities[parts[0]]['fields']:
            continue
        if not _resolve_dotted_field(entities, ename, parts):
            problems.append(f'{context_label} explicit ref {ref} does not resolve to an existing field')
    return problems


def _is_valid_param_type(type_expr, entities):
    base = type_expr.strip()
    if base.endswith('?'):
        base = base[:-1]
    if base.endswith('[]'):
        base = base[:-2]
    return base in VALID_BASE_TYPES or base in entities


def _load_git_baseline(model_path, git_base):
    resolved = Path(model_path).resolve()
    top = subprocess.run(
        ['git', '-C', str(resolved.parent), 'rev-parse', '--show-toplevel'],
        capture_output=True, text=True, check=False,
    )
    if top.returncode != 0:
        raise ValueError(f'Not inside a git repository for --git-base: {top.stderr.strip()}')
    repo_root = Path(top.stdout.strip()).resolve()
    rel = resolved.relative_to(repo_root).as_posix()
    show = subprocess.run(
        ['git', '-C', str(repo_root), 'show', f'{git_base}:{rel}'],
        capture_output=True, text=True, check=False,
    )
    if show.returncode != 0:
        raise ValueError(f'Cannot read {git_base}:{rel} from git: {show.stderr.strip()}')
    return json.loads(show.stdout)


def check_model(
    model_path,
    schema_path=None,
    baseline_path=None,
    git_base=None,
    allow_breaking_std=False,
    engine_dirs=None,
    base_dir=None,
    purity_ignore_entities=None,
):
    model_file = Path(model_path).resolve()
    base_root = Path(base_dir).resolve() if base_dir else model_file.parent
    default_schema = Path(__file__).resolve().parent.parent / 'meta-model.schema.json'
    schema_file = Path(schema_path).resolve() if schema_path else default_schema
    checks = []

    try:
        model = read_json(model_file)
        schema = read_json(schema_file)
    except (OSError, ValueError) as exc:
        checks.append(verdict('M01_SCHEMA', [f'Cannot read JSON: {exc}']))
        return {'tool': 'tools/check.py', 'schema_version': '3.2', 'overall': 'FAIL', 'checks': checks}

    Draft202012Validator.check_schema(schema)
    schema_errors = [
        f'{"/".join(str(p) for p in err.path) or "<root>"}: {err.message}'
        for err in sorted(Draft202012Validator(schema).iter_errors(model), key=lambda e: str(e.path))
    ]
    checks.append(verdict('M01_SCHEMA', schema_errors))
    if schema_errors:
        return {'tool': 'tools/check.py', 'schema_version': '3.2', 'overall': 'FAIL', 'checks': checks}

    entities = model['entities']
    ops = model['operations']

    # M02: Domain integrity
    domain_problems = []
    for ename, ent in entities.items():
        fields = ent['fields']
        for fname, field in fields.items():
            ftype = field['type']
            if ftype == 'enum' and not field.get('values'):
                domain_problems.append(f'{ename}.{fname} is enum but lacks values')
            if ftype in ('reference', 'detail_list'):
                ref_ent = field.get('ref_entity')
                if not ref_ent or ref_ent not in entities:
                    domain_problems.append(f'{ename}.{fname} references missing entity {ref_ent}')
            if ftype == 'formula':
                expr = field.get('formula')
                if not expr:
                    domain_problems.append(f'{ename}.{fname} is formula type but lacks formula expression')
                else:
                    domain_problems.extend(_validate_expr(entities, ename, expr, f'Formula {ename}.{fname}'))

        for rule in ent.get('rules', []):
            domain_problems.extend(
                _validate_expr(
                    entities, ename, rule['expression'],
                    f'Rule {ename}.{rule["id"]}',
                    explicit_refs=rule.get('refs'),
                )
            )

        wf = ent.get('workflow')
        if wf:
            states = wf['states']
            states_set = set(states)
            if len(states_set) != len(states):
                domain_problems.append(f'Entity {ename} has repeated workflow states')
            if wf['initial'] not in states_set:
                domain_problems.append(f'Entity {ename} initial state {wf["initial"]} not in states')
            status_field = wf.get('status_field', 'status')
            if status_field not in fields or fields[status_field].get('type') != 'enum':
                domain_problems.append(f'Entity {ename} lacks enum status field {status_field} for workflow')
            elif set(fields[status_field].get('values', [])) != states_set:
                domain_problems.append(f'{ename}.{status_field} enum must equal workflow states')
            for ev, tr in wf['transitions'].items():
                if ev not in ops:
                    domain_problems.append(f'Entity {ename} workflow event {ev} has no operation definition')
                if tr['to'] not in states_set or not set(tr['from']) <= states_set:
                    domain_problems.append(f'Entity {ename} workflow event {ev} references unknown state')

    for op_name, op in ops.items():
        op_ent = op.get('entity')
        if op_ent and op_ent not in entities:
            domain_problems.append(f'Operation {op_name} references missing entity {op_ent}')
        if op['side_effect'] != 'none':
            if not op['audited']:
                domain_problems.append(f'Side-effect operation {op_name} must be audited')
            if op.get('consistency', 'none') == 'none':
                domain_problems.append(f'Side-effect operation {op_name} missing consistency semantics')
        if op['kind'] == 'command' and not op['idempotent']:
            domain_problems.append(f'Command {op_name} must have an idempotency strategy')
        if op.get('changes_state') and not _find_op_transitions(entities, op_name, preferred_entity=op_ent):
            domain_problems.append(f'State-changing operation {op_name} has no matching workflow transition')
        for section in ('input', 'output'):
            for pname, ptype in op[section].items():
                if not _is_valid_param_type(ptype, entities):
                    domain_problems.append(f'Operation {op_name} {section}.{pname} uses unknown type {ptype}')

    checks.append(verdict('M02_DOMAIN_INTEGRITY', domain_problems))

    # M03: View projection & UI design contract integrity
    view_problems = []
    design = model.get('design', {})
    for tname, tval in design.get('tokens', {}).items():
        if not _is_valid_css_color(tval):
            view_problems.append(f'Design token {tname} has invalid CSS color format: {tval}')

    proto_ref = design.get('prototype_ref')
    if proto_ref and not proto_ref.startswith(('http://', 'https://')):
        cand_base = (base_root / proto_ref)
        cand_local = (model_file.parent / proto_ref)
        if not cand_base.is_file() and not cand_local.is_file():
            view_problems.append(f'Design prototype_ref not found: {proto_ref}')

    for view_id, view in model['views'].items():
        view_entity = view.get('entity')
        if view_entity and view_entity not in entities:
            view_problems.append(f'View {view_id} references missing entity {view_entity}')
        for read_op in view['read_operations']:
            if read_op not in ops or ops[read_op]['kind'] != 'query':
                view_problems.append(f'View {view_id} read_operation {read_op} does not reference a query operation')
        bindings = view['bindings']
        for bkey, ref in bindings.items():
            parts = ref.split('.')
            if len(parts) != 2 or parts[0] not in entities or parts[1] not in entities[parts[0]]['fields']:
                view_problems.append(f'View {view_id} binding {bkey} -> {ref} references unknown field')
        for region, cfg in view['regions'].items():
            for bkey in cfg['bindings']:
                if bkey not in bindings:
                    view_problems.append(f'View {view_id} region {region} references unknown binding {bkey}')

        for sname, sval in view['states'].items():
            if not sval.strip() or PLACEHOLDER_RE.search(sval):
                view_problems.append(f'View {view_id} state.{sname} uses placeholder text: {sval}')

        view_ops = set()
        primary_always = []
        primary_per_state = {}
        max_primary = view.get('max_primary_per_state', 1)
        for action_id, entry in view['actions'].items():
            op_id = entry['operation']
            if op_id in view_ops:
                view_problems.append(f'View {view_id} duplicates operation binding {op_id}')
            view_ops.add(op_id)
            if op_id not in ops:
                view_problems.append(f'View {view_id} action {action_id} references missing operation {op_id}')
                continue
            op_def = ops[op_id]
            if op_def['visibility'] != 'user' or op_def['kind'] != 'command':
                view_problems.append(f'View {view_id} action {action_id} exposes non-user/non-command {op_id}')
            if entry['region'] not in view['regions']:
                view_problems.append(f'View {view_id} action {action_id} references missing region {entry["region"]}')

            pref_ent = op_def.get('entity') or view_entity
            tr_hits = _find_op_transitions(entities, op_id, preferred_entity=pref_ent)
            visible_in = entry.get('visible_in')
            if tr_hits:
                allowed_from = set()
                for _, tr in tr_hits:
                    allowed_from |= set(tr['from'])
                if not visible_in or not set(visible_in) <= allowed_from:
                    view_problems.append(f'View {view_id} action {action_id} visible_in violates workflow transitions')
            elif visible_in and pref_ent and pref_ent in entities and entities[pref_ent].get('workflow'):
                ent_states = set(entities[pref_ent]['workflow']['states'])
                if not set(visible_in) <= ent_states:
                    view_problems.append(f'View {view_id} action {action_id} visible_in references unknown state')

            if entry['priority'] == 'primary':
                if visible_in:
                    for state in visible_in:
                        primary_per_state.setdefault(state, []).append(action_id)
                else:
                    primary_always.append(action_id)

        if len(primary_always) > max_primary:
            view_problems.append(f'View {view_id} has multiple always-visible primary actions: {primary_always}')
        if primary_always and primary_per_state:
            view_problems.append(f'View {view_id} mixes always-visible primary {primary_always} with state-scoped primaries')
        for state, aids in primary_per_state.items():
            if len(aids) > max_primary:
                view_problems.append(f'View {view_id} has multiple primary actions in state {state}: {aids}')

    checks.append(verdict('M03_VIEW_PROJECTION', view_problems))

    # M04: Standard compatibility against baseline or git ref
    if not baseline_path and not git_base:
        checks.append(verdict('M04_STD_COMPATIBILITY', [], 'No --baseline or --git-base provided', status_override='SKIPPED'))
    elif allow_breaking_std:
        checks.append(verdict('M04_STD_COMPATIBILITY', [], 'Breaking standard changes explicitly authorized via --allow-breaking-std'))
    else:
        std_problems = []
        try:
            baseline = read_json(baseline_path) if baseline_path else _load_git_baseline(model_file, git_base)
        except (OSError, ValueError) as exc:
            std_problems.append(f'Cannot load baseline model: {exc}')
        else:
            prev_entities = baseline.get('entities', {})
            for ename, prev_ent in prev_entities.items():
                if prev_ent.get('is_std'):
                    if ename not in entities:
                        std_problems.append(f'Standard entity {ename} removed without --allow-breaking-std')
                        continue
                    if not entities[ename].get('is_std'):
                        std_problems.append(f'Standard entity {ename} downgraded to non-standard')
                if ename not in entities:
                    continue
                cur_fields = entities[ename]['fields']
                for fname, prev_f in prev_ent.get('fields', {}).items():
                    if not prev_f.get('is_std'):
                        continue
                    if fname not in cur_fields:
                        std_problems.append(f'Standard field {ename}.{fname} removed without --allow-breaking-std')
                        continue
                    cur_f = cur_fields[fname]
                    if not cur_f.get('is_std'):
                        std_problems.append(f'Standard field {ename}.{fname} downgraded to non-standard')
                    if cur_f['type'] != prev_f['type']:
                        std_problems.append(f'Standard field {ename}.{fname} changed type ({prev_f["type"]} -> {cur_f["type"]})')
                    if prev_f.get('required') and not cur_f.get('required'):
                        std_problems.append(f'Standard field {ename}.{fname} weakened required constraint (true -> false)')
                    if prev_f.get('ref_entity') and cur_f.get('ref_entity') != prev_f.get('ref_entity'):
                        std_problems.append(f'Standard field {ename}.{fname} changed ref_entity')
                    if prev_f['type'] == 'enum':
                        prev_vals = set(prev_f.get('values', []))
                        cur_vals = set(cur_f.get('values', []))
                        if not prev_vals <= cur_vals:
                            std_problems.append(f'Standard enum field {ename}.{fname} removed values: {sorted(prev_vals - cur_vals)}')

                if prev_ent.get('is_std'):
                    prev_rules = {r['id'] for r in prev_ent.get('rules', [])}
                    cur_rules = {r['id'] for r in entities[ename].get('rules', [])}
                    removed_rules = sorted(prev_rules - cur_rules)
                    if removed_rules:
                        std_problems.append(
                            f'Standard entity {ename} removed rule(s) without --allow-breaking-std: {removed_rules}'
                        )

            prev_ops = baseline.get('operations', {})
            for op_name, prev_op in prev_ops.items():
                if op_name not in ops:
                    std_problems.append(f'Existing operation {op_name} removed without --allow-breaking-std')
                    continue
                if ops[op_name].get('permission') != prev_op.get('permission'):
                    std_problems.append(
                        f'Operation {op_name} changed permission ({prev_op.get("permission")} -> {ops[op_name].get("permission")})'
                    )

            for vid, prev_view in baseline.get('views', {}).items():
                cur_view = model['views'].get(vid)
                if not cur_view:
                    continue
                for aid, prev_act in prev_view.get('actions', {}).items():
                    if prev_act.get('confirm') and aid in cur_view.get('actions', {}) and not cur_view['actions'][aid].get('confirm'):
                        std_problems.append(
                            f'View {vid} action {aid} removed confirm prompt without --allow-breaking-std'
                        )
        checks.append(verdict('M04_STD_COMPATIBILITY', std_problems))

    # M05: Generic engine source purity scan
    dirs = [Path(d) for d in (engine_dirs or [])]
    if not dirs:
        checks.append(verdict('M05_ENGINE_PURITY', [], 'No --engine-dir provided', status_override='SKIPPED'))
    else:
        ignore_ents = set(purity_ignore_entities or [])
        scan_entities = sorted(set(entities) - ignore_ents)
        if not scan_entities:
            checks.append(verdict('M05_ENGINE_PURITY', [], 'All entities excluded via purity_ignore_entities'))
        else:
            purity_problems = []
            ent_pattern = '|'.join(re.escape(e) for e in scan_entities)
            lit_re = re.compile(rf"(?<![A-Za-z0-9_])['\"`]({ent_pattern})['\"`](?![A-Za-z0-9_])")
            for edir in dirs:
                if not edir.is_dir():
                    purity_problems.append(f'Engine directory does not exist: {edir}')
                    continue
                for src in sorted(edir.rglob('*')):
                    if not src.is_file() or src.suffix not in ENGINE_EXTS:
                        continue
                    rel = src.relative_to(edir).as_posix()
                    for idx, line in enumerate(src.read_text(encoding='utf-8', errors='replace').splitlines(), start=1):
                        stripped = line.lstrip()
                        if stripped.startswith(('#', '//', '/*', '*')) or 'muse-purity-ok' in line:
                            continue
                        match = lit_re.search(line)
                        if match:
                            purity_problems.append(
                                f'{edir.name}/{rel}:{idx} hardcodes business entity literal "{match.group(1)}"'
                            )
            checks.append(verdict('M05_ENGINE_PURITY', purity_problems))

    overall = 'FAIL' if any(c['status'] == 'FAIL' for c in checks) else 'PASS'
    return {
        'tool': 'tools/check.py',
        'schema_version': '3.2',
        'module': model['module'],
        'overall': overall,
        'checks': checks,
    }


def _git(repo_root, args):
    return subprocess.run(
        ['git', '-C', str(repo_root)] + args,
        capture_output=True, text=True, check=False,
    )


def _is_ignored(rel_posix, ignore_dirs):
    parts = Path(rel_posix).parts
    return any(part in ignore_dirs for part in parts)


def _is_under_dir(rel_posix, norm_dir):
    return rel_posix == norm_dir or rel_posix.startswith(norm_dir + '/')


def run_pre_commit(repo_root=None, config_path=None, schema_path=None, allow_breaking_std=False):
    start = Path(repo_root).resolve() if repo_root else Path.cwd()
    top = subprocess.run(
        ['git', '-C', str(start), 'rev-parse', '--show-toplevel'],
        capture_output=True, text=True, check=False,
    )
    if top.returncode != 0:
        print(f'FAIL: not inside a git repository: {top.stderr.strip()}', file=sys.stderr)
        return 1
    repo = Path(top.stdout.strip()).resolve()

    kit_root = Path(__file__).resolve().parent.parent
    cfg_file = Path(config_path).resolve() if config_path else (kit_root / 'hook-config.json')
    cfg = dict(DEFAULT_HOOK_CONFIG)
    if cfg_file.is_file():
        loaded = read_json(cfg_file)
        cfg.update({k: v for k, v in loaded.items() if v is not None})

    if os.environ.get('MUSE_ALLOW_BREAKING_STD') == '1':
        allow_breaking_std = True

    ignore_dirs = set(cfg['ignore_dirs'])
    meta_suffix = cfg['meta_suffix']
    engine_dirs = [d.strip('/').replace('\\', '/') for d in cfg['engine_dirs'] if d and d.strip('/')]
    purity_ignore = list(cfg.get('purity_ignore_entities', []))
    check_baseline = bool(cfg.get('check_baseline', True))

    staged_acmr = _git(repo, ['diff', '--cached', '--name-only', '--diff-filter=ACMR'])
    staged_del = _git(repo, ['diff', '--cached', '--name-only', '--diff-filter=D'])
    if staged_acmr.returncode != 0:
        print(f'FAIL: cannot inspect git index: {staged_acmr.stderr.strip()}', file=sys.stderr)
        return 1

    staged_files = [p.strip() for p in staged_acmr.stdout.splitlines() if p.strip()]
    deleted_files = [p.strip() for p in staged_del.stdout.splitlines() if p.strip()]

    deleted_models = [r for r in deleted_files if r.endswith(meta_suffix) and not _is_ignored(r, ignore_dirs)]
    if deleted_models and not allow_breaking_std:
        print(
            'FAIL: deleting meta-model file(s) requires MUSE_ALLOW_BREAKING_STD=1: '
            + ', '.join(deleted_models),
            file=sys.stderr,
        )
        return 1

    if not staged_files:
        print('PASS: no staged files to check.')
        return 0

    staged_set = set(staged_files)
    all_models = set()
    for p in repo.rglob(f'*{meta_suffix}'):
        if p.is_file():
            rel = p.relative_to(repo).as_posix()
            if not _is_ignored(rel, ignore_dirs):
                all_models.add(rel)
    for rel in staged_files:
        if rel.endswith(meta_suffix) and not _is_ignored(rel, ignore_dirs):
            all_models.add(rel)
    for rel in deleted_files:
        all_models.discard(rel)

    if not all_models:
        print(f'SKIP: no project *{meta_suffix} found outside {sorted(ignore_dirs)}')
        return 0

    staged_models = [r for r in staged_files if r.endswith(meta_suffix) and not _is_ignored(r, ignore_dirs)]
    engine_changed = any(_is_under_dir(r, edir) for r in staged_files + deleted_files for edir in engine_dirs)

    if not staged_models and not engine_changed:
        print('PASS: no meta-model or engine files staged.')
        return 0

    targets = sorted(all_models if engine_changed else staged_models)

    reports = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        mirrored_engine_dirs = []
        for idx, edir in enumerate(engine_dirs):
            src_dir = repo / edir
            has_staged_under = any(_is_under_dir(r, edir) for r in staged_files)
            if not src_dir.is_dir() and not has_staged_under:
                mirrored_engine_dirs.append(src_dir)
                continue
            dest_dir = tmp / 'engines' / str(idx) / Path(edir).name
            if src_dir.is_dir():
                shutil.copytree(src_dir, dest_dir)
            else:
                dest_dir.mkdir(parents=True, exist_ok=True)
            for rel in staged_files:
                if _is_under_dir(rel, edir):
                    sub = Path(rel).relative_to(edir)
                    blob = _git(repo, ['show', f':{rel}'])
                    if blob.returncode == 0:
                        target_f = dest_dir / sub
                        target_f.parent.mkdir(parents=True, exist_ok=True)
                        target_f.write_text(blob.stdout, encoding='utf-8')
            for rel in deleted_files:
                if _is_under_dir(rel, edir):
                    sub = Path(rel).relative_to(edir)
                    gone_f = dest_dir / sub
                    if gone_f.exists():
                        gone_f.unlink()
            mirrored_engine_dirs.append(dest_dir)

        for idx, rel in enumerate(targets):
            if rel in staged_set:
                blob = _git(repo, ['show', f':{rel}'])
                if blob.returncode != 0:
                    print(f'FAIL: cannot read staged {rel}: {blob.stderr.strip()}', file=sys.stderr)
                    return 1
                model_file = tmp / f'model_{idx}.meta.json'
                model_file.write_text(blob.stdout, encoding='utf-8')
            else:
                model_file = repo / rel

            baseline_file = None
            if check_baseline:
                has_head = _git(repo, ['cat-file', '-e', f'HEAD:{rel}'])
                if has_head.returncode == 0:
                    head_blob = _git(repo, ['show', f'HEAD:{rel}'])
                    if head_blob.returncode == 0:
                        baseline_file = tmp / f'base_{idx}.meta.json'
                        baseline_file.write_text(head_blob.stdout, encoding='utf-8')

            res = check_model(
                model_file,
                schema_path=schema_path,
                baseline_path=baseline_file,
                allow_breaking_std=allow_breaking_std,
                engine_dirs=mirrored_engine_dirs,
                base_dir=repo,
                purity_ignore_entities=purity_ignore,
            )
            res['target'] = rel
            reports.append(res)

    print(json.dumps(reports, ensure_ascii=False, indent=2))
    failed = [r['target'] for r in reports if r['overall'] == 'FAIL']
    if failed:
        print(f'FAIL: muse pre-commit check blocked commit ({", ".join(failed)})', file=sys.stderr)
        return 1
    print(f'PASS: muse pre-commit check passed ({len(reports)} model(s))')
    return 0


def main():
    parser = argparse.ArgumentParser(description='Muse v3.2 full-stack meta-model, engine purity & pre-commit checker')
    parser.add_argument('model', nargs='?', help='Path to *.meta.json (omit when using --pre-commit)')
    parser.add_argument('--pre-commit', action='store_true', help='Run against staged git changes')
    parser.add_argument('--config', help='Optional hook-config.json path for --pre-commit')
    parser.add_argument('--schema', help='Optional path to meta-model.schema.json')
    parser.add_argument('--baseline', help='Optional baseline *.meta.json for standard compatibility checks')
    parser.add_argument('--git-base', help='Optional git ref (e.g. HEAD) to load baseline model')
    parser.add_argument('--allow-breaking-std', action='store_true', help='Authorize breaking standard changes')
    parser.add_argument('--engine-dir', action='append', default=[], help='Generic engine source directory (repeatable)')
    parser.add_argument('--purity-ignore-entity', action='append', default=[], help='Entity name excluded from engine purity scan (repeatable)')
    args = parser.parse_args()

    if args.pre_commit:
        return run_pre_commit(
            config_path=args.config,
            schema_path=args.schema,
            allow_breaking_std=args.allow_breaking_std,
        )

    if not args.model:
        parser.error('model path is required unless --pre-commit is set')

    result = check_model(
        args.model,
        schema_path=args.schema,
        baseline_path=args.baseline,
        git_base=args.git_base,
        allow_breaking_std=args.allow_breaking_std,
        engine_dirs=args.engine_dir,
        purity_ignore_entities=args.purity_ignore_entity,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['overall'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
