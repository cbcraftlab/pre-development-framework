#!/usr/bin/env python3
"""Read-only review of package changes, approval subjects and local source evidence."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from approval_scope import overlap, resolve_local
from validate_project_package import validate_package


def git_changes(root, base):
    """Compare a local commit to the working tree, plus untracked files. Never fetch."""
    def git(*args):
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        result = subprocess.run(['git', '--no-optional-locks', '-c', 'core.fsmonitor=false',
                                 *args], cwd=root, env=env, capture_output=True, timeout=30)
        if result.returncode:
            raise ValueError('cannot read local Git baseline or working tree')
        return result.stdout
    if Path(os.fsdecode(git('rev-parse', '--show-toplevel')).strip()).resolve() != root:
        raise ValueError('--git-base requires the selected project to be a Git root')
    commit = git('rev-parse', '--verify', '--end-of-options', base + '^{commit}').decode().strip()
    diff = git('diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--name-only',
               '-z', commit, '--')
    extra = git('ls-files', '--others', '--exclude-standard', '-z')
    return commit, [os.fsdecode(s) for s in (diff + extra).split(b'\0') if s]


def method_hints(item):
    """Prompts for human review, never proof of coverage or automatic rejection."""
    patterns = [
        ('退出码', r'退出码|返回码|exit (?:code|status)', r'退出码|返回码|exit|returncode|\$\?'),
        ('离线', r'断网|离线|不访问网络|offline', r'断网|网络|离线|联网|offline|network'),
        ('重复处理', r'幂等|不重复|只扣一次|idempoten', r'幂等|重复|重试|回放|重放|retry|replay|twice'),
        ('权限', r'越权|未授权|无权|拒绝访问', r'角色|权限|拒绝|身份|账号|用户|401|403'),
    ]
    return [name for name, need, how in patterns if re.search(need, item['criterion'], re.I)
            and not re.search(how, item['method'], re.I)]


def read(root, package):
    info = {}
    errors = validate_package(str(root), str(package), info)
    if 'slices' not in info:
        raise ValueError('\n'.join(errors) or 'historical package: validate with its existing format; '
                         'content-bound review needs an explicit 0.11 migration')
    info['errors'] = errors
    return info


def compare(now, previous=None, changed_paths=()):
    """Report review candidates, not permission. Never clear an approval on disk."""
    slices = now['slices']
    errors = list(now['errors'])
    notes = list(now['notes'])
    old = previous['slices'] if previous else {}
    if previous:
        if previous['errors']:
            raise ValueError('invalid comparison baseline: ' + '; '.join(previous['errors']))
        for key in ('project_id', 'package_id'):
            if now['identity'][key] != previous['identity'][key]:
                raise ValueError(f'comparison requires identical {key}')
    removed = sorted(old.keys() - slices.keys())
    direct, downstream, attention, matched = {}, {}, set(), set()
    for sid, row in slices.items():
        reasons = []
        if previous:
            if sid not in old:
                reasons.append('added')
            else:
                reasons.extend(k for k, v in row['parts'].items() if v != old[sid]['parts'][k])
        touched = [p for p in changed_paths if any(overlap(p, path) for path in row['paths'])]
        matched.update(touched)
        if reasons:
            direct[sid] = reasons
        if touched:
            direct.setdefault(sid, []).extend('path:' + p for p in touched)
        if row['issues']:
            attention.add(sid)
        if row['readiness'] not in ('ready', 'conditionally_ready'):
            attention.add(sid)
        for ac in row['checks']:
            hints = method_hints(ac)
            if hints:
                notes.append(f"{sid}/{ac['id']} 验收方法请复核{'、'.join(hints)}")
    if previous and now['identity']['package_version'] == previous['identity']['package_version']:
        if removed or any(any(not reason.startswith('path:') for reason in rs)
                          for rs in direct.values()):
            errors.append('content changed under the same package_version; review and bump version')
    # upstream already includes the transitive closure, including contract changes.
    seeds = set(direct) | attention
    for sid, row in slices.items():
        impacted = seeds.intersection(row['upstream'])
        if impacted:
            downstream[sid] = sorted(impacted)
    affected = seeds | downstream.keys()
    unmapped = sorted(set(changed_paths) - matched)
    if unmapped:
        notes.append('有未映射的变更文件，需人工判断影响范围。')
    return dict(identity=now['identity'], validation_passed=not errors, direct=direct,
                downstream=downstream, removed=removed,
                review=sorted(affected), outside_review=sorted(slices.keys() - affected),
                unmapped_paths=unmapped, errors=list(dict.fromkeys(errors)),
                notes=list(dict.fromkeys(notes)), slices=slices)


def show(report):
    identity = report['identity']
    print(f"{identity['project_id']} / {identity['package_id']} @ {identity['package_version']}"
          f"    {identity['mode']} + {identity['route']}")
    print('材料、批准、授权登记　' + ' / '.join(identity[k] for k in
                                      ['readiness', 'baseline_status', 'development_scope']))
    if 'commit' in report:
        print('Git 基线　' + report['commit'])
    for sid, row in report['slices'].items():
        print(f"\n{sid}　{row['readiness']}　任务 {', '.join(row['tasks'])}")
        print('  content_sha256=' + row['content_sha256'])
        if row['approval_recorded']:
            comparison = '匹配' if row['digest_matches'] else '不匹配'
            print(f'  原批准内容指纹{comparison}，版本、范围和授权另行核对。')
        for ac in row['checks']:
            print(f"  {ac['id']}　{ac['criterion']}\n    验证　{ac['method']}")
        if sid in report['direct']:
            print('  直接变化　' + ', '.join(report['direct'][sid]))
        if sid in report['downstream']:
            print('  上游待核对　' + ', '.join(report['downstream'][sid]))
    for key, title in [('removed', '已移除'), ('review', '待复核'), ('outside_review', '未命中影响'),
                       ('unmapped_paths', '未映射文件'), ('notes', '提示'), ('errors', '校验问题')]:
        if report[key]:
            print(f"{title}　" + ' / '.join(report[key]))
    print('只读检查。请核对业务语义、证据真实性和实际授权，工具不批准或写回任何内容。')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--project-root', required=True)
    cli.add_argument('--package-dir', required=True)
    cli.add_argument('--against', help='previous package directory, relative to the previous root')
    cli.add_argument('--against-root', help='previous project root (default: current root)')
    cli.add_argument('--changed-path', action='append', default=[], help='project-relative path')
    cli.add_argument('--git-base', help='optional local commit; needs Git')
    cli.add_argument('--json', action='store_true')
    args = cli.parse_args()
    try:
        if args.against_root and not args.against:
            raise ValueError('--against-root requires --against')
        now = read(args.project_root, args.package_dir)
        old = read(args.against_root or args.project_root, args.against) if args.against else None
        root = Path(args.project_root).resolve()
        paths = list(args.changed_path)
        if args.git_base:
            commit, extra = git_changes(root, args.git_base)
            paths.extend(extra)
        normalized = sorted({resolve_local(root, p).relative_to(root).as_posix() for p in paths})
        report = compare(now, old, normalized)
        if args.git_base:
            report['commit'] = commit
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            show(report)
        return int(bool(report['errors']))
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        if args.json:
            print(json.dumps({'validation_passed': False, 'errors': [str(exc)]}, ensure_ascii=False))
        else:
            print(f'Review unavailable: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
