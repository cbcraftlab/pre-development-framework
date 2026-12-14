"""Offline HTML behavior, safety and frozen output tests. No browser dependency."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from html.parser import HTMLParser
from pathlib import Path

from render_readable_package import build_html
from test_current_package import FRAMEWORK, materialize, sample, write_json
from validate_project_package import validate_package


class Tags(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def values(self, key):
        return [attrs[key] for _, attrs in self.tags if key in attrs]


class ReadableTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'project'
        self.package, self.manifest, self.context, self.plan = sample(self.root)
        self.source = self.package / 'development-ready.md'
        self.output = self.source.with_suffix('.html')

    def render(self, text='# 本地导出工具\n\n## 正文说明\n\n核对输入。\n'):
        self.source.write_text(text, encoding='utf-8')
        for name, data in [('package-manifest', self.manifest), ('project-context', self.context),
                           ('delivery-plan', self.plan)]:
            write_json(self.package / (name + '.json'), data)
        return build_html(self.source, text)

    def cli(self):
        return subprocess.run([sys.executable, '-B', str(FRAMEWORK / 'scripts/render_readable_package.py'),
                               '--source', str(self.source), '--output', str(self.output)],
                              capture_output=True, encoding='utf-8', errors='replace')

    def test_first_screen_separates_materials_from_approval_and_scope(self):
        body = self.render()
        header = body.split('<header id="handoff">')[1].split('</header>')[0]
        for text in (self.manifest['project_id'], self.manifest['package_version'],
                     self.manifest['framework_version'], '已就绪', '候选', '未授权', '未核实批准真实性',
                     'href="../index.md"', 'href="development-ready.md"', 'href="delivery-plan.json"',
                     'href="#plan-acceptance"', self.plan['acceptance'][0]['method']):
            self.assertIn(text, header)
        self.assertNotIn('已登记批准', body)
        self.assertIn('</header>\n<h2 id="正文说明">', body)

    def test_partial_scope_blockers_and_separate_recorded_review(self):
        self.manifest.update(readiness='not_ready', development_scope='bounded', baseline_status='approved',
                             authorized_work=['DEV-1'], package_version='0.2.0')
        self.plan['slices'][0].update(
            authorized=True, source_ids=['SRC-002'], independent_review=dict(reviewer='复读人甲', evidence='复读记录'),
            approval=dict(approved_by=['合成负责人'], approved_at='2026-10-01', approved_package_version='0.1.0',
                          evidence='合成批准依据', content_sha256='a' * 64,
                          carry_forward=dict(to_version='0.2.0', evidence='沿用依据')))
        self.plan['tasks'].append(dict(self.plan['tasks'][0], id='DEV-2', depends_on=['DEV-1'],
                                       slice_id='SLICE-2', write_paths=['src/任务/format.py']))
        self.plan['slices'].append(dict(id='SLICE-2', task_ids=['DEV-2'], authorized=False, conditions=[],
                                        readiness='not_ready', integration_owner='', acceptance_owner='',
                                        blockers=['等待格式决策', '等待样本']))
        body = self.render()
        header = body.split('<header id="handoff">')[1].split('</header>')[0]
        for label in ('已登记批准', '未就绪', '限定任务', 'DEV-1', 'SLICE-2', '等待格式决策'):
            self.assertIn(label, header)
        self.assertNotIn('DEV-2', header)
        for label in ('等待样本', 'src/任务/format.py', 'SRC-002', '复读人甲', '合成批准依据', '沿用依据', 'a' * 12):
            self.assertIn(label, body)
        self.assertNotIn('a' * 64, body)
        self.assertIn('data-label="前置任务"><div>DEV-1</div>', body)

    def test_empty_draft_and_unknowns_do_not_invent_checks_or_assignments(self):
        self.manifest['readiness'] = 'invalid_input'
        self.context.update(unknowns=['输入样本尚未确认'], team=[])
        self.plan = {key: [] for key in self.plan}
        body = self.render()
        self.assertIn('输入样本尚未确认', body)
        self.assertIn('尚未登记验收方法', body)
        self.assertIn('尚未登记任务', body)
        self.assertNotIn('已登记批准', body)
        self.assertNotIn('已确认职责', body)

    def test_toc_and_mobile_table_labels_are_static_and_resolvable(self):
        body = self.render('# Handoff\n\n## Package TOC\n\n## Plan Acceptance\n\n## @slice SLICE-1 核对输入\n')
        tags = Tags(body)
        ids = tags.values('id')
        self.assertEqual(len(ids), len(set(ids)))
        for href in tags.values('href'):
            if href.startswith('#'):
                self.assertIn(href[1:], ids)
        self.assertIn('核对输入 · SLICE-1', body)
        self.assertNotIn('@slice SLICE-1', body)
        self.assertIn('.toc:not(:target) ul { display:none;', body)
        self.assertIn('content:attr(data-label)', body)
        self.assertIn('overflow-wrap:anywhere', body)
        for label in ('验收标准', '验证方法', '前置任务', '已确认职责', '独占写入路径', '非目标'):
            self.assertIn(label, tags.values('data-label'))

    def test_plan_text_and_markdown_never_expand_into_attributes(self):
        attack = '"><script>bad()</script><img src="https://example.invalid" onerror="bad()">'
        self.manifest['project_id'] = attack
        self.plan['tasks'][0]['write_paths'] = [attack]
        self.plan['acceptance'][0]['method'] = attack
        body = self.render('# ' + attack + '\n\n![远程](https://example.invalid/x.png)\n\n'
                           '![跳转](//example.invalid/x.png)\n\n![越界](%2e%2e/secret.svg)\n\n'
                           '[点我](javascript&colon;bad) [片段](@@CODE0@@) ![本地图](local.svg)\n')
        tags = Tags(body)
        self.assertIn('img-src \'self\' file:;', body)
        self.assertIn("script-src 'none'", body)
        self.assertIn('&lt;script&gt;', body)
        self.assertFalse(any(name == 'script' or 'onerror' in attrs for name, attrs in tags.tags))
        self.assertEqual(tags.values('src'), ['local.svg'])
        self.assertIn('仅支持包内图片', body)
        self.assertFalse(any(url.startswith('javascript:') for url in tags.values('href')))

    def test_render_command_only_changes_the_html(self):
        expected = self.render()
        before = {p: p.read_bytes() for p in self.package.iterdir()}
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_text(encoding='utf-8'), expected)
        self.assertEqual(before, {p: p.read_bytes() for p in self.package.iterdir() if p != self.output})

    def test_unrelated_html_cannot_be_overwritten(self):
        self.render()
        self.output = self.package / 'other.html'
        self.output.write_bytes(b'keep')
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.output.read_bytes(), b'keep')

    def test_concurrent_changes_during_render_keep_original_files(self):
        from render_readable_package import publish_html
        self.render()
        self.output.write_bytes(b'previous')
        for change in ('source', 'output'):
            def edit(*args):
                target = self.source if change == 'source' else self.output
                target.write_bytes(b'parallel change')
                return 'stale output'
            with self.subTest(change=change), patch('render_readable_package.build_html', side_effect=edit):
                with self.assertRaisesRegex(ValueError, 'changed while rendering'):
                    publish_html(self.source, self.output, '')
                self.assertEqual(self.output.read_bytes(),
                                 b'previous' if change == 'source' else b'parallel change')
                self.assertFalse(list(self.package.glob('.predev-*')))

    def test_html_hard_link_cannot_overwrite_source_json(self):
        self.render()
        path = self.package / 'delivery-plan.json'
        before = path.read_bytes()
        try:
            os.link(path, self.output)
        except (OSError, NotImplementedError):
            self.skipTest('hard links unavailable')
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertEqual(path.read_bytes(), before)

    def test_team_change_requires_a_fresh_readable(self):
        materialize(self.package, self.manifest, self.context, self.plan)
        self.assertEqual(validate_package(str(self.root), self.manifest['package_path']), [])
        self.context['team'][0]['availability'] = '每周半天'
        write_json(self.package / 'project-context.json', self.context)
        errors = validate_package(str(self.root), self.manifest['package_path'])
        self.assertTrue(any('stale' in error for error in errors), errors)


class FrozenOutputTests(unittest.TestCase):
    def test_existing_010_examples_match_byte_for_byte(self):
        base = FRAMEWORK / 'examples/synthetic-project/docs/pre-development'
        for name in ('REQ-001-sample', 'REQ-002-sample', 'REQ-003-sample', 'REQ-004-web-server'):
            with self.subTest(name=name):
                directory = base / name
                data = json.loads((directory / 'package-manifest.json').read_text(encoding='utf-8'))
                path = directory / data['primary_artifact']
                actual = build_html(path, path.read_text(encoding='utf-8')).encode('utf-8')
                self.assertEqual(actual, (directory / data['readable_artifact']).read_bytes())

    def test_standalone_document_retains_its_original_bytes(self):
        text = '# 旧文档\n\n## 复核\n\n[入口](../index.md)\n\n代码 `a|b`\n'
        with tempfile.TemporaryDirectory() as temp:
            html = build_html(Path(temp) / 'old.md', text)
        self.assertEqual(hashlib.sha256(html.encode('utf-8')).hexdigest(),
                         '7df74915dd5b31c0cec20827b955382c84c529ccf42cb5437f52a07e07b8858b')


if __name__ == '__main__':
    unittest.main()
