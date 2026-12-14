"""Synthetic evidence only. All package changes are confined to disposable projects."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from review_package import compare, git_changes, method_hints
from test_current_package import authorize, materialize, sample
from validate_project_package import validate_package


class ScopeTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name) / 'demo'
        self.p, self.m, self.c, self.d = sample(self.root)
        self.extra = ''

    def review(self):
        materialize(self.p, self.m, self.c, self.d, self.extra)
        info = {}
        errors = validate_package(str(self.root), self.m['package_path'], info)
        info['errors'] = errors
        return info

    def ok(self):
        info = self.review()
        self.assertEqual(info['errors'], [])
        return info

    def fails(self, text):
        errors = self.review()['errors']
        self.assertTrue(any(text in err for err in errors), errors)

    def approve(self):
        # Record exactly the candidate subject that was inspected. No CLI grants approval.
        hashes = self.ok()['slices']
        authorize(self.m, self.d)
        for sl in self.d['slices']:
            sl['approval']['content_sha256'] = hashes[sl['id']]['content_sha256']
        return self.ok()

    def add_branch(self, n, parent=None):
        req, ac, task, sl = (copy.deepcopy(self.d[k][0])
                             for k in ('requirements', 'acceptance', 'tasks', 'slices'))
        ac['id'] = 'AC-' + n
        req.update(id='REQ-F' + n, acceptance_ids=[ac['id']])
        task.update(id='DEV-' + n, slice_id='SLICE-' + n, requirements=[req['id']],
                    acceptance_ids=[ac['id']], depends_on=['DEV-' + parent] if parent else [])
        sl.update(id=task['slice_id'], task_ids=[task['id']])
        for k, v in zip(('requirements', 'acceptance', 'tasks', 'slices'), (req, ac, task, sl)):
            self.d[k].append(v)

    def test_same_version_semantic_change_survives_html_but_not_approval(self):
        self.approve()
        self.d['acceptance'][0]['criterion'] = '必须先成功上传到远程再完成导出。'
        self.fails('stale approval content_sha256')

    def test_objective_and_method_are_bound_to_review(self):
        self.approve()
        for k, field in [('tasks', 'objective'), ('acceptance', 'method'), ('requirements', 'statement')]:
            with self.subTest(field=field):
                item = self.d[k][0]
                original = item[field]
                item[field] = '已经改成不同的行为。'
                self.fails('stale approval content_sha256')
                item[field] = original

    def test_html_title_sort_order_and_check_time_do_not_revoke(self):
        self.add_branch('2')
        self.approve()
        self.m['readable_title'] = '导出工具手册'
        self.m['sources'][0]['checked_at'] = '2026-12-14'
        self.d['tasks'].reverse()
        self.c['team'][0]['availability'] = '十月'
        self.ok()

    def test_scoped_body_shared_text_and_layout(self):
        self.add_branch('2')
        self.extra = '\n## @slice SLICE-1 规则\n保留本地文件。\n## @slice SLICE-2 结果\n空结果不重试。\n'
        before = self.approve()
        self.extra = self.extra.replace('空结果不重试。', '**空结果不重试。**\n')
        self.ok()
        self.extra = self.extra.replace('空结果不重试。', '失败重试一次。')
        report = compare(self.review(), before)
        self.assertEqual(report['direct'], {'SLICE-2': ['prose']})
        self.assertEqual(report['outside_review'], ['SLICE-1'])
        self.extra += '\n## 共享规则\n只读访问。\n'
        self.assertEqual(len(compare(self.review(), before)['direct']), 2)

    def test_unknown_body_section(self):
        self.extra = '\n## @slice UNKNOWN 规则\n不应丢失。\n'
        self.fails('unknown Markdown slice')

    def test_approval_content_must_be_supplied_on_disk(self):
        self.approve()
        from render_readable_package import build_html
        path = self.p / 'delivery-plan.json'
        parsed = json.loads(path.read_text(encoding='utf-8'))
        del parsed['slices'][0]['approval']['content_sha256']
        path.write_text(json.dumps(parsed), encoding='utf-8')
        md = self.p / 'development-ready.md'
        md.with_suffix('.html').write_text(build_html(md, md.read_text(encoding='utf-8')), encoding='utf-8')
        errors = validate_package(str(self.root), str(self.p))
        self.assertTrue(any('content_sha256' in e for e in errors), errors)

    def test_contract_change_and_transitive_unrelated_slice(self):
        self.add_branch('2', '1')
        self.add_branch('3', '2')
        self.add_branch('4')
        self.d['contracts'] = [dict(id='CON-1', owner='M1', state='confirmed',
                                    definition='本地 CSV', evidence='评审记录 1')]
        self.d['tasks'][0]['contracts'] = ['CON-1']
        before = self.approve()
        self.d['contracts'][0]['definition'] = '云端 CSV'
        report = compare(self.review(), before)
        self.assertEqual(report['direct'], {'SLICE-1': ['contracts']})
        self.assertEqual(report['review'], ['SLICE-1', 'SLICE-2', 'SLICE-3'])
        self.assertEqual(report['outside_review'], ['SLICE-4'])
        self.assertTrue(any('same package_version' in e for e in report['errors']))
        self.assertIn('SLICE-1', report['downstream']['SLICE-3'])

    def test_preserve_only_explicitly_carried_unaffected_work(self):
        self.add_branch('2')
        self.approve()
        self.m['package_version'] = '0.2.0'
        self.fails('approval package version is stale')
        first, second = self.d['slices']
        first['approval']['carry_forward'] = dict(to_version='0.2.0', evidence='合成沿用范围记录')
        second.pop('approval')
        second.update(authorized=False, readiness='not_ready', blockers=['验收需复审'])
        self.d['tasks'][1]['objective'] = '待复核的新行为'
        self.m.update(development_scope='bounded', authorized_work=['DEV-1'], readiness='not_ready')
        self.ok()
        self.d['tasks'][0]['scope'] = ['新增范围']
        self.fails('stale approval content_sha256')
        self.m['package_version'] = '0.3.0'
        self.fails('approval package version is stale')

    def test_no_carry_to_different_project(self):
        self.approve()
        self.m['project_id'] = self.c['project_id'] = 'OTHER'
        self.fails('stale approval content_sha256')

    def test_complete_needs_independent_review_at_approval(self):
        self.m['route'] = 'complete'
        self.ok()
        authorize(self.m, self.d)
        self.fails('independent_review')
        self.d['slices'][0]['independent_review'] = dict(reviewer='独立读者', evidence='样例复读记录')
        self.ok()

    def test_local_source_deleted_or_changed_without_renumbering(self):
        self.approve()
        path = self.p / 'synthetic-prd.md'
        path.write_text('含义改变', encoding='utf-8')
        self.fails('stale approval content_sha256')
        self.m['sources'][0]['locator'] = 'never-existed.md'
        self.fails('missing local source')

    def test_project_source_uses_content_not_mtime(self):
        source = self.root / '契约.md'
        source.write_text('版本 A', encoding='utf-8')
        self.m['sources'][0].update(locator='project:契约.md',
            revision='sha256:' + hashlib.sha256(source.read_bytes()).hexdigest())
        self.approve()
        source.touch()
        self.ok()
        source.write_text('版本 B', encoding='utf-8')
        self.fails('source revision does not match')

    def test_manual_evidence_never_downloads(self):
        s = self.m['sources'][0]
        s.update(locator='https://example.invalid/spec')
        self.fails('needs verification_evidence')
        s['verification_evidence'] = '合成输入仅用于验证'
        info = self.ok()
        self.assertTrue(any('not checked online' in line for line in info['notes']))
        s['locator'] = 'record:'
        self.fails('empty record')

    def test_traversal_and_external_symlink(self):
        for path in ['../other', 'project:../outside', 'project:/home', 'project:C:\\docs\\prd']:
            self.m['sources'][0]['locator'] = path
            self.fails('unsafe project-relative')
        try:
            (self.root / 'link').symlink_to(self.root.parent, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('host does not permit symbolic links')
        self.m['sources'][0]['locator'] = 'project:link/prd.md'
        self.fails('escapes its root')

    def test_unconfirmed_evidence_of_other_slice_stays_isolated(self):
        self.add_branch('2')
        self.d['slices'][1].update(source_ids=['SRC-2'], readiness='not_ready', blockers=['待核实'])
        self.m.update(readiness='not_ready')
        self.m['sources'].append(dict(self.m['sources'][0], source_id='SRC-2', locator='record:demo'))
        self.m['source_policy']['supporting_sources'].append('SRC-2')
        info = self.ok()
        self.assertTrue(info['notes'])
        self.assertEqual(compare(info)['outside_review'], ['SLICE-1'])

    def test_conflicting_writers_and_explicit_sequence(self):
        self.add_branch('2')
        self.c['team'].append(dict(self.c['team'][0], member_id='M2'))
        self.d['tasks'][0]['write_paths'] = ['src/folder']
        self.d['tasks'][1].update(write_paths=['src/Folder/report.txt'], owner='M2')
        self.fails('overlapping writes')
        self.d['tasks'][1]['depends_on'] = ['DEV-1']
        self.ok()
        self.d['tasks'][1]['write_paths'] = ['../outside']
        self.fails('unsafe project-relative')

    def test_confirmed_responsibilities_not_team_size(self):
        self.approve()
        self.c['team'].append(dict(self.c['team'][0], member_id='M2'))
        self.ok()
        self.d['slices'][0]['integration_owner'] = 'M2'
        self.fails('stale approval content_sha256')

    def test_baseline_only_sources_are_bound_even_when_old_id_differs(self):
        source = self.root / 'baseline.md'
        source.write_text('old definition', encoding='utf-8')
        self.m['sources'].append(dict(self.m['sources'][0], source_id='SRC-2', locator='project:baseline.md'))
        self.m['source_policy']['supporting_sources'].append('SRC-2')
        self.m.update(mode='enhancement', baseline_refs=[dict(package_id='OLD', version='1',
                      locator='project:baseline.md', reused_items=['LEGACY-ID'])])
        self.approve()
        source.write_text('new definition', encoding='utf-8')
        self.fails('stale approval content_sha256')
        source.unlink()
        self.fails('missing local source')

    def test_linked_contract_bytes_are_part_of_review(self):
        self.m['artifacts'].append('contract.md')
        path = self.p / 'contract.md'
        path.write_text('本地返回', encoding='utf-8')
        self.d['contracts'] = [dict(id='CON', state='confirmed', owner='M1',
                                    definition='contract.md', evidence='合成文档')]
        self.d['tasks'][0]['contracts'] = ['CON']
        self.approve()
        path.write_text('远程返回', encoding='utf-8')
        self.fails('stale approval content_sha256')

    def test_same_requirement_independently_owned_acceptance(self):
        self.add_branch('2')
        self.d['requirements'].pop()
        self.d['requirements'][0]['acceptance_ids'].append('AC-2')
        self.d['tasks'][1]['requirements'] = ['REQ-F1']
        original = self.approve()
        self.d['acceptance'][1]['method'] = '另一项的验证方法'
        report = compare(self.review(), original)
        self.assertEqual(report['outside_review'], ['SLICE-1'])
        self.assertEqual([v['id'] for v in report['slices']['SLICE-1']['checks']], ['AC-1'])

    def test_version_mismatch_still_reports_affected_contents(self):
        self.add_branch('2')
        original = self.approve()
        self.m['package_version'] = '0.2.0'
        self.d['tasks'][0]['objective'] = '需新批准的修改'
        info = self.review()
        self.assertTrue(any('version is stale' in e for e in info['errors']))
        self.assertEqual(compare(info, original)['direct'], {'SLICE-1': ['tasks']})
        self.assertEqual(info['slices']['SLICE-2']['content_sha256'],
                         original['slices']['SLICE-2']['content_sha256'])

    def test_overlap_normalizes_trailing_slash_and_internal_link(self):
        self.d['tasks'][0]['write_paths'] = ['./src/']
        self.assertIn('SLICE-1', compare(self.ok(), changed_paths=['src/interface'])['direct'])
        path = self.root / 'src'
        (self.root / 'other').mkdir()
        try:
            path.symlink_to('other', target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('host does not permit symbolic links')
        self.approve()
        path.unlink()
        (self.root / 'alternate').mkdir()
        path.symlink_to('alternate', target_is_directory=True)
        self.fails('stale approval content_sha256')
        self.assertIn('SLICE-1', compare(self.review(), changed_paths=['alternate/interface'])['direct'])

    def test_changed_unrelated_nonready_task_does_not_claim_exclusive_write(self):
        self.add_branch('2')
        self.c['team'].append(dict(self.c['team'][0], member_id='M2'))
        self.m['readiness'] = 'not_ready'
        self.d['tasks'][0]['write_paths'] = ['app']
        self.d['tasks'][1].update(owner='M2', write_paths=['app/data'])
        self.d['slices'][1].update(readiness='not_ready', blockers=['待协调'])
        self.assertIn('overlapping writes', ' '.join(self.ok()['notes']))

    def test_delta_without_actual_change_cannot_be_hand_edited_to_ready(self):
        self.m.update(mode='delta', baseline_refs=[dict(package_id='BASE', version='1',
                      locator='synthetic-prd.md', reused_items=['REQ-F1'])])
        change = dict(kind='unchanged', before='原要求', after='原要求', id='REQ-F1', affected_tasks=[])
        self.d['changes'] = [change]
        self.fails('delta requires actual changes')
        change.update(kind='changed', affected_tasks=['DEV-1'])
        self.fails('different before')
        change.update(kind='removed', after='删除旧功能', affected_tasks=[])
        self.fails('removed items require affected_tasks')

    def test_legacy_010_format_cannot_claim_new_approval_protection(self):
        self.approve()
        self.c['framework_version'] = self.m['framework_version'] = '0.10.0-candidate.2'
        self.fails('explicit format migration')
        self.d['slices'][0]['approval'].pop('content_sha256')
        self.assertEqual(self.review()['errors'], [])

    def test_cross_package_comparison_is_refused(self):
        review = self.ok()
        other = copy.deepcopy(review)
        other['identity']['package_id'] = 'REQ-3'
        with self.assertRaisesRegex(ValueError, 'package_id'):
            compare(review, other)

    def test_review_distinguishes_recorded_approval_from_digest_validity(self):
        self.approve()
        self.d['tasks'][0]['objective'] = 'changed after approval'
        report = compare(self.review())
        row = report['slices']['SLICE-1']
        self.assertFalse(report['validation_passed'])
        self.assertTrue(row['authorization_recorded'])
        self.assertFalse(row['digest_matches'])

    def test_unknown_version_type_and_duplicate_source_fields_fail_cleanly(self):
        self.ok()
        path = self.p / 'package-manifest.json'
        text = path.read_text(encoding='utf-8')
        path.write_text(text.replace('{', '{"package_id":"duplicate",', 1), encoding='utf-8')
        self.assertIn('duplicate JSON key', validate_package(str(self.root), str(self.p))[0])
        path.write_text(json.dumps(dict(self.m, framework_version=[])), encoding='utf-8')
        self.assertIn('unsupported framework_version', validate_package(str(self.root), str(self.p))[0])

    def test_hint_is_a_warning_not_a_gate(self):
        self.assertEqual(method_hints(dict(criterion='退出码应为 0', method='看文件大小')), ['退出码'])
        self.assertEqual(method_hints(dict(criterion='离线可用', method='断网操作')), [])

    def test_cli_compare_moved_copies_scope_and_dry_read(self):
        self.add_branch('2', '1')
        self.ok()
        old = self.root.parent / 'prior'
        shutil.copytree(self.root, old)
        self.m['package_version'] = '0.2.0'
        self.d['tasks'][0]['objective'] = '变更导出要求'
        self.ok()
        path = self.m['package_path']
        before = {p: p.read_bytes() for p in self.p.iterdir() if p.is_file()}
        out = subprocess.check_output([sys.executable, '-B', str(Path(__file__).with_name('review_package.py')),
            '--project-root', str(self.root), '--package-dir', path, '--against-root', str(old),
            '--against', path, '--json'])
        report = json.loads(out)
        self.assertEqual(report['direct'], {'SLICE-1': ['tasks']})
        self.assertEqual(report['downstream'], {'SLICE-2': ['SLICE-1']})
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    @unittest.skipUnless(shutil.which('git'), 'optional Git unavailable')
    def test_git_paths_added_removed_unmatched_and_rename(self):
        self.add_branch('2', '1')
        self.d['tasks'][0]['write_paths'] = ['src']
        info = self.ok()
        def git(*args):
            return subprocess.check_output(['git', '-c', 'user.name=Test',
                '-c', 'user.email=test@example.test', '-c', 'commit.gpgsign=false', *args], cwd=self.root)
        git('init', '-q')
        (self.root / 'src').mkdir()
        (self.root / 'src' / 'a').write_bytes(b'data')
        git('add', '.')
        git('commit', '-q', '-m', 'base')
        (self.root / 'src' / 'a').rename(self.root / 'export')
        initial = git('status', '--porcelain')
        commit, paths = git_changes(self.root.resolve(), 'HEAD')
        self.assertTrue(commit)
        self.assertEqual(set(paths), {'src/a', 'export'})
        report = compare(info, changed_paths=paths)
        self.assertEqual(report['unmapped_paths'], ['export'])
        self.assertIn('SLICE-2', report['downstream'])
        self.assertEqual(initial, git('status', '--porcelain'))
        with self.assertRaises(ValueError):
            git_changes(self.root, '--help')


if __name__ == '__main__':
    unittest.main()
