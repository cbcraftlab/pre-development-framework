#!/usr/bin/env python3
"""Render a self-contained, human-readable HTML view of a Markdown package.

This renderer intentionally uses only the Python standard library. It supports
the subset used by the framework: headings, paragraphs, block quotes, lists,
tables, fenced code, links, inline code, emphasis, and local image references.
The Markdown file remains the primary fact source; the HTML file is derived.
"""

from __future__ import annotations

import argparse
import html
import hashlib
import json
import posixpath
import tempfile
from urllib.parse import quote, unquote, urlsplit
import re
from pathlib import Path
from package_versions import CURRENT_VERSION, SUPPORTED_CURRENT_VERSIONS


META_RE = re.compile(r"<!--\s*predev-meta:\s*([^>]+?)\s*-->")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
IMAGE_RE = re.compile(r'^!\[([^]]*)\]\(([^ )]+)(?:\s+"([^"]*)")?\)\s*$')
LIST_RE = re.compile(r"^\s*[-*]\s+(.+)$")
ORDERED_RE = re.compile(r"^\s*\d+[.)]\s+(.+)$")


def slugify(text: str, index: int) -> str:
    clean = re.sub(r"`([^`]*)`", r"\1", text)
    clean = re.sub(r"[^\w\u4e00-\u9fff]+", "-", clean, flags=re.UNICODE).strip("-").lower()
    return clean or f"section-{index}"


def safe_url(value: str) -> str:
    decoded = html.unescape(value).strip()
    if any(ord(char) < 32 for char in decoded): return '#'
    try:
        if urlsplit(decoded).scheme.lower() not in {'', 'http', 'https', 'mailto'}: return '#'
    except ValueError:
        return '#'
    return html.escape(decoded, quote=True)


def render_inline(text: str) -> str:
    """Frozen inline output for standalone Markdown and older packages."""
    code_values: list[str] = []

    def store_code(match: re.Match[str]) -> str:
        code_values.append(f"<code>{html.escape(match.group(1))}</code>")
        return f"@@CODE{len(code_values) - 1}@@"

    text = re.sub(r"`([^`]+)`", store_code, text)
    text = html.escape(text, quote=False)

    def store_image(match: re.Match[str]) -> str:
        alt, target, title = match.groups()
        title_attr = f' title="{html.escape(html.unescape(title), quote=True)}"' if title else ''
        code_values.append(
            f'<a href="{safe_url(target)}"><img src="{safe_url(target)}" '
            f'alt="{html.escape(html.unescape(alt), quote=True)}"{title_attr}></a>'
        )
        return f"@@CODE{len(code_values) - 1}@@"

    text = re.sub(r'!\[([^]]*)\]\(([^ )]+)(?:\s+"([^"]*)")?\)', store_image, text)
    text = re.sub(
        r"\[([^]]+)\]\(([^)]+)\)",
        lambda match: (
            f'<a href="{safe_url(match.group(2))}">'
            f"{match.group(1)}</a>"
        ),
        text,
    )
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", text)
    for index, value in enumerate(code_values):
        text = text.replace(f"@@CODE{index}@@", value)
    return text


def image_markup(alt, target, title=None, *, current=True):
    if current:
        # A file: page can resolve //host/path or backslashes as network paths.
        decoded = unquote(html.unescape(target)).strip()
        if (decoded.startswith('/') or '\\' in decoded or ':' in decoded
                or '..' in decoded.split('/') or any(ord(c) < 32 for c in decoded)):
            return f'<span>{html.escape(alt)}（仅支持包内图片）</span>'
    src = safe_url(target)
    caption = f' title="{html.escape(title)}"' if title else ''
    return f'<a href="{src}"><img src="{src}" alt="{html.escape(alt)}"{caption}></a>'


INLINE_TOKEN = re.compile(
    r'`([^`]+)`|!\[([^]]*)\]\(([^ )]+)(?:\s+"([^"]*)")?\)|\[([^]]+)\]\(([^)]+)\)'
)


def package_inline(text: str) -> str:
    """Keep code, links and images atomic. Never expand markup inside HTML attributes."""
    def prose(raw):
        value = html.escape(raw, quote=False)
        value = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", value)
        return re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", value)

    output = []
    start = 0
    for match in INLINE_TOKEN.finditer(text):
        output.append(prose(text[start:match.start()]))
        code, alt, target, title, label, url = match.groups()
        if code is not None:
            output.append(f'<code>{html.escape(code)}</code>')
        elif target is not None:
            output.append(image_markup(alt, target, title))
        else:
            output.append(f'<a href="{safe_url(url)}">{prose(label)}</a>')
        start = match.end()
    output.append(prose(text[start:]))
    return ''.join(output)


def split_table_row(line: str) -> list[str]:
    # Keep escaped pipes and pipes inside code spans in the same table cell.
    value = line.strip()
    if value.startswith("|"): value = value[1:]
    if value.endswith("|") and not value.endswith("\\|"): value = value[:-1]
    cells, current, code_ticks = [], [], 0
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\" and index + 1 < len(value) and value[index + 1] == "|":
            current.append("|")
            index += 2
            continue
        if char == "`":
            end = index
            while end < len(value) and value[end] == "`": end += 1
            run = end - index
            if not code_ticks: code_ticks = run
            elif code_ticks == run: code_ticks = 0
            current.append(value[index:end])
            index = end
            continue
        if char == "|" and not code_ticks:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    cells.append("".join(current).strip())
    return cells


def is_table_separator(line: str) -> bool:
    cells = split_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def is_block_start(lines: list[str], index: int) -> bool:
    line = lines[index]
    if not line.strip():
        return True
    if HEADING_RE.match(line) or line.startswith("```") or line.startswith(">"):
        return True
    if LIST_RE.match(line) or ORDERED_RE.match(line) or IMAGE_RE.match(line.strip()):
        return True
    if line.strip().startswith("|") and index + 1 < len(lines) and is_table_separator(lines[index + 1]):
        return True
    return False


def render_markdown(source: str, *, reserved_anchors: tuple[str, ...] = (),
                    current: bool = False) -> tuple[str, list[tuple[int, str, str]]]:
    inline = package_inline if current else render_inline
    lines = source.splitlines()
    output: list[str] = []
    headings: list[tuple[int, str, str]] = []
    used_anchors = set(reserved_anchors)
    index = 0
    heading_index = 0

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped or META_RE.search(line):
            index += 1
            continue

        heading_match = HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            title = heading_match.group(2)
            if current and level == 2 and title.startswith('@slice '):
                parts = title.split(maxsplit=2)
                if len(parts) == 3:
                    title = f'{parts[2]} · {parts[1]}'
            heading_index += 1
            base = slugify(title, heading_index)
            anchor = base
            suffix = 2
            while anchor in used_anchors:
                anchor = f"{base}-{suffix}"
                suffix += 1
            used_anchors.add(anchor)
            headings.append((level, re.sub(r"`", "", title), anchor))
            output.append(f'<h{level} id="{anchor}">{inline(title)}</h{level}>')
            index += 1
            continue

        if line.startswith("```"):
            language = line[3:].strip()
            block: list[str] = []
            index += 1
            while index < len(lines) and not lines[index].startswith("```"):
                block.append(lines[index])
                index += 1
            index += 1 if index < len(lines) else 0
            rendered_code = (
                f'<pre><code class="language-{html.escape(language, quote=True)}">'
                f'{html.escape(chr(10).join(block))}</code></pre>'
            )
            if language == "mermaid":
                output.append(
                    '<details class="diagram-source"><summary>查看 Mermaid 图源码</summary>'
                    f"{rendered_code}</details>"
                )
            else:
                output.append(rendered_code)
            continue

        image_match = IMAGE_RE.match(stripped)
        if image_match:
            alt, target, title = image_match.groups()
            caption = title or alt
            output.append(
                '<figure class="diagram">'
                f'{image_markup(alt, target, current=current)}'
                f'<figcaption>{inline(caption)}</figcaption>'
                '</figure>'
            )
            index += 1
            continue

        if stripped.startswith("|") and index + 1 < len(lines) and is_table_separator(lines[index + 1]):
            headers = split_table_row(line)
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(split_table_row(lines[index]))
                index += 1
            output.append('<div class="table-wrap"><table><thead><tr>')
            output.extend(f"<th>{inline(cell)}</th>" for cell in headers)
            output.append("</tr></thead><tbody>")
            for row in rows:
                output.append("<tr>")
                padded = row + [""] * max(0, len(headers) - len(row))
                output.extend(f"<td>{inline(cell)}</td>" for cell in padded[: len(headers)])
                output.append("</tr>")
            output.append("</tbody></table></div>")
            continue

        if line.startswith(">"):
            quote_lines: list[str] = []
            while index < len(lines) and lines[index].startswith(">"):
                quote_lines.append(lines[index].lstrip("> "))
                index += 1
            output.append(f"<blockquote>{inline(' '.join(quote_lines))}</blockquote>")
            continue

        list_match = LIST_RE.match(line)
        if list_match:
            items: list[str] = []
            while index < len(lines):
                match = LIST_RE.match(lines[index])
                if not match:
                    break
                items.append(match.group(1))
                index += 1
            output.append("<ul>" + "".join(f"<li>{inline(item)}</li>" for item in items) + "</ul>")
            continue

        ordered_match = ORDERED_RE.match(line)
        if ordered_match:
            items = []
            while index < len(lines):
                match = ORDERED_RE.match(lines[index])
                if not match:
                    break
                items.append(match.group(1))
                index += 1
            output.append("<ol>" + "".join(f"<li>{inline(item)}</li>" for item in items) + "</ol>")
            continue

        paragraph = [stripped]
        index += 1
        while index < len(lines) and not is_block_start(lines, index):
            paragraph.append(lines[index].strip())
            index += 1
        output.append(f"<p>{inline(' '.join(paragraph))}</p>")

    return "\n".join(output), headings


def package_inputs(source_path: Path):
    manifest_path = source_path.parent / 'package-manifest.json'
    if not manifest_path.is_file(): return None, {}
    root = source_path.parent.resolve()
    if not manifest_path.resolve().is_relative_to(root):
        raise ValueError('manifest escapes source directory')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if not isinstance(manifest, dict):
        raise ValueError('package manifest must be an object')
    if manifest.get('framework_version') not in SUPPORTED_CURRENT_VERSIONS: return None, {}
    files = {'package-manifest.json': manifest_path}
    for raw in manifest['artifacts']:
        if raw == manifest.get('readable_artifact'): continue
        if not raw or '\\' in raw or ':' in raw or '..' in Path(raw).parts or Path(raw).is_absolute():
            raise ValueError('unsafe package artifact path')
        path = (root / raw).resolve()
        if not path.is_relative_to(root) or path == root:
            raise ValueError('package artifact escapes source directory')
        files[raw] = path
    return manifest, files


def package_fingerprint(source_path: Path, markdown: str) -> str:
    _, files = package_inputs(source_path)
    digest = hashlib.sha256(markdown.encode('utf-8'))
    for name, path in sorted(files.items()):
        digest.update(name.encode('utf-8') + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def render_plan(source_path: Path) -> str:
    manifest, files = package_inputs(source_path)
    if manifest is None: return ''
    plan = json.loads(files[manifest['plan_artifact']].read_text(encoding='utf-8'))
    if manifest['framework_version'] == CURRENT_VERSION:
        context = json.loads(files[manifest['context_artifact']].read_text(encoding='utf-8'))
        return delivery_tables(plan, context)[0]
    # Frozen 0.10 plan tables are included in the byte-for-byte freshness check.
    labels = dict(id='标识', statement='需求行为', source_ids='来源', acceptance_ids='验收',
                  criterion='验收标准', method='验证方式', owner='负责人', state='状态',
                  definition='契约定义', evidence='证据', title='名称', objective='目标',
                  scope='范围', non_goals='非目标', requirements='需求', contracts='契约',
                  depends_on='前置任务', responsibility='已确认职责', collaborators='协作者',
                  slice_id='所属切片', task_ids='任务', readiness='材料就绪度', blockers='阻塞',
                  conditions='条件', authorized='已授权', approval='批准记录',
                  integration_owner='联调负责人', acceptance_owner='验收负责人',
                  kind='变更类型', before='原语义', after='新语义', affected_tasks='影响任务',
                  approved_by='批准人', approved_at='批准时间', approved_package_version='批准包版本',
                  decision_by='最迟决策点', isolation='隔离理由', invalidated_tasks='失效任务',
                  high_consequence='高后果未决项')
    def value(item):
        if isinstance(item, bool): return '是' if item else '否'
        if isinstance(item, list):
            return '<ul>' + ''.join('<li>' + value(x) + '</li>' for x in item) + '</ul>' if item else '无'
        if isinstance(item, dict):
            return '<dl>' + ''.join('<dt>' + html.escape(labels.get(k,k)) + '</dt><dd>' + value(v) + '</dd>' for k,v in item.items()) + '</dl>'
        return html.escape(str(item))
    def table(fields, rows):
        headers = ''.join('<th>' + html.escape(labels.get(field,field)) + '</th>' for field in fields)
        body = ''.join('<tr>' + ''.join('<td>' + value(row.get(field, '')) + '</td>' for field in fields) + '</tr>' for row in rows)
        return '<div class="table-wrap"><table><thead><tr>' + headers + '</tr></thead><tbody>' + body + '</tbody></table></div>'
    result = '<h2 id="structured-plan">结构化交付映射（由 delivery-plan.json 派生）</h2>'
    for key, title in [('requirements','需求'), ('acceptance','验收'), ('contracts','契约'), ('tasks','任务'), ('slices','切片与授权'), ('changes','变化')]:
        rows = plan[key]
        if not rows: continue
        result += '<h3>' + title + '</h3>'
        if key in {'tasks','slices'}:
            for row in rows:
                result += '<h4>' + html.escape(row['id'] + ' ' + row.get('title','')) + '</h4>'
                result += '<div class="table-wrap"><table><thead><tr><th>字段</th><th>内容</th></tr></thead><tbody>'
                result += ''.join('<tr><td>' + html.escape(labels.get(k,k)) + '</td><td>' + value(v) + '</td></tr>' for k,v in row.items() if k not in {'id','title'})
                result += '</tbody></table></div>'
        else:
            fields = list(dict.fromkeys(field for row in rows for field in row))
            result += table(fields, rows)
    return result


READINESS = dict(not_assessed='待评估', ready='已就绪', conditionally_ready='有条件就绪',
                 not_ready='未就绪', invalid_input='输入无效')
BASELINE = dict(candidate='候选', approved='已登记批准', superseded='已被替代')
SCOPE = dict(none='未授权', bounded='限定任务', full='全部任务')
MODES = dict(new='新需求', enhancement='存量新增', delta='需求变更')
ROUTES = dict(light='轻量', standard='标准', complete='完整')


def plan_value(item):
    """Escape every leaf, including IDs, evidence, write paths and member names."""
    if isinstance(item, dict):
        return '<dl>' + ''.join(f'<dt>{html.escape(k)}</dt><dd>{plan_value(v)}</dd>'
                                 for k, v in item.items()) + '</dl>'
    if isinstance(item, list):
        if not item:
            return '无'
        if len(item) == 1:
            return plan_value(item[0])
        return '<ul>' + ''.join(f'<li>{plan_value(v)}</li>' for v in item) + '</ul>'
    return html.escape(str(item)) if item else '未登记'


def delivery_tables(plan, context):
    """Group by the reader's questions, independently of the order of JSON keys."""
    headings = [(2, '结构化交付映射', 'structured-plan')]
    output = ['<h2 id="structured-plan">结构化交付映射</h2>']

    def table(anchor, title, fields, rows, empty=''):
        if not rows and not empty:
            return
        headings.append((3, title, anchor))
        output.append(f'<h3 id="{anchor}">{title}</h3>')
        if not rows:
            output.append(f'<p>{empty}</p>')
            return
        output.append(f'<div class="table-wrap plan"><table aria-labelledby="{anchor}"><thead><tr>')
        output.extend(f'<th scope="col">{field}</th>' for field in fields)
        output.append('</tr></thead><tbody>')
        for row in rows:
            output.append('<tr>')
            output.extend(f'<td data-label="{label}"><div>{plan_value(item)}</div></td>'
                          for label, item in zip(fields, row))
            output.append('</tr>')
        output.append('</tbody></table></div>')

    tasks, slices = plan['tasks'], plan['slices']
    by_acceptance = {}
    for task in tasks:
        for ac in task['acceptance_ids']:
            by_acceptance.setdefault(ac, []).append(task['id'])
    table('plan-acceptance', '验收标准与验证方法', ('验收', '验收标准', '验证方法', '对应任务'),
          [(a['id'], a['criterion'], a['method'], by_acceptance.get(a['id'], '待分配'))
           for a in plan['acceptance']], '尚未登记验收标准和验证方法。')
    table('plan-tasks', '任务与依赖', ('任务', '所属切片', '负责人', '前置任务', '对应验收'),
          [(t['id'] + ' ' + t['title'], t['slice_id'], t['owner'], t['depends_on'], t['acceptance_ids'])
           for t in tasks], '尚未登记任务。')
    table('plan-boundaries', '职责边界', ('任务', '分工', '目标与范围', '非目标', '独占写入路径'),
          [(t['id'], {'任务职责': t['responsibility'], '协作者': t['collaborators']},
            {'目标': t['objective'], '范围': t['scope']}, t['non_goals'], t.get('write_paths'))
           for t in tasks])
    table('plan-team', '团队已确认职责', ('成员', '已确认职责', '可用时间'),
          [(m['member_id'], m['confirmed_responsibilities'], m['availability']) for m in context['team']])
    table('plan-slices', '切片与授权登记', ('切片', '任务', '材料就绪度', '开发授权', '责任人', '阻塞原因'),
          [({'标识': s['id'], '补充来源': s['source_ids']} if s.get('source_ids') else s['id'],
            s['task_ids'], READINESS.get(s['readiness'], s['readiness']),
            '已登记' if s['authorized'] else '未登记',
            {'联调': s['integration_owner'], '验收': s['acceptance_owner']}, s['blockers'])
           for s in slices], '尚未登记切片。')
    table('plan-conditions', '待决条件', ('切片', '条件', '责任与期限', '隔离理由', '失效任务'),
          [(s['id'], c['id'] + ('（高后果）' if c['high_consequence'] else ''),
            {'负责人': c['owner'], '最迟决策点': c['decision_by']}, c['isolation'], c['invalidated_tasks'])
           for s in slices for c in s['conditions']])
    approvals = []
    for s in slices:
        if 'approval' not in s and 'independent_review' not in s:
            continue
        a, review = s.get('approval', {}), s.get('independent_review', {})
        record = {'批准人': a.get('approved_by'), '时间': a.get('approved_at'),
                  '包版本': a.get('approved_package_version'), '证据': a.get('evidence')}
        if a.get('content_sha256'):
            record['内容指纹（前 12 位）'] = a['content_sha256'][:12]
        carry = a.get('carry_forward')
        approvals.append((s['id'], record if a else None,
                          {'沿用至': carry['to_version'], '证据': carry['evidence']} if carry else None,
                          {'复读人': review['reviewer'], '证据': review['evidence']} if review else None))
    table('plan-approvals', '批准与复读记录', ('切片', '批准登记', '沿用登记', '独立复读'), approvals)
    table('plan-requirements', '需求与来源', ('需求', '需求行为', '来源', '对应验收'),
          [(r['id'], r['statement'], r['source_ids'], r['acceptance_ids']) for r in plan['requirements']])
    table('plan-links', '任务关联', ('任务', '需求', '契约'),
          [(t['id'], t['requirements'], t['contracts']) for t in tasks])
    table('plan-contracts', '契约与所有权', ('契约', '负责人', '登记状态', '契约定义', '证据'),
          [(c['id'], c['owner'], '已确认' if c['state'] == 'confirmed' else '拟议',
            c['definition'], c['evidence']) for c in plan['contracts']])
    table('plan-changes', '变更记录', ('标识', '变更类型', '原语义', '新语义', '影响任务'),
          [(c['id'], c['kind'], c['before'], c['after'], c['affected_tasks']) for c in plan['changes']])
    return ''.join(output), headings


def handoff(manifest, plan, context, heading):
    """Present the recorded state without validating or granting authority."""
    esc = html.escape
    status = [('材料就绪度', READINESS, 'readiness'), ('基线批准', BASELINE, 'baseline_status'),
              ('开发范围', SCOPE, 'development_scope')]
    state = ''.join(f'<div><dt>{label}</dt><dd>{esc(labels.get(manifest[key], manifest[key]))}</dd></div>'
                    for label, labels, key in status)
    notices = []
    work = manifest['authorized_work']
    if work:
        more = f' <a href="#plan-slices">共 {len(work)} 项</a>' if len(work) > 4 else ''
        notices.append('<strong>登记任务</strong> ' + esc('、'.join(work[:4])) + more)
    blockers = [(s['id'], reason) for s in plan['slices'] for reason in s['blockers']]
    if blockers:
        sid, reason = blockers[0]
        more = (f' <a href="#plan-slices">查看全部 {len(blockers)} 项</a>'
                if len(blockers) > 1 else '')
        notices.append(f'<strong>阻塞原因</strong> {esc(sid)} · {esc(reason)}{more}')
    elif manifest['readiness'] in {'not_assessed', 'not_ready', 'invalid_input'}:
        reason = context['unknowns'][0] if context['unknowns'] else '请核对正文中的输入、范围和就绪条件。'
        notices.append(f'<strong>待核对</strong> {esc(reason)}')
    if any(s['conditions'] for s in plan['slices']):
        notices.append('<a href="#plan-conditions">核对待决条件、负责人和期限</a>')
    if not work and not notices:
        notices.append('请先核对基线批准与切片的授权范围。')
    notice = ''.join(f'<p>{item}</p>' for item in notices)
    indexes = []
    for path in manifest['entrypoints']:
        # Pure project-relative navigation never refers to the machine rendering the document.
        relative = posixpath.relpath('/' + path, '/' + manifest['package_path'])
        indexes.append(f'<a href="{quote(relative)}">{esc(path)}</a>')
    files = ' · '.join(f'<a href="{quote(path)}">{label}</a>' for label, path in [
        ('正文', manifest['primary_artifact']), ('清单', 'package-manifest.json'),
        ('项目上下文', manifest['context_artifact']), ('交付计划', manifest['plan_artifact'])])
    checks = plan['acceptance']
    if not checks:
        method = '尚未登记验收方法。'
    elif len(checks) == 1 and len(checks[0]['method']) <= 100:
        method = esc(checks[0]['method']) + ' <a href="#plan-acceptance">查看验收标准</a>'
    else:
        method = f'按任务对应的验收编号，核对<a href="#plan-acceptance">{len(checks)} 项验收标准与验证方法</a>。'
    mode, route = manifest['mode'], manifest['route']
    return f'''<header id="handoff">
    <p class="identity">项目 {esc(manifest["project_id"])} · {esc(manifest["package_id"])} · 包版本 {esc(manifest["package_version"])} · 框架 {esc(manifest["framework_version"])} · {esc(MODES.get(mode, mode))} / {esc(ROUTES.get(route, route))}</p>
    {heading}
    <dl class="status" aria-label="清单登记状态">{state}</dl>
    {notice}
    <p class="disclaimer">本页仅展示登记状态，未核实批准真实性，也不授予开发权限。</p>
    <p><strong>项目索引</strong> {'、'.join(indexes)}</p>
    <p><strong>包内入口</strong> {files}</p>
    <p><strong>接手核对</strong> <a href="#plan-tasks">任务与依赖</a> · <a href="#plan-slices">切片与授权</a></p>
    <p><strong>验证方法</strong> {method}</p>
    </header>'''


HANDOFF_CSS = """
    .shell { max-width:1480px; grid-template-columns:248px minmax(0,1fr); overflow-wrap:anywhere; }
    main { margin:22px; padding:32px clamp(20px,3vw,48px) 72px; }
    .toc { font-size:14px; }
    .toc li { margin:7px 0; }
    .toc .toggle { display:none; }
    a { text-underline-offset:.2em; }
    :target { scroll-margin-top:16px; }
    #handoff { padding-bottom:16px; margin-bottom:24px; border-bottom:1px solid var(--line); }
    #handoff h1 { font-size:clamp(22px,2.2vw,32px); margin:6px 0 18px; }
    #handoff p { margin:6px 0; font-size:15px; line-height:1.6; }
    #handoff .identity, #handoff .disclaimer { color:var(--muted); font-size:14px; }
    #handoff .disclaimer { margin-bottom:14px; }
    #handoff strong { margin-right:.45em; }
    .status { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); margin:0 0 14px;
        background:var(--head); border-radius:10px; padding:12px 0; text-align:center; }
    .status div + div { border-left:1px solid var(--line); }
    .status dt { font-size:13px; }
    .status dd { margin:0; font-size:18px; font-weight:650; }
    .plan th, .plan td { min-width:0; white-space:normal; }
    .plan ul, .plan dl { margin:0; }
    .plan ul { padding-left:1.2em; }
    .plan dt { color:var(--muted); font-size:13px; }
    .plan dd { margin:0 0 6px; }
    @media screen and (max-width:980px) {
      .toc { padding:8px 16px; }
      .toc strong, .toc:not(:target) ul { display:none; }
      .toc:not(:target) .expand, .toc:target .collapse { display:inline-block; padding:3px 0; color:var(--accent); }
      main { margin:0; padding:16px 16px 50px; border:0; border-radius:0; }
      #handoff .identity, #handoff .disclaimer { font-size:13px; }
      #handoff h1 { margin:6px 0 12px; }
      .status dd { font-size:15px; }
      .status { padding:8px 0; }
      h2 { margin-top:36px; }
      .plan table, .plan tbody, .plan tr { display:block; }
      .plan thead { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
      .plan td { display:grid; grid-template-columns:6.2em minmax(0,1fr); gap:6px; padding:7px 10px; border:0; }
      .plan td::before { content:attr(data-label); font-weight:600; }
      .plan tr + tr { border-top:1px solid var(--line); }
    }
    @media (prefers-reduced-motion:reduce) { html { scroll-behavior:auto; } }
    @media print { h2,h3 { break-after:avoid; } tr { break-inside:avoid; } #handoff { break-inside:avoid; } }"""


def build_html(source_path: Path, markdown: str, title_override: str = "") -> str:
    manifest, files = package_inputs(source_path)
    fingerprint = package_fingerprint(source_path, markdown)
    title_match = re.search(r"^#\s+(.+)$", markdown, re.MULTILINE)
    title = (manifest or {}).get('readable_title') or (title_match.group(1) if title_match else source_path.stem)
    if title_override:
        if manifest is not None and title_override != title:
            raise ValueError('package title override must be recorded in manifest readable_title before rendering')
        title = title_override
    current = manifest is not None and manifest['framework_version'] == CURRENT_VERSION
    if current:
        plan = json.loads(files[manifest['plan_artifact']].read_text(encoding='utf-8'))
        context = json.loads(files[manifest['context_artifact']].read_text(encoding='utf-8'))
        tables, sections = delivery_tables(plan, context)
        reserved = ('package-toc', 'handoff', *(anchor for _, _, anchor in sections))
        content, headings = render_markdown(markdown, reserved_anchors=reserved, current=True)
        if content.startswith('<h1 '):
            start, end, content = content.partition('</h1>')
            heading = start + end
        else:
            heading = f'<h1>{html.escape(title)}</h1>'
        content = handoff(manifest, plan, context, heading) + content + tables
        headings = [(2, '接手概览', 'handoff')] + headings + sections
    else:
        # Preserve frozen HTML bytes, including navigation, styles and CSP.
        plan_content = render_plan(source_path)
        reserved_anchors = ('structured-plan',) if plan_content else ()
        content, headings = render_markdown(markdown, reserved_anchors=reserved_anchors)
        content += plan_content
        if plan_content:
            headings.append((2, "结构化交付映射", "structured-plan"))
    meta_match = META_RE.search(markdown)
    meta_comment = f"<!-- predev-meta: {meta_match.group(1)} -->" if meta_match else ""
    nav_items = []
    for level, label, anchor in headings:
        if level in {2, 3}:
            nav_items.append(
                f'<li class="level-{level}"><a href="#{anchor}">{html.escape(label)}</a></li>'
            )
    navigation = "\n".join(nav_items)
    if current:
        nav = ('<nav class="toc" id="package-toc" aria-label="目录"><strong>文档目录</strong>'
               '<a class="toggle expand" href="#package-toc">展开目录</a>'
               '<a class="toggle collapse" href="#handoff">收起目录</a>'
               f'<ul>{navigation}</ul></nav>')
    else:
        nav = f'<nav class="toc" aria-label="目录"><strong>文档目录</strong><ul>{navigation}</ul></nav>'
    image_policy = "'self' file:" if current else "'self' file: data: https: http:"
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src {image_policy}; base-uri 'none'; form-action 'none'">
  <title>{html.escape(title)}</title>
  {meta_comment}
  <!-- predev-derived-from: {html.escape(source_path.name)} -->
  <!-- predev-source-sha256: {fingerprint} -->
  <style>
    :root {{ color-scheme: light dark; --bg:#f5f7fb; --paper:#fff; --text:#172033; --muted:#64748b; --line:#dbe3ef; --head:#eef4ff; --accent:#2563eb; --warn-bg:#fff7df; --warn-line:#f59e0b; --code:#eef2f7; }}
    * {{ box-sizing:border-box; }}
    html {{ scroll-behavior:smooth; }}
    body {{ margin:0; background:var(--bg); color:var(--text); font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif; line-height:1.72; }}
    .shell {{ display:grid; grid-template-columns:280px minmax(0,1fr); max-width:1680px; margin:0 auto; }}
    .toc {{ position:sticky; top:0; align-self:start; height:100vh; overflow:auto; padding:28px 22px; border-right:1px solid var(--line); background:var(--paper); }}
    .toc strong {{ display:block; margin-bottom:12px; }}
    .toc ul {{ list-style:none; padding:0; margin:0; }}
    .toc li {{ margin:3px 0; }}
    .toc .level-3 {{ padding-left:14px; font-size:13px; }}
    .toc a {{ color:var(--muted); text-decoration:none; }}
    .toc a:hover {{ color:var(--accent); }}
    main {{ min-width:0; margin:28px; padding:48px 54px 80px; background:var(--paper); border:1px solid var(--line); border-radius:16px; box-shadow:0 12px 34px rgba(15,23,42,.06); }}
    h1 {{ margin:0 0 26px; font-size:32px; line-height:1.25; }}
    h2 {{ margin:58px 0 18px; padding-bottom:10px; border-bottom:2px solid var(--line); font-size:25px; }}
    h3 {{ margin:36px 0 14px; font-size:20px; }}
    h4 {{ margin:26px 0 10px; font-size:17px; }}
    p {{ margin:10px 0; }}
    a {{ color:var(--accent); }}
    main img {{ max-width:100%; height:auto; }}
    code {{ padding:2px 6px; border-radius:5px; background:var(--code); font-family:"SFMono-Regular",Consolas,monospace; font-size:.9em; }}
    pre {{ overflow:auto; padding:18px; border:1px solid var(--line); border-radius:10px; background:var(--code); }}
    pre code {{ padding:0; background:transparent; }}
    blockquote {{ margin:18px 0; padding:14px 18px; border-left:4px solid var(--warn-line); background:var(--warn-bg); border-radius:0 8px 8px 0; }}
    ul,ol {{ padding-left:26px; }}
    li {{ margin:4px 0; }}
    .table-wrap {{ width:100%; margin:18px 0 28px; overflow-x:auto; border:1px solid var(--line); border-radius:10px; }}
    table {{ width:100%; border-collapse:separate; border-spacing:0; font-size:14px; line-height:1.55; }}
    th {{ position:sticky; top:0; padding:11px 12px; text-align:left; vertical-align:top; background:var(--head); border-bottom:1px solid var(--line); white-space:nowrap; }}
    td {{ min-width:108px; padding:11px 12px; vertical-align:top; border-bottom:1px solid var(--line); }}
    tr:last-child td {{ border-bottom:0; }}
    tbody tr:nth-child(even) {{ background:color-mix(in srgb,var(--head) 35%,transparent); }}
    .diagram {{ margin:24px 0 34px; padding:16px; border:1px solid var(--line); border-radius:12px; background:#fff; }}
    .diagram a {{ display:block; }}
    .diagram img {{ display:block; width:100%; height:auto; max-height:900px; object-fit:contain; }}
    figcaption {{ margin-top:10px; color:#475569; text-align:center; font-size:14px; }}
    .diagram-source {{ margin:-22px 0 30px; color:var(--muted); font-size:13px; }}
    .diagram-source summary {{ cursor:pointer; user-select:none; }}
    .diagram-source pre {{ margin-top:8px; }}
    @media (prefers-color-scheme:dark) {{
      :root {{ --bg:#0f172a; --paper:#111c30; --text:#e5edf8; --muted:#a7b4c7; --line:#30405a; --head:#192b49; --accent:#7db2ff; --warn-bg:#3a2d12; --warn-line:#fbbf24; --code:#1d293d; }}
      .diagram {{ background:#fff; }}
      tbody tr:nth-child(even) {{ background:#15223a; }}
    }}
    @media (max-width:980px) {{ .shell {{ display:block; }} .toc {{ position:relative; height:auto; border-right:0; border-bottom:1px solid var(--line); }} main {{ margin:12px; padding:28px 20px 60px; }} h1 {{ font-size:27px; }} h2 {{ font-size:22px; }} }}
    @media print {{ body {{ background:#fff; }} .shell {{ display:block; max-width:none; }} .toc {{ display:none; }} main {{ margin:0; padding:0; border:0; box-shadow:none; }} .table-wrap {{ overflow:visible; }} table {{ font-size:10px; }} .diagram {{ break-inside:avoid; }} }}{HANDOFF_CSS if current else ''}
  </style>
</head>
<body>
  <div class="shell">
    {nav}
    <main>{content}</main>
  </div>
</body>
</html>
'''


def publish_html(source, target, title):
    """Replace one derived file only when its inputs and previous output remain current."""
    prior = target.read_bytes() if target.exists() else None
    markdown = source.read_text(encoding='utf-8')
    before = package_fingerprint(source, markdown)
    rendered = build_html(source, markdown, title)
    staging = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.predev-', delete=False) as f:
            staging = Path(f.name)
            f.write(rendered.encode('utf-8'))
        if (package_fingerprint(source, source.read_text(encoding='utf-8')) != before or
                target.is_symlink() or (target.read_bytes() if target.exists() else None) != prior):
            raise ValueError('package changed while rendering; review and rerun')
        if target.exists():
            staging.chmod(target.stat().st_mode & 0o777)
        staging.replace(target)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--title", default="")
    args = parser.parse_args()

    source_path = Path(args.source).resolve()
    output_path = Path(args.output).resolve()
    if Path(args.output).is_symlink() or (output_path.is_file() and output_path.stat().st_nlink > 1):
        parser.error("output must not be a symbolic link or a hard link")
    if source_path.suffix.lower() != ".md":
        parser.error("source must use .md")
    if output_path.parent != source_path.parent:
        parser.error("output must be beside source Markdown")
    if not source_path.is_file():
        parser.error(f"source does not exist: {source_path}")
    try:
        output_path.relative_to(source_path.parent)
    except ValueError:
        parser.error("output must remain inside the source package directory")
    if output_path.suffix.lower() != ".html":
        parser.error("output must use .html")

    try:
        manifest, _ = package_inputs(source_path)
        if manifest and manifest['framework_version'] == CURRENT_VERSION:
            if (source_path.name != manifest['primary_artifact'] or
                    output_path.name != manifest['readable_artifact']):
                raise ValueError('use the declared primary and readable artifacts')
        publish_html(source_path, output_path, args.title)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Cannot render package: {exc}\n")
    print(f"READABLE PACKAGE RENDERED: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
