from __future__ import annotations

import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .bibliography import PILOT_METHOD, collect_works
from .sources import digest, now, page_blocks, parse_roster, pdf_research, person_name, profile_interests, program_facts, research_index

SETTINGS = Path(__file__).with_name('sources.json')
PROFILE_HOSTS = {
    'math.mit.edu', 'www.math.princeton.edu', 'www.pacm.princeton.edu', 'math.berkeley.edu',
    'mathematics.brown.edu', 'www.math.brown.edu', 'appliedmath.brown.edu',
    'math.washington.edu', 'amath.washington.edu',
}


def snapshot_id(payload):
    contents = {key: value for key, value in payload.items() if key != 'snapshot_id'}
    return digest(json.dumps(contents, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False))


def research_urls(dept):
    urls = dept.get('research', [])
    return [urls] if isinstance(urls, str) else urls


def official_data(fetcher, config, profile_limit):
    departments = config['departments']
    requests = {}
    for dept in departments.values():
        requests[dept['roster']] = 'faculty_roster'
        if dept.get('core_roster'):
            requests[dept['core_roster']] = 'faculty_roster'
        if dept.get('research_pdf'):
            requests[dept['research_pdf']] = 'faculty_research'
        requests.update((url, 'faculty_research') for url in research_urls(dept))
        requests.update((url, 'program_page') for url in dept['pages'].values())
        requests.update((p['specific_page'], 'program_page') for p in dept['programs'] if p.get('specific_page'))
    with ThreadPoolExecutor(max_workers=8) as pool:
        pages = dict(zip(requests, pool.map(fetcher.get, requests, requests.values())))

    rosters, department_sizes = {}, {}
    program_rows, people, appointments, source_issues = [], {}, [], []
    for department, dept in departments.items():
        school_key = dept['school']
        first_party = pages[dept['roster']]
        roster = list(parse_roster(first_party, dept['roster_parser'])) if first_party else []
        if not roster:
            source_issues.append(f'{department}: official roster returned no parseable people')
        core_page = pages.get(dept.get('core_roster'))
        if core_page:
            core = {person_name(record['name']): record for record in parse_roster(core_page, dept['roster_parser'])}
            roster = [*roster, *(r for name, r in core.items() if name not in {person_name(v['name']) for v in roster})]
            for record in roster:
                if person_name(record['name']) in core:
                    record.update(roster_role='core', title='PACM core faculty', source_url=core_page['url'],
                                  observed_at=core_page['checked_at'])
        if dept.get('core_roster') and not any(r['roster_role'] == 'core' for r in roster):
            source_issues.append(f'{department}: core faculty roster returned no parseable people')
        department_sizes[department] = dict(records=len(roster), roles=dict(Counter(p['roster_role'] for p in roster)))
        rosters[department] = roster
        name_set = {person_name(record['name']) for record in roster}
        supplemental = defaultdict(dict)
        for url in research_urls(dept):
            if pages[url]:
                for name, interests in research_index(pages[url], name_set).items():
                    supplemental[name].update((topic, url) for topic in interests)
        research_pdf = pages.get(dept.get('research_pdf'))
        if research_pdf:
            for name, interests in pdf_research(research_pdf, name_set).items():
                supplemental[name].update((topic, research_pdf['url']) for topic in interests)
        for record in roster:
            by_topic = dict.fromkeys(record['research_interests'], record['source_url'])
            by_topic.update(supplemental[person_name(record['name'])])
            record['research_interests'] = [dict(label=t, source_url=by_topic[t]) for t in sorted(by_topic)]

    enrichment = [record for roster in rosters.values() for record in
                  [r for r in roster if not r['research_interests'] and r['roster_role'] in {'core', 'affiliate'}
                   and r['profile_url'] and urlsplit(r['profile_url']).hostname in PROFILE_HOSTS][:profile_limit]]
    with ThreadPoolExecutor(max_workers=10) as pool:
        for record, page in zip(enrichment, pool.map(fetcher.get, (r['profile_url'] for r in enrichment),
                                                     ('faculty_profile' for _ in enrichment))):
            if page:
                record['research_interests'] = [dict(label=t, source_url=page['url']) for t in profile_interests(page)]

    for department, dept in departments.items():
        school_key = dept['school']
        school = config['schools'][school_key]
        program_pages = {label: pages[url] for label, url in dept['pages'].items() if pages[url]}
        blocks = {label: page_blocks(page) for label, page in program_pages.items()}
        if not blocks.get('admissions'):
            source_issues.append(f'{department}: admissions page returned no parseable content')
        for program in dept['programs']:
            specific = pages.get(program.get('specific_page'))
            evidence_pages = program_pages
            evidence_blocks = blocks
            if specific:
                evidence_pages = {**program_pages, 'specific': specific}
                evidence_blocks = {**blocks, 'specific': page_blocks(specific)}
            facts = program_facts(program, evidence_pages, evidence_blocks)
            program_rows.append(dict(program_key=program['key'], school_key=school_key, school_name=school['name'],
                                     ror_id=school['ror'], program_name=program['name'], degree=program['degree'],
                                     track=program['track'], delivery=program.get('delivery', 'campus'),
                                     admissions_url=dept['pages']['admissions'], facts=facts))
            seen = set()
            for record in rosters[department]:
                profile = record['profile_url'] or ''
                link = urlsplit(config.get('profile_aliases', {}).get(profile, profile))
                path = link.path.rstrip('/') + ('?' + link.query if link.query else '')
                if not path:
                    path = department
                key = digest('|'.join((school_key, person_name(record['name']), path)))
                if key in seen:
                    continue
                seen.add(key)
                people.setdefault(key, dict(person_key=key, name=record['name']))
                appointments.append({**record, 'school_key': school_key, 'person_key': key, 'program_key': program['key'],
                                     'advisor_eligibility': 'unknown', 'current_recruitment': 'unknown'})
    return dict(programs=program_rows, people=list(people.values()), appointments=appointments), department_sizes, source_issues


def grade(payload, coverage, roster_counts, source_issues):
    programs = payload['programs']
    app_counts = defaultdict(set)
    core_counts = defaultdict(set)
    research_counts = defaultdict(set)
    matched = defaultdict(set)
    for item in payload['appointments']:
        school = item['school_key']
        app_counts[school].add(item['person_key'])
        if item['roster_role'] == 'core':
            core_counts[school].add(item['person_key'])
        if item['research_interests']:
            research_counts[school].add(item['person_key'])
    for row in payload['authorships']:
        for school, person in row['pilot_matches'].items():
            matched[school].add(person)
    schools = {}
    for school in coverage:
        scoped = [p for p in programs if p['school_key'] == school]
        schools[school] = dict(programs=len(scoped), roster_people=len(app_counts[school]), core_faculty=len(core_counts[school]),
                               with_research_interests=len(research_counts[school]), matched_authors=len(matched[school]),
                               with_deadline_text=sum(bool(p['facts']['deadlines']) for p in scoped),
                               with_exact_deadline=sum(any(d['date'] for d in p['facts']['deadlines']) for p in scoped),
                               with_funding_evidence=sum(bool(p['facts']['evidence'].get('funding')) for p in scoped),
                               work_pages=coverage[school])
    return dict(schools=schools, departments=roster_counts, issues=source_issues,
                totals={name: len(payload[name]) for name in ('programs','people','appointments','works','authorships','rankings')},
                source_states=dict(Counter(row['state'] for row in payload['source_checks'])),
                topic_taxonomies=dict(Counter(row['taxonomy'] for row in payload['work_topics'])),
                valid_program_rosters=not source_issues,
                complete_publication_queries=all(page['complete'] for pages in coverage.values() for page in pages))


def collect(fetcher, pages, profile_limit):
    config = json.loads(SETTINGS.read_text(encoding='utf-8'))
    captured_at = now()
    observed_on = datetime.fromisoformat(captured_at).astimezone(ZoneInfo('Asia/Shanghai')).date()
    year_from, year_to = observed_on.year - 7, observed_on.year - 1
    official, roster_counts, issues = official_data(fetcher, config, profile_limit)
    publications, coverage = collect_works(fetcher, config['schools'], official['appointments'], year_from, year_to, pages)
    payload = dict(as_of=observed_on.isoformat(), captured_at=captured_at, year_from=year_from, year_to=year_to,
                   method_version=PILOT_METHOD, **official, **publications,
                   source_checks=sorted(fetcher.checks.values(), key=lambda row: row['source_url']))
    payload['quality'] = grade(payload, coverage, roster_counts, issues)
    payload['snapshot_id'] = snapshot_id(payload)
    return payload


def check(payload):
    if payload['snapshot_id'] != snapshot_id(payload):
        raise ValueError('Snapshot checksum does not match')
    if not payload['quality']['valid_program_rosters']:
        raise ValueError('Incomplete official inputs: ' + '; '.join(payload['quality']['issues']))
    programs = {v['program_key'] for v in payload['programs']}
    people = {v['person_key'] for v in payload['people']}
    works = {v['work_key']: v['author_count'] for v in payload['works']}
    actual_counts = Counter(v['work_key'] for v in payload['authorships'])
    if actual_counts != works or len(works) != len(payload['works']):
        raise ValueError('Publication author totals or publication keys are inconsistent')
    if any(r['person_key'] not in people or r['program_key'] not in programs for r in payload['appointments']):
        raise ValueError('Appointment references an unknown program or person')
    if any(r['work_key'] not in works for r in payload['work_topics']):
        raise ValueError('Topic references an unknown publication')
    if any(not r['title'] or not payload['year_from'] <= r['publication_year'] <= payload['year_to'] for r in payload['works']):
        raise ValueError('A publication has no title or is outside the scoring window')
    if any(person not in people for row in payload['authorships'] for person in row['pilot_matches'].values()):
        raise ValueError('An authorship match references an unknown faculty record')
    app_keys = [(r['program_key'], r['person_key']) for r in payload['appointments']]
    if len(app_keys) != len(set(app_keys)):
        raise ValueError('Duplicate appointment keys')


def quality_markdown(payload):
    quality = payload['quality']
    lines = ['# 数学五校数据质量', '', f"采集日 {payload['as_of']}，论文窗口 {payload['year_from']}–{payload['year_to']}。",
             '', '| 学校 | 项目 | 名录人数 | 核心教职 | 有研究方向 | 匹配论文作者 | 有截止说明 | 有确切日期 | 有资助证据 | 论文样本 / 查询总量 |',
             '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for school, counts in quality['schools'].items():
        works = counts['work_pages']
        total = sum(v['available'] or 0 for v in works)
        unknown = sum(v['available'] is None for v in works)
        received = sum(v['fetched'] for v in works)
        amount = f'{received} / {total}' + (f'，{unknown} 年查询未知' if unknown else '')
        lines.append(f"| {school} | {counts['programs']} | {counts['roster_people']} | {counts['core_faculty']} | "
                     f"{counts['with_research_interests']} | {counts['matched_authors']} | {counts['with_deadline_text']} | "
                     f"{counts['with_exact_deadline']} | {counts['with_funding_evidence']} | {amount} |")
    lines.extend(['', '## 需要复核的项目字段', ''])
    for row in payload['programs']:
        facts = row['facts']
        missing = [label for kind, label in (('preparation','先修要求'),('advisor_selection','选导师方式'),
                                            ('funding','资助'),('tests','考试')) if not facts['evidence'].get(kind)]
        if not any(d['date'] for d in facts['deadlines']):
            missing.insert(0, '明确申请截止日期')
        if missing:
            lines.append(f"- `{row['program_key']}` 待核{'、'.join(missing)}。 [{row['program_name']}]({row['admissions_url']})")
    lines.extend(['', '## 失败或沿用缓存的来源', ''])
    for src in payload['source_checks']:
        if src['state'] in {'unavailable','cache_missing','stale'}:
            lines.append(f"- {src['state']} {src['http_status'] or ''} {src['detail'] or ''} [{src['source_kind']}]({src['source_url']})")
    lines.extend(['', '榜单使用带有来源的论文样本。`openalex_sample` 表示论文查询覆盖尚未完整，MSC 分类来自发布方或专门索引，可用范围以快照中的记录为准。', ''])
    return '\n'.join(lines)
