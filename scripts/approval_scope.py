"""Content-bound reviews for 0.11 packages. No writes, network calls or approval creation."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(obj):
    return digest(json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode())


def scoped_prose(markdown, slice_ids):
    """Keep unscoped business prose shared. Omit only presentation and package metadata."""
    sections = defaultdict(list)
    scope = ''
    fence = None
    for line in markdown.splitlines():
        s = line.strip()
        if fence:
            sections[scope].append(line)
            if s.startswith(fence) and not s[len(fence):].strip():
                fence = None
            continue
        if s.startswith(('```', '~~~')):
            fence = s[:3]
            sections[scope].append(s)
            continue
        if not s or re.fullmatch(r'<!--\s*predev-meta:\s*[^>]+-->', s):
            continue
        if re.match(r'^#{1,2}\s+', s):
            scope = ''
            if s.startswith('## @slice '):
                scope = s.split()[2]
                if scope not in slice_ids:
                    raise ValueError(f'unknown Markdown slice {scope}')
        # Ordinary heading and emphasis styling are not product changes.
        s = re.sub(r'^#{1,6}\s+', '', s)
        if '`' not in s:
            s = re.sub(r'\*\*([^*\n]+)\*\*', r'\1', s)
        sections[scope].append(s)
    return {k: '\n'.join(v) for k, v in sections.items()}


def resolve_local(root, raw):
    if (not raw or raw.startswith(('/', '~')) or '..' in PurePosixPath(raw).parts
            or any(c in raw for c in '\\:?#\0\r\n')):
        raise ValueError(f'unsafe project-relative path {raw!r}')
    path = (root / raw).resolve()
    if path == root or root not in path.parents:
        raise ValueError(f'path escapes its root: {raw!r}')
    return path


def file_digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(65536), b''):
            h.update(block)
    return h.hexdigest()


def evidence(root, package, source):
    """Resolve explicit file references only. Remote and verbal claims need human evidence."""
    loc = source['locator']
    revision = source['revision']
    if loc.startswith(('https://', 'http://', 'record:')):
        if loc.startswith('record:'):
            if not loc[7:].strip():
                raise ValueError('empty record locator')
        else:
            parsed = urlsplit(loc)
            if not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('invalid external source URL')
        if not source.get('verification_evidence', '').strip():
            return None, 'external reference needs verification_evidence'
        return 'manual', None
    path = (resolve_local(root, loc[8:]) if loc.startswith('project:')
            else resolve_local(package, loc))
    if not path.is_file():
        return None, 'missing local source'
    actual = file_digest(path)
    if revision.lower().startswith('sha256:') and revision.lower()[7:] != actual:
        return actual, 'source revision does not match file bytes'
    return actual, None


def reachable(edges, seeds):
    pending = list(seeds)
    seen = set()
    while pending:
        key = pending.pop()
        if key not in seen:
            seen.add(key)
            pending.extend(edges.get(key, ()))
    return seen


def overlap(left, right):
    a, b = left.casefold(), right.casefold()
    return a == b or a.startswith(b + '/') or b.startswith(a + '/')


def write_conflicts(root, tasks):
    """Overlapping writers need a common owner or explicit ordering."""
    paths = []
    for tid, task in tasks.items():
        for raw in task.get('write_paths', []):
            name = resolve_local(root, raw).relative_to(root).as_posix()
            paths.append((name, tid))
    conflicts = []
    edges = {k: t['depends_on'] for k, t in tasks.items()}
    ancestors = {}
    for i, (path, tid) in enumerate(paths):
        for other, oid in paths[:i]:
            if tid == oid or not overlap(path, other):
                continue
            if tasks[tid]['owner'] and tasks[tid]['owner'] == tasks[oid]['owner']:
                continue
            for key in (tid, oid):
                if key not in ancestors:
                    ancestors[key] = reachable(edges, [key])
            if oid not in ancestors[tid] and tid not in ancestors[oid]:
                conflicts.append((tid, oid, f'overlapping writes: {tid} ({path}), {oid} ({other})'))
    return conflicts


def catalog(items, key='id'):
    return {v[key]: v for v in items}


def subset(data, ids):
    return [data[k] for k in sorted(set(ids))]


def project_scope(root, package, manifest, context, plan, prose):
    """Build the exact review subjects. Called only after schema and reference checks."""
    root, package = Path(root).resolve(), Path(package).resolve()
    slices = catalog(plan['slices'])
    tasks = catalog(plan['tasks'])
    reqs = catalog(plan['requirements'])
    contracts = catalog(plan['contracts'])
    acs = catalog(plan['acceptance'])
    members = catalog(context['team'], 'member_id')
    contents = scoped_prose(prose, slices)
    errors, notes = [], []
    sources, failures = {}, {}
    locators = defaultdict(set)
    for item in manifest['sources']:
        key = item['source_id']
        role = next(role for role, ids in manifest['source_policy'].items()
                    if role.endswith('_sources') and key in ids)
        if role == 'excluded_sources':
            continue
        locators[item['locator']].add(key)
        actual, issue = evidence(root, package, item)
        if issue:
            failures[key] = f'{key}: {issue} ({item["locator"]})'
        if actual == 'manual':
            notes.append(f'{key}: external evidence recorded, not checked online')
        sources[key] = dict({k: v for k, v in item.items() if k != 'checked_at'},
                            content=actual, role=role)
    # A reused ID belongs to the old baseline; if it cannot be matched to a current
    # item or an explicitly referenced source, conservatively treat it as shared.
    plan_ids = reqs.keys() | acs.keys() | tasks.keys() | slices.keys() | contracts.keys()
    referenced = {s for r in reqs.values() for s in r['source_ids']}
    referenced.update(s for sl in slices.values() for s in sl.get('source_ids', []))
    shared = set()
    for ref in manifest['baseline_refs']:
        origin = locators.get(ref['locator'])
        if not origin:
            errors.append(f'baseline must reference a registered non-excluded source: {ref["locator"]}')
        elif not origin & referenced and not plan_ids.intersection(ref['reused_items']):
            shared.update(origin)
            notes.append(f'baseline has no mapped current ID, reviewed as shared: {ref["locator"]}')
    # Diagrams are package-wide contract evidence. Do not bind a derived preview image.
    diagrams = []
    for diagram in manifest['diagrams']:
        path = resolve_local(package, diagram['source'])
        diagrams.append([diagram['source'], file_digest(path)])
    common = dict(framework=manifest['framework_version'], project=manifest['project_id'],
                  package=manifest['package_id'], constraints=context['hard_constraints'],
                  assignment=context['assignment_policy'], prose=contents.get('', ''),
                  diagrams=diagrams, route=manifest['route'], mode=manifest['mode'])
    edges = {sid: set() for sid in slices}
    direct, parts, checks, paths = {}, {}, {}, {}
    per_slice = defaultdict(list)
    used_sources = set()
    for sid, sl in slices.items():
        task_ids = set(sl['task_ids'])
        group = subset(tasks, task_ids)
        edges[sid] = {tasks[d]['slice_id'] for t in group for d in t['depends_on']} - {sid}
        rids = {rid for t in group for rid in t['requirements']}
        aids = {ac for t in group for ac in t['acceptance_ids']}
        cids = {cid for t in group for cid in t['contracts']}
        ids = rids | aids | cids | task_ids | {sid}
        closures = [c for c in manifest['clarification_closures'] if ids.intersection(c['affected_ids'])]
        refs = {x for r in rids for x in reqs[r]['source_ids']} | {c['answer_source'] for c in closures}
        refs.update(sl.get('source_ids', []))
        refs.update(shared)
        for base in manifest['baseline_refs']:
            if ids.intersection(base['reused_items']):
                refs.update(locators[base['locator']])
        contract_files = {}
        for cid in sorted(cids):
            for prop in ('definition', 'evidence'):
                loc = contracts[cid][prop]
                refs.update(locators.get(loc, set()))
                if loc in manifest['artifacts']:
                    if loc in (manifest['readable_artifact'], manifest['plan_artifact'],
                               manifest['context_artifact'], manifest['primary_artifact']):
                        raise ValueError(f'{cid}: reference a specific contract source, not a package summary')
                    contract_files[loc] = file_digest(resolve_local(package, loc))
                elif loc.startswith('project:') and loc not in locators:
                    raise ValueError(f'{cid}: unregistered project contract source')

        if not refs <= sources.keys():
            raise ValueError(f'{sid}: missing or excluded source reference')
        used_sources.update(refs)
        owners = {sl['integration_owner'], sl['acceptance_owner']}
        owners.update(t['owner'] for t in group)
        owners.update(m for t in group for m in t['collaborators'])
        owners.update(contracts[c]['owner'] for c in cids)
        owners.update(c['owner'] for c in sl['conditions'])
        responsibilities = {m: sorted(members[m]['confirmed_responsibilities'])
                            for m in sorted(owners) if m and m in members}
        for name in sorted(refs & failures.keys()):
            per_slice[sid].append(failures[name])
        writes = {resolve_local(root, p).relative_to(root).as_posix()
                  for t in group for p in t.get('write_paths', [])}
        reads = {resolve_local(root, sources[k]['locator'][8:]).relative_to(root).as_posix()
                 for k in refs if sources[k]['locator'].startswith('project:')}
        paths[sid] = sorted(writes | reads)
        # Limit the effect of a baseline update to the slices reusing it.
        locs = {sources[k]['locator'] for k in refs}
        base_refs = [b for b in manifest['baseline_refs']
                     if b['locator'] in locs or ids.intersection(b['reused_items'])]
        subject = dict(common=common, prose=contents.get(sid, ''),
                       slice={k: v for k, v in sl.items() if k not in
                              ('approval', 'authorized', 'independent_review')},
                       tasks=group, paths=paths[sid],
                       requirements=[dict(r, acceptance_ids=sorted(aids.intersection(r['acceptance_ids'])))
                                     for r in subset(reqs, rids)], acceptance=subset(acs, aids),
                       contracts=subset(contracts, cids), contract_files=contract_files,
                       responsibilities=responsibilities,
                       sources=subset(sources, refs), baselines=base_refs, decisions=closures,
                       changes=[c for c in plan['changes'] if c['id'] in ids or
                                task_ids.intersection(c['affected_tasks'])])
        parts[sid] = {k: fingerprint(v) for k, v in subject.items()}
        direct[sid] = fingerprint(parts[sid])
        checks[sid] = [{'id': a, 'criterion': acs[a]['criterion'], 'method': acs[a]['method']}
                       for a in sorted(aids)]
    notes.extend(failures[k] for k in sorted(failures.keys() - used_sources))
    for a, b, issue in write_conflicts(root, tasks):
        writers = {tasks[tid]['slice_id'] for tid in (a, b)}
        if all(slices[sid]['readiness'] in ('ready', 'conditionally_ready') for sid in writers):
            for sid in writers:
                per_slice[sid].append(issue)
        else:
            notes.append(issue)
    result = {}
    for sid, sl in slices.items():
        upstream = reachable(edges, [sid]) - {sid}
        sha = fingerprint({'slice': direct[sid], 'upstream': {k: direct[k] for k in upstream}})
        approval = sl.get('approval')
        if approval is not None:
            carry = approval.get('carry_forward', {})
            if (approval['approved_package_version'] != manifest['package_version']
                    and carry.get('to_version') != manifest['package_version']):
                per_slice[sid].append('approval package version is stale')
            if approval.get('content_sha256') != sha:
                per_slice[sid].append('missing or stale approval content_sha256; review affected work')
            if manifest['route'] == 'complete' and 'independent_review' not in sl:
                per_slice[sid].append('complete approval requires independent_review evidence')
        for issue in per_slice[sid]:
            if sl['readiness'] in ('ready', 'conditionally_ready') or approval is not None:
                errors.append(f'{sid}: {issue}')
            else:
                notes.append(f'{sid}: {issue}')
        result[sid] = dict(content_sha256=sha, parts=parts[sid], upstream=sorted(upstream),
                           tasks=sorted(sl['task_ids']), readiness=sl['readiness'],
                           approval_recorded=approval is not None,
                           authorization_recorded=sl['authorized'],
                           digest_matches=(approval.get('content_sha256') == sha if approval else None),
                           paths=paths[sid], checks=checks[sid], issues=per_slice[sid])
    return {'slices': result, 'errors': list(dict.fromkeys(errors)), 'notes': notes}
