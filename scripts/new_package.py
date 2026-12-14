#!/usr/bin/env python3
"""Review a brief offline or initialize a candidate. Never grant development authority."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True  # Read-only modes must not create local module caches.

from approval_scope import file_digest, resolve_local
from package_versions import CURRENT_VERSION
from render_readable_package import build_html
from validate_legacy_package import preflight, within
from validate_repository import validate_schema_subset
from validate_project_package import check_plan, check_sources

ROOT = Path(__file__).resolve().parents[1]
PENDING_INDEX = '.predev-index.tmp'
ROUTE_CHECKS = {
    'light': '确认变化局部可逆，核对受影响行为、异常和回归用例。',
    'standard': '核对受影响的入口、数据来源、契约、失败状态、任务拆分和依赖。',
    'complete': '核对信任边界、状态一致性、恢复和质量要求，安排未参与起草者独立复读。',
}


def read_template(name):
    return json.loads((ROOT / 'templates' / name).read_text(encoding='utf-8'))


def check_schema(value, name):
    schema = json.loads((ROOT / 'schemas' / f'{name}.schema.json').read_text(encoding='utf-8'))
    errors = []
    validate_schema_subset(value, schema, name, errors)
    if errors:
        raise ValueError('\n'.join(errors))


def review_outline(text, json_file=False):
    """Summarize supplied text only. Do not follow file references or assign a route."""
    def excerpt(value):
        if not isinstance(value, str):
            return ''
        clean = ' '.join(value.split())
        clean = ''.join(c for c in clean if c.isprintable())
        return clean[:240] + ('…' if len(clean) > 240 else '')

    def items(value):
        return value if isinstance(value, list) else [value]

    if json_file or text.lstrip().startswith('{'):
        brief = json.loads(text)
        if not isinstance(brief, dict):
            raise ValueError('review JSON must be an object with goal or title')
    else:
        # Only repeat explicitly labelled checks. Free prose needs human interpretation.
        checks = re.findall(r'^[ \t#>*-]*(?:验收(?:标准)?|预期结果|acceptance)[ \t]*[：:][ \t]*(.+)$',
                            text, re.MULTILINE | re.IGNORECASE)
        brief = {'goal': text, 'acceptance': checks}
    goal = excerpt(brief.get('goal')) or excerpt(brief.get('title'))
    if not goal:
        raise ValueError('provide a short description, goal or title for review')
    lines = ['只读简评提纲 · 未评估就绪度，无批准或开发授权。', f'需求摘录　{goal}']
    for key, label in [('scope', '范围'), ('non_goals', '非目标')]:
        values = list(filter(None, map(excerpt, items(brief.get(key)))))
        if values:
            lines.append(f'{label}　' + '、'.join(values))
    lines.append('待核实　谁在什么条件下使用，哪些行为应保持不变？')
    if brief.get('mode') in ('enhancement', 'delta'):
        lines.append('基线　核对旧版本、复用条目与变化影响。此命令没有读取引用文件。')
    lines.append('风险提醒（关键词提示，仍需复核）')
    checks = [
        (r'权限|身份|租户|管理员|角色|越权|admin|role|permission|access control', '核对允许和拒绝的角色，验证跨用户或跨租户隔离。'),
        (r'支付|退款|扣款|资金|payment|refund', '核对重复请求、异常中断和对账，避免重复扣款。'),
        (r'删除|覆盖|迁移|delete|overwrite|migrat', '核对误操作、部分失败和恢复办法，保留原始数据。'),
        (r'接口|同步|并发|重试|api\b|sync', '核对超时、重试、重复提交及数据冲突后的结果。'),
        (r'导出|csv|export', '核对空输入、编码、目标冲突和失败后的文件内容。'),
    ]
    hints = [hint for pattern, hint in checks if re.search(pattern, text, re.IGNORECASE)]
    lines.extend('- ' + hint for hint in hints or ['核对异常输入、失败后的状态和受影响的旧行为。'])
    lines.append('验收核对')
    for ac in items(brief.get('acceptance')):
        criterion = excerpt(ac.get('criterion') if isinstance(ac, dict) else ac)
        method = excerpt(ac.get('method')) if isinstance(ac, dict) else ''
        if criterion:
            lines.append(f'- {criterion}（{method or "验证方法待补充"}）')
    lines.append('- 分别用成功与失败输入复跑，明确预期结果、应保持不变的内容和可查看的证据。')
    return '\n'.join(lines)


def project_sources(root, index, brief, manifest, checked_at):
    """Only input-brief.json is authoritative. A file's presence never proves behavior."""
    sources = {}
    for source in brief.get('sources', []):
        locator = source['locator']
        if locator in sources:
            raise ValueError(f'duplicate source locator: {locator}')
        sources[locator] = source
    for ref in manifest['baseline_refs']:
        locator = ref['locator']
        sources.setdefault(locator, dict(locator=locator, kind='observed',
                                         scope='仅核对所引基线文件，复用范围见 baseline_refs。'))
    seen = set()
    for number, source in enumerate(sources.values(), 2):
        raw = source['locator'].removeprefix('project:')
        if raw != raw.strip() or any(ord(c) < 32 for c in raw):
            raise ValueError('invalid project source path')
        path = resolve_local(root, raw)
        if not path.is_file():
            raise ValueError(f'missing project source file: {raw}')
        if index.exists() and path.samefile(index):
            raise ValueError('a source cannot also be the output index')
        if path in seen:
            raise ValueError(f'duplicate project source path: {raw}')
        seen.add(path)
        sid = f'SRC-{number:03d}'
        manifest['sources'].append(dict(source, source_id=sid, revision='sha256:' + file_digest(path),
                                        checked_at=checked_at, invalidated_by='文件内容、引用版本或适用范围变化'))
        manifest['source_policy']['supporting_sources'].append(sid)


def change_ledger(brief):
    changes = []
    for item in brief.get('changes', []):
        if item['kind'] == 'removed' and 'id' not in item:
            raise ValueError('removed changes require the original id')
        changes.append({'id': 'REQ-F1', 'affected_tasks': ['DEV-1'], **item})
    return changes


def build_plan(brief, manifest):
    owner = brief.get('owner', '')
    acceptance = [dict(id=f'AC-{i}', **ac) for i, ac in enumerate(brief['acceptance'], 1)]
    ac_ids = [ac['id'] for ac in acceptance]
    return dict(
        requirements=[dict(id='REQ-F1', statement=brief['goal'], acceptance_ids=ac_ids,
                           source_ids=[source['source_id'] for source in manifest['sources']])],
        acceptance=acceptance, contracts=[], changes=change_ledger(brief),
        tasks=[dict(id='DEV-1', title=brief['title'], objective=brief['goal'], scope=brief['scope'],
                    non_goals=brief['non_goals'], requirements=['REQ-F1'], acceptance_ids=ac_ids,
                    contracts=[], depends_on=[], owner=owner, responsibility='implementation',
                    collaborators=[], slice_id='SLICE-1')],
        slices=[dict(id='SLICE-1', task_ids=['DEV-1'], readiness='not_assessed', blockers=[], conditions=[],
                     authorized=False, integration_owner=owner, acceptance_owner=owner)])


def draft_markdown(brief, manifest):
    meta = '; '.join(f'{key}={manifest[key]}' for key in
                     ('framework_version', 'package_id', 'package_version', 'baseline_status',
                      'readiness', 'development_scope'))
    title = ' '.join(brief['title'].splitlines())
    baseline = ('核对 baseline_refs 的版本与复用条目，旧批准不自动继承。'
                if manifest['baseline_refs'] else '')
    return (f"# {title}\n\n<!-- predev-meta: {meta} -->\n\n"
            f"> {manifest['mode']} · {manifest['route']} 草稿。材料尚未评估，没有批准或开发授权。\n\n"
            '## 接手与复跑\n\n'
            '- **接手入口。** 从[项目准备包索引](../index.md)进入。单独拿到准备包时，打开本正文或同目录的 HTML 阅读版。\n'
            '- **复跑方法。** 验收方法见[交付计划](delivery-plan.json)。实际执行环境和项目版本待核对。\n\n'
            '## 输入与范围\n\n'
            'SRC-001 是 input-brief.json 的原始输入快照。来源和角色见[清单](package-manifest.json)。'
            f'{baseline}需求、范围、变化、任务和验收见 delivery-plan.json。\n\n'
            '## 待完成的核对\n\n'
            '- 定位当前代码或资源，分别核实期望与现状。文件指纹只用于发现内容变化。\n'
            '- 确认是否涉及权限、资金、数据不可逆变化或新契约，必要时升级风险路线。\n'
            f"- {ROUTE_CHECKS[manifest['route']]}\n"
            '- 确认任务主责、受影响范围和验收方法是否充分。\n'
            '- 完成适用自验后再评估就绪度，责任人的批准与开发授权另行记录。\n\n'
            '## 交付与边界\n\n'
            '阅读版由本文件、清单及结构化计划派生。字段通过检查只代表草稿结构有效。\n')


def read_index(root, index):
    if index.is_symlink() or not within(index.resolve(), root):
        raise ValueError('index path escapes the project or is a symbolic link')
    if not index.exists():
        return None
    if not index.is_file():
        raise ValueError('index path is not a file')
    content = index.read_bytes()
    content.decode('utf-8')
    return content


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate input field: {key!r}')
        result[key] = value
    return result


def prepare(project_root_raw, brief_raw):
    brief_path = Path(brief_raw).resolve()
    raw = brief_path.read_bytes()
    brief = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_fields)
    check_schema(brief, 'quick-input')
    if any('\n' in brief[k] for k in ('package_id', 'package_slug')):
        raise ValueError('package identifiers must be single-line')
    package_path = f"docs/pre-development/{brief['package_id']}-{brief['package_slug']}"
    root, package, errors = preflight(project_root_raw, package_path)
    if errors:
        raise ValueError('\n'.join(errors))
    if package.exists() or (root / package_path).is_symlink():
        raise ValueError('package already exists; no files were overwritten')
    for folder in (root / 'docs', root / 'docs/pre-development'):
        if (folder.exists() or folder.is_symlink()) and not folder.is_dir():
            raise ValueError(f'invalid output directory: {folder}')
    pending = package.parent / PENDING_INDEX
    if pending.exists() or pending.is_symlink():
        raise ValueError(f'pending index already exists; check for another initializer: {pending}')
    index = package.parent / 'index.md'
    read_index(root, index)
    if index.exists() and index.samefile(brief_path):
        raise ValueError('input brief cannot also be the output index')

    manifest = read_template('package-manifest.json')
    mode = brief.get('mode', 'new')
    route = brief.get('route', 'light')
    manifest.update(project_id=brief['project_id'], package_id=brief['package_id'],
                    package_slug=brief['package_slug'], package_path=package_path,
                    mode=mode, route=route, baseline_refs=brief.get('baseline_refs', []),
                    baseline_status='candidate', readiness='not_assessed', development_scope='none',
                    authorized_work=[], route_reason=f'以 {route} 初始化，路线风险待复核。{ROUTE_CHECKS[route]}')
    checked_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
    manifest['sources'][0].update(locator='input-brief.json', revision='sha256:' + hashlib.sha256(raw).hexdigest(),
                                  checked_at=checked_at, scope='本次显式提供的需求输入，仍需核对现状与冲突',
                                  invalidated_by='需求、验收、来源或适用范围变化')
    manifest['artifacts'].append('input-brief.json')
    project_sources(root, index, brief, manifest, checked_at)
    context = read_template('00-project-context.json')
    context.update(project_id=brief['project_id'], team=brief.get('team', []),
                   unknowns=['待核实需求来源、实现现状、风险路线、团队职责和验收充分性。'])
    plan = build_plan(brief, manifest)
    files = {'input-brief.json': raw, 'development-ready.md': draft_markdown(brief, manifest).encode('utf-8')}
    for name, value in [('package-manifest', manifest), ('project-context', context), ('delivery-plan', plan)]:
        check_schema(value, name)
        files[name + '.json'] = (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    check_sources(manifest, plan, errors)
    check_plan(manifest, context, plan, errors)
    if errors:
        raise ValueError('\n'.join(errors))
    return root, package, index, brief, files


def create_draft(root, package, index, brief, files):
    """Reserve a new directory, roll back only our files, and publish the index last."""
    package.parent.mkdir(parents=True, exist_ok=True)
    pending = index.with_name(PENDING_INDEX)
    with ExitStack() as rollback:
        def write_new(path, data):
            with path.open('xb') as handle:
                rollback.callback(path.unlink)
                handle.write(data)

        before = read_index(root, index)
        navigation = f"\n[{brief['package_id']}]({package.name}/development-ready.md)\n"
        # Exclusive creation also prevents competing initializers from losing a navigation entry.
        write_new(pending, (before or b'') + navigation.encode('utf-8'))
        package.mkdir()
        rollback.callback(package.rmdir)
        for name, data in files.items():
            write_new(package / name, data)
        source = package / 'development-ready.md'
        html = build_html(source, source.read_text(encoding='utf-8'))
        write_new(package / 'development-ready.html', html.encode('utf-8'))
        if read_index(root, index) != before:
            raise ValueError('index changed during initialization; rerun after review')
        if before is not None:
            shutil.copymode(index, pending)
        pending.replace(index)
        rollback.pop_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', help='absolute project directory, required to initialize a draft')
    parser.add_argument('--brief', required=True, help='UTF-8 JSON brief, or text/Markdown/stdin (-) for review')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--dry-run', action='store_true', help='validate input and paths without writing')
    action.add_argument('--review-only', action='store_true', help='print a read-only review outline')
    args = parser.parse_args()
    if not args.review_only and not args.project_root:
        parser.error('--project-root is required unless --review-only is used')
    try:
        if args.review_only:
            data = sys.stdin.buffer.read() if args.brief == '-' else Path(args.brief).read_bytes()
            print(review_outline(data.decode('utf-8-sig'), Path(args.brief).suffix.lower() == '.json'))
            return 0
        prepared = prepare(args.project_root, args.brief)
        _, package, index, brief, _ = prepared
        selection = f"mode={brief.get('mode', 'new')}; route={brief.get('route', 'light')}"
        if args.dry_run:
            print(f'DRY RUN: {selection}; create {package}; append navigation to {index}; no writes')
            return 0
        create_draft(*prepared)
        print(f'DRAFT CREATED: {package}')
        print(f'framework={CURRENT_VERSION}; {selection}; candidate + not_assessed + none')
        print('Next: review sources, risks, ownership and acceptance. No approval or development authority was created.')
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        action = 'review brief' if args.review_only else 'create draft'
        parser.exit(1, f'Cannot {action}: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
