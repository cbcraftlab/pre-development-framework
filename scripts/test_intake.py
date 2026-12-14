"""Offline intake regressions. Every write belongs to a synthetic temporary project."""
import copy
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import new_package
from validate_project_package import validate_package

ROOT = Path(__file__).resolve().parents[1]


class IntakeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / 'project copy'
        self.brief = self.root.parent / 'brief.json'
        self.template = json.loads((ROOT / 'templates/delta-input.json').read_text(encoding='utf-8'))
        for source in self.template['sources']:
            path = source['locator'].removeprefix('project:')
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / 'examples/synthetic-project' / path, self.root / path)
        self.index = self.root / 'docs/pre-development/index.md'
        self.index.write_bytes(b'# Existing index\r\n')
        self.write(self.template)

    def write(self, data):
        self.brief.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def cli(self, *args, stdin=None):
        return subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/new_package.py'), *map(str, args)],
                              input=stdin, capture_output=True, text=True, encoding='utf-8')

    def initialize(self, *args):
        return self.cli('--brief', self.brief, '--project-root', self.root, *args)

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes() if p.is_file() else None
                for p in self.root.rglob('*') if not p.is_symlink()}

    def test_mode_and_route_are_independent_and_never_imply_approval(self):
        for mode, route in itertools.product(('new', 'enhancement', 'delta'), ('light', 'standard', 'complete')):
            with self.subTest(mode=mode, route=route):
                draft = dict(self.template, mode=mode, route=route, package_id=f'REQ-{mode}-{route}'.upper())
                if mode == 'new':
                    del draft['baseline_refs']
                    draft['sources'] = draft['sources'][:1]
                if mode != 'delta':
                    del draft['changes']
                self.write(draft)
                result = self.initialize()
                self.assertEqual(result.returncode, 0, result.stderr)
                package = self.index.parent / f"{draft['package_id']}-{draft['package_slug']}"
                self.assertEqual(validate_package(str(self.root), str(package)), [])
                manifest = json.loads((package / 'package-manifest.json').read_text(encoding='utf-8'))
                self.assertEqual((manifest['mode'], manifest['route']), (mode, route))
                self.assertEqual(manifest['baseline_refs'], draft.get('baseline_refs', []))
                self.assertEqual([source['kind'] for source in manifest['sources'][1:]],
                                 [source['kind'] for source in draft['sources']])
                self.assertEqual((manifest['baseline_status'], manifest['readiness'], manifest['development_scope'],
                                  manifest['authorized_work']), ('candidate', 'not_assessed', 'none', []))
                plan = json.loads((package / 'delivery-plan.json').read_text(encoding='utf-8'))
                self.assertFalse(plan['slices'][0]['authorized'])
                self.assertNotIn('approval', plan['slices'][0])
                self.assertEqual(plan['slices'][0]['readiness'], 'not_assessed')
                self.assertEqual(plan['changes'], [dict(self.template['changes'][0], id='REQ-F1',
                                                       affected_tasks=['DEV-1'])] if mode == 'delta' else [])
        self.assertTrue(self.index.read_bytes().startswith(b'# Existing index\r\n'))
        self.assertEqual(self.index.read_bytes().count(b'/development-ready.md)'), 9)

    def test_explicit_and_implicit_evidence_have_hashes_roles_and_scope(self):
        baseline = self.template['baseline_refs'][0]['locator']
        self.write(dict(self.template, sources=self.template['sources'][:1]))
        before = self.snapshot()
        preview = self.initialize('--dry-run')
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn('mode=delta', preview.stdout)
        self.assertEqual(self.snapshot(), before)
        created = self.initialize()
        self.assertEqual(created.returncode, 0, created.stderr)
        package = self.index.parent / 'REQ-010-export-message'
        manifest = json.loads((package / 'package-manifest.json').read_text(encoding='utf-8'))
        plan = json.loads((package / 'delivery-plan.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['source_policy']['authoritative_sources'], ['SRC-001'])
        self.assertEqual(manifest['source_policy']['supporting_sources'], ['SRC-002', 'SRC-003'])
        self.assertEqual(plan['requirements'][0]['source_ids'], ['SRC-001', 'SRC-002', 'SRC-003'])
        self.assertEqual([s['kind'] for s in manifest['sources']], ['normative', 'normative', 'observed'])
        self.assertEqual(manifest['sources'][2]['locator'], baseline)
        for src in manifest['sources']:
            loc = src['locator']
            file = self.root / loc[8:] if loc.startswith('project:') else package / loc
            self.assertEqual(src['revision'], 'sha256:' + hashlib.sha256(file.read_bytes()).hexdigest())
        self.assertEqual((package / 'input-brief.json').read_bytes(), self.brief.read_bytes())
        self.assertFalse(any(str(self.root).encode() in file.read_bytes() for file in package.iterdir()))
        relocated = self.root.parent / 'relocated'
        shutil.copytree(self.root, relocated)
        report = {}
        self.assertEqual(validate_package(str(relocated), manifest['package_path'], report), [])
        self.assertFalse(report['slices']['SLICE-1']['issues'])
        (relocated / baseline[8:]).write_text('Revised baseline', encoding='utf-8')
        validate_package(str(relocated), manifest['package_path'], report)
        self.assertTrue(any('SRC-003' in issue for issue in report['slices']['SLICE-1']['issues']))

    def test_reject_incomplete_or_no_op_changes_unknown_mappings_and_authority(self):
        before = self.snapshot()
        for fields in [
            dict(mode='enhancement', baseline_refs=[]), dict(baseline_refs=[]),
            dict(changes=[]), dict(changes=[dict(kind='unchanged', before='same', after='same')]),
            dict(changes=[dict(kind='changed', before='same', after=' same ')]),
            dict(changes=[dict(kind='removed', before='old', after='gone')]),
            dict(changes=[dict(kind='removed', id='OLD', before='old', after='gone', affected_tasks=[])]),
            dict(changes=[dict(kind='added', before='none', after='new', id='missing')]),
            dict(changes=[dict(kind='changed', before='x', after='y', affected_tasks=['missing'])]),
            dict(mode='invalid'), dict(route='invalid'), dict(authorized_work=['DEV-1']),
            dict(readiness='ready'), dict(baseline_status='approved'), dict(package_slug='newline\n'),
            dict(sources=[dict(self.template['sources'][0], kind='authoritative')]),
        ]:
            with self.subTest(fields=fields):
                self.write(dict(self.template, **fields))
                with self.assertRaises(ValueError):
                    new_package.prepare(str(self.root), str(self.brief))
                self.assertEqual(self.snapshot(), before)

    def test_removed_change_keeps_prior_id(self):
        change = dict(kind='removed', id='OLD-ITEM', before='old', after='gone', affected_tasks=['DEV-1'])
        self.write(dict(self.template, changes=[change]))
        files = new_package.prepare(str(self.root), str(self.brief))[-1]
        self.assertEqual(json.loads(files['delivery-plan.json'])['changes'], [change])

    def test_project_paths_must_resolve_to_existing_contained_files_other_than_index(self):
        before = self.snapshot()
        for locator in ('project:../brief.json', 'project:/etc/example', 'project:C:/project/doc.md',
                        'project:docs\\file', 'project:docs', 'project:missing',
                        'project:docs/pre-development/index.md', 'project:~user/prd.md',
                        'https://example.invalid/prd', str(self.index)):
            for key in ['sources', 'baseline_refs']:
                with self.subTest(key=key, locator=locator):
                    draft = copy.deepcopy(self.template)
                    draft[key][0]['locator'] = locator
                    self.write(draft)
                    with self.assertRaises(ValueError):
                        new_package.prepare(str(self.root), str(self.brief))
                    self.assertEqual(self.snapshot(), before)

    def test_project_source_symlink_escape_is_rejected(self):
        link = self.root / 'docs/source.md'
        target = self.root.parent / 'outside.md'
        target.write_bytes(b'outside')
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('host does not allow symbolic links')
        before = self.snapshot()
        self.write(dict(self.template, sources=[dict(kind='observed', locator='project:docs/source.md', scope='x')]))
        self.assertNotEqual(self.initialize().returncode, 0)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_bytes(), b'outside')
        self.assertEqual(self.snapshot(), before)

    def test_failure_does_not_publish_navigation_or_leave_partial_package(self):
        before = self.snapshot()
        for fault in ['new_package.build_html', 'pathlib.Path.replace']:
            with self.subTest(fault=fault), patch(fault, side_effect=OSError('simulated I/O failure')):
                with self.assertRaisesRegex(OSError, 'simulated'):
                    new_package.create_draft(*new_package.prepare(str(self.root), str(self.brief)))
                self.assertEqual(self.snapshot(), before)

    def test_concurrent_index_edit_is_preserved(self):
        before = self.snapshot()

        def edit_index(*_):
            self.index.write_bytes(b'New navigation written independently\n')
            return 'rendered'

        with patch('new_package.build_html', side_effect=edit_index):
            with self.assertRaisesRegex(ValueError, 'index changed'):
                new_package.create_draft(*new_package.prepare(str(self.root), str(self.brief)))
        before[self.index.relative_to(self.root)] = b'New navigation written independently\n'
        self.assertEqual(self.snapshot(), before)

    def test_preflight_rejects_duplicate_keys_invalid_index_and_pending_writes(self):
        self.brief.write_text('{"mode": "new", ' + self.brief.read_text(encoding='utf-8')[1:], encoding='utf-8')
        self.assertIn('duplicate input field', self.initialize('--dry-run').stderr)
        self.write(self.template)
        self.index.write_bytes(b'\xff')
        before = self.snapshot()
        self.assertNotEqual(self.initialize().returncode, 0)
        self.assertEqual(self.snapshot(), before)
        self.index.write_bytes(b'# Existing index\n')
        (self.index.parent / new_package.PENDING_INDEX).write_bytes(b'do not replace')
        before = self.snapshot()
        self.assertNotEqual(self.initialize('--dry-run').returncode, 0)
        self.assertNotEqual(self.initialize().returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def test_review_only_needs_no_project_and_never_follows_references(self):
        before = self.snapshot()
        self.write(dict(goal='批量删除文件', acceptance=['拒绝意外覆盖'], mode='delta',
                        sources=[{'locator': 'project:missing'}]))
        result = self.cli('--review-only', '--brief', self.brief)
        self.assertEqual(result.returncode, 0, result.stderr)
        for snippet in ['无批准或开发授权', '批量删除文件', '恢复办法', '拒绝意外覆盖', '验证方法待补充']:
            self.assertIn(snippet, result.stdout)
        self.assertNotIn('DRAFT CREATED', result.stdout)
        result = self.cli('--review-only', '--brief', '-', stdin='给退款入口增加权限检查')
        self.assertEqual(result.returncode, 0, result.stderr)
        for snippet in ['隔离', '重复扣款', '验收核对']:
            self.assertIn(snippet, result.stdout)
        self.assertNotEqual(self.cli('--review-only', '--brief', '-', stdin=' ').returncode, 0)
        self.assertNotEqual(self.initialize('--review-only', '--dry-run').returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def test_review_markdown_repeats_labelled_acceptance_without_writing(self):
        path = self.root / '需求.md'
        path.write_text('# 管理员批量导出任务\n- 验收标准：普通用户看不到文件。\n', encoding='utf-8')
        before = self.snapshot()
        result = self.cli('--review-only', '--brief', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('隔离', result.stdout)
        self.assertIn('空输入', result.stdout)
        self.assertIn('普通用户看不到文件。', result.stdout.split('验收核对')[1])
        self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    unittest.main()
