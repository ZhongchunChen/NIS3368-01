from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from urllib.parse import urlencode

from .sources import digest, document, node_text, person_name


OPENALEX = 'https://api.openalex.org'
FIELDS = 'id,doi,title,publication_year,type,primary_location,primary_topic,authorships,is_retracted'
PILOT_METHOD = 'journal-fractional-v1'
ANNALS_DOI = re.compile(r'10\.4007/annals\.(\d{4})\.(\d+)\.(\d+)\.(\d+)')


def identifier(item):
    return item.rsplit('/', 1)[-1] if item else None


def make_works_url(school, year, page, order='desc'):
    filters = ','.join((f'authorships.institutions.id:{school["openalex"]}', 'primary_topic.field.id:26',
                        f'publication_year:{year}', 'type:article', 'is_retracted:false',
                        'primary_location.source.type:journal'))
    return OPENALEX + '/works?' + urlencode(dict(filter=filters, per_page=100, page=page,
                                                  sort=f'publication_date:{order}', select=FIELDS))


def read_works(fetcher, school, year, pages, headers):
    records = []
    available = None
    page_unavailable = False
    for page_number in range(1, pages + 1):
        url = make_works_url(school, year, page_number)
        response = fetcher.get(url, 'openalex_works', headers=headers)
        if not response:
            page_unavailable = True
            break
        parsed = json.loads(response['body'])
        available = parsed['meta']['count']
        records.extend((item, response['checked_at']) for item in parsed['results'])
        if len(records) >= available or not parsed['results']:
            break
    unique = {item['id']: (item, checked) for item, checked in records}
    if page_unavailable and available is not None and 0 < available - len(unique) <= 100:
        # A reverse page can recover a missing tail. Compare IDs and source totals.
        tail = fetcher.get(make_works_url(school, year, 1, order='asc'), 'openalex_works', headers=headers)
        if tail:
            data = json.loads(tail['body'])
            if data['meta']['count'] == available:
                unique.update((item['id'], (item, tail['checked_at'])) for item in data['results'])
    return list(unique.values()), dict(year=year, available=available, fetched=len(unique),
                                      complete=available is not None and len(unique) == available)


def normalized_work(item, checked_at):
    location = item.get('primary_location') or {}
    journal = location.get('source') or {}
    title = item.get('title') or ''
    if (item.get('type') != 'article' or item.get('is_retracted') or journal.get('type') != 'journal'
            or re.match(r'^(?:correction|errat(?:um|a)|editorial|retraction|addendum|corrigendum)\b', title, re.I)):
        return None
    authors = item.get('authorships') or []
    if not authors or len(authors) >= 100:
        return None
    work_id = identifier(item['id'])
    doi = (item.get('doi') or '').casefold().removeprefix('https://doi.org/') or None
    if doi and not re.fullmatch(r'10\.\d{4,}/[^\s]+', doi):
        doi = None
    return dict(work_key=digest(doi or work_id), doi=doi, openalex_id=work_id,
                publication_year=item['publication_year'], title=title, journal=journal['display_name'],
                author_count=len(authors), observed_at=checked_at)


def msc_from_publisher(fetcher, work, location):
    # Annals publishes a distinct MSC section on its article landing pages.
    if not location or not location.startswith('https://annals.math.princeton.edu/'):
        return []
    page = fetcher.get(location, 'publisher_msc')
    if not page:
        return []
    if work['doi'] not in page['body'].casefold():
        return []
    output = {}
    for tag in document(page).xpath('.//a[@rel="tag"][@href]'):
        version = re.search(r'/([PS])MSC(2000|2010|2020)/', tag.get('href'), re.I)
        code = node_text(tag).upper()
        if version and re.fullmatch(r'\d{2}[A-Z]\d{2}', code):
            output[code] = dict(work_key=work['work_key'], taxonomy='MSC' + version[2], topic_code=code,
                                topic_name=None, primary_topic=version[1].upper() == 'P', source_url=location)
    return list(output.values())


def compute_rankings(works, authorships, topics, coverage):
    work_by_id = {row['work_key']: row for row in works}
    primary = defaultdict(dict)
    for item in topics:
        if item['primary_topic']:
            code = item['topic_code'][:2] if item['taxonomy'].startswith('MSC') else item['topic_code']
            primary[item['work_key']][item['taxonomy'], code] = item['topic_name']
    scores = defaultdict(Fraction)
    papers = defaultdict(set)
    faculty = defaultdict(set)
    labels = {}
    for item in authorships:
        work_id = item['work_key']
        affiliations = item['affiliations']
        if not affiliations:
            continue
        credit = Fraction(1, work_by_id[work_id]['author_count'] * len(affiliations))
        for school, person in item['pilot_matches'].items():
            for (taxonomy, code), topic_name in primary[work_id].items():
                key = school, taxonomy, code
                labels[key] = topic_name or f'MSC {code}'
                scores[key] += credit
                papers[key].add(work_id)
                faculty[key].add(person)
    result = []
    for key in sorted(scores):
        school, taxonomy, code = key
        if taxonomy.startswith('MSC'):
            scope = 'msc_sample'
        else:
            scope = 'openalex_query_complete' if all(p['complete'] for p in coverage[school]) else 'openalex_sample'
        result.append(dict(school_key=school, taxonomy=taxonomy, topic_code=code, topic_name=labels[key],
                           fractional_score=f'{float(scores[key]):.8f}', paper_count=len(papers[key]),
                           matched_faculty=len(faculty[key]), input_scope=scope))
    return result


def collect_works(fetcher, schools, appointments, year_from, year_to, pages):
    secret = os.environ.get('OPENALEX_API_KEY')
    headers = {'Authorization': 'Bearer ' + secret} if secret else {}
    people = defaultdict(set)
    for row in appointments:
        if row['roster_role'] == 'core':
            people[row['school_key'], person_name(row['name'])].add(row['person_key'])
    school_by_id = {s['openalex']: key for key, s in schools.items()}
    coverage = {school: [] for school in schools}
    keys = [(school, year) for school in schools for year in range(year_from, year_to + 1)]
    staged = {}
    candidate_ids = defaultdict(set)
    for school, year in keys:
        records, detail = read_works(fetcher, schools[school], year, pages, headers)
        coverage[school].append(detail)
        for item, checked_at in records:
            work = normalized_work(item, checked_at)
            if work:
                staged.setdefault(work['work_key'], (work, item))
    for work, item in staged.values():
        for author in item['authorships']:
            entry = author.get('author') or {}
            key = identifier(entry.get('id'))
            if not key:
                continue
            name = person_name(entry.get('display_name') or author.get('raw_author_name') or '')
            for institution in author.get('institutions', []):
                school = school_by_id.get(identifier(institution.get('id')))
                if len(people[school, name]) == 1:
                    candidate_ids[school, name].add(key)

    works, authorships, topics = [], [], []
    msc_jobs = []
    for work, item in staged.values():
        byline = []
        for position, author in enumerate(item['authorships'], 1):
            entry = author.get('author') or {}
            author_id = identifier(entry.get('id'))
            name = entry.get('display_name') or author.get('raw_author_name') or ''
            affiliations = sorted({identifier(x['id']) for x in author.get('institutions', []) if x.get('id')})
            matches = {}
            for institute in affiliations:
                school = school_by_id.get(institute)
                match_key = school, person_name(name)
                if school and author_id and candidate_ids[match_key] == {author_id}:
                    matches[school] = next(iter(people[match_key]))
            byline.append(dict(work_key=work['work_key'], byline_position=position, openalex_author_id=author_id,
                               name=name, affiliations=affiliations, pilot_matches=matches))
        if not any(row['pilot_matches'] for row in byline):
            continue
        works.append(work)
        authorships.extend(byline)
        subfield = (item.get('primary_topic') or {}).get('subfield') or {}
        if subfield.get('id'):
            topics.append(dict(work_key=work['work_key'], taxonomy='OpenAlex-subfield',
                               topic_code=identifier(subfield['id']), topic_name=subfield['display_name'],
                               primary_topic=True, source_url='https://openalex.org/' + work['openalex_id']))
        annals = ANNALS_DOI.fullmatch(work['doi'] or '')
        if annals:
            year, volume, issue, number = annals.groups()
            location = f'https://annals.math.princeton.edu/{year}/{volume}-{issue}/p{int(number):02}'
            msc_jobs.append((work, location))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for rows in pool.map(lambda args: msc_from_publisher(fetcher, *args), msc_jobs):
            topics.extend(rows)
    return dict(works=works, authorships=authorships, work_topics=topics,
                rankings=compute_rankings(works, authorships, topics, coverage)), coverage
