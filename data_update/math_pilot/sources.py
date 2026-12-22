from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from lxml import html
from pypdf import PdfReader


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def clean(value):
    return ' '.join(value.split())


def person_name(value):
    value = unicodedata.normalize('NFKD', value.casefold())
    value = ''.join(c for c in value if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[^\W\d_]+', value))


def xpath_class(name):
    return f"contains(concat(' ',normalize-space(@class),' '),' {name} ')"


def node_text(node):
    return clean(' '.join(node.itertext()))


class Fetcher:
    def __init__(self, cache_dir, cache_only=False, cache_hours=24):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_only = cache_only
        self.cache_hours = cache_hours
        self.checks = {}
        self.guard = threading.Lock()
        self.host_locks = defaultdict(threading.Lock)
        self.last_request = {}

    def get(self, url, kind, *, headers=None):
        key = digest(url)
        path = self.cache_dir / (key + '.json')
        try:
            cached = json.loads(path.read_text(encoding='utf-8'))
            if cached.get('http_status') != 200:
                cached = None
        except (OSError, ValueError):
            cached = None
        if cached:
            checked = datetime.fromisoformat(cached['checked_at'])
            age = (datetime.now(timezone.utc) - checked).total_seconds() / 3600
            if self.cache_only or age <= self.cache_hours:
                self.record(url, kind, 'cached', 200, cached['checked_at'])
                return cached
        if self.cache_only:
            self.record(url, kind, 'cache_missing', None, None)
            return None

        host = urlsplit(url).hostname
        request_headers = {'User-Agent': 'JiaoliuMathPilot/0.1 (university application data)'}
        request_headers.update(headers or {})
        if cached and cached.get('etag'):
            request_headers['If-None-Match'] = cached['etag']
        if cached and cached.get('last_modified'):
            request_headers['If-Modified-Since'] = cached['last_modified']
        with self.guard:
            host_lock = self.host_locks[host]
        try:
            with host_lock:
                time.sleep(max(0, 0.5 - (time.monotonic() - self.last_request.get(host, 0))))
                self.last_request[host] = time.monotonic()
                response = requests.get(url, headers=request_headers, timeout=(9, 18))
            read_at = now()
            if response.status_code == 304 and cached:
                cached['checked_at'] = read_at
                self.save(path, cached)
                self.record(url, kind, 'revalidated', 304, read_at)
                return cached
            if response.status_code == 200:
                content_type = response.headers.get('Content-Type', '')
                body = base64.b64encode(response.content).decode() if 'pdf' in content_type else response.text
                item = dict(url=url, final_url=response.url, http_status=200, content_type=content_type,
                            checked_at=read_at, body=body, etag=response.headers.get('ETag'),
                            last_modified=response.headers.get('Last-Modified'))
                self.save(path, item)
                self.record(url, kind, 'read', 200, read_at)
                return item
            status, problem = response.status_code, response.reason
            if 'json' in response.headers.get('Content-Type', ''):
                try:
                    problem = str(response.json().get('message', problem))[:260]
                except ValueError:
                    pass
        except requests.RequestException as error:
            status, problem = None, type(error).__name__
        self.record(url, kind, 'stale' if cached else 'unavailable', status,
                    cached['checked_at'] if cached else None, problem)
        return cached

    @staticmethod
    def save(path, data):
        scratch = path.with_suffix(f'.{threading.get_ident()}.tmp')
        scratch.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        scratch.replace(path)

    def record(self, url, kind, state, status, observed_at, detail=None):
        with self.guard:
            self.checks[digest(url)] = dict(source_key=digest(url), source_url=url, source_kind=kind,
                                          state=state, http_status=status, observed_at=observed_at, detail=detail)


def document(page):
    root = html.fromstring(page['body'])
    for element in root.xpath('//nav|//header|//footer|//script|//style|//noscript|//aside'):
        if element.getparent() is not None:
            element.drop_tree()
    return (root.xpath('//main') or [root])[0]


def page_blocks(page):
    if 'pdf' in page.get('content_type', ''):
        reader = PdfReader(BytesIO(base64.b64decode(page['body'])))
        return [(f'PDF page {i}', clean(p.extract_text() or '')) for i, p in enumerate(reader.pages, 1)]
    scope = ''
    blocks = []
    for item in document(page).xpath('.//h2|.//h3|.//h4|.//p|.//li[not(.//li)]|.//tr|.//dd'):
        text = node_text(item)
        if item.tag in ('h2', 'h3', 'h4'):
            scope = text
        if item.tag == 'tr':
            text = ' | '.join(node_text(cell) for cell in item.xpath('./th|./td'))
        if text:
            blocks.append((scope, text))
    return blocks


MANY = {
    'mit': ('person', './/a[contains(@href,"pid=")]', 'title', 'research'),
    'princeton': ('person-card', f'.//a[{xpath_class("person-card__name")}]', 'person-card__title', None),
    'pacm': ('node--type-person', './/a[contains(@href,"/people/")]', 'field--name-field-home-department', None),
    'berkeley': ('node-openberkeley-person', './/a[.//h2]', 'field-name-field-openberkeley-person-title', 'field-name-field-openberkeley-person-dept'),
    'brown': ('people_item_info', './/h3/a', 'people_item_title', None),
    'brown_math': ('dsf-person-info', f'.//*[{xpath_class("dsf-name")}]/a', 'dsf-position', None),
    'uw_math': ('details', './/h3/a', 'views-field-field-job-title', 'views-field-field-interests'),
    'uw_applied': ('directory-item', f'.//h2[{xpath_class("directory-item__name")}]/a', 'directory-item__title', 'directory-item__tags'),
}


def roster_role(title, mode):
    if re.search(r'\b(?:emerit\w+|retired)\b', title, re.I):
        return 'emeritus'
    if re.search(r'\b(?:visit\w+|postdoc\w*|instructor|lecturer)\b', title, re.I):
        return 'other_appointment'
    if mode == 'pacm' or re.search(r'\b(?:affiliate|adjunct|associated)\b', title, re.I):
        return 'affiliate'
    if re.search(r'\b(?:teaching|practice|research professor|research associate|research scientist)\b', title, re.I):
        return 'other_appointment'
    return 'core' if re.search(r'professor|chair', title, re.I) else 'unknown'


def parse_roster(page, mode):
    container, name_query, title_class, topic_class = MANY[mode]
    for card in document(page).xpath(f'.//*[{xpath_class(container)}]'):
        links = card.xpath(name_query)
        link = links[0] if links else None
        if mode == 'brown_math' and link is None:
            name = clean(' '.join(node_text(x) for x in card.xpath(f'.//*[{xpath_class("dsf-name")}]')))
        elif link is None:
            continue
        elif mode == 'berkeley':
            name = node_text(link.xpath('.//h2')[0])
        else:
            name = node_text(link)
        if mode == 'mit' and ',' in name:
            family, given = map(str.strip, name.split(',', 1))
            name = f'{given} {family}'
        title = clean(' '.join(node_text(e) for e in card.xpath(f'.//*[{xpath_class(title_class)}]')))
        if mode == 'pacm':
            if re.search('emerit', name, re.I):
                title = name.split(',', 1)[-1].strip()
                name = name.split(',', 1)[0]
            else:
                title = 'PACM faculty / affiliate'
        topics = []
        if topic_class:
            for item in card.xpath(f'.//*[{xpath_class(topic_class)}]'):
                parts = item.xpath(f'.//a|.//*[{xpath_class("field-item")}]') or [item]
                topics.extend(node_text(x) for x in parts)
        if name:
            yield dict(name=name, title=title or None, roster_role=roster_role(title, mode),
                       profile_url=urljoin(page['final_url'], link.get('href')) if link is not None else None,
                       source_url=page['url'], observed_at=page['checked_at'],
                       research_interests=sorted({t for t in topics if 2 < len(t) <= 220}))


def research_index(page, known_names):
    names = defaultdict(set)
    content = document(page)
    headers = content.xpath('.//h1')
    heading = node_text(headers[-1]) if headers else ''
    row_query = f'.//h2|.//h3|.//h4|.//li|.//p|.//div[{xpath_class("views-row")}]'
    for element in content.xpath(row_query):
        text = node_text(element)
        if element.tag.startswith('h'):
            key = person_name(text)
            if key in known_names and 2 < len(heading) < 110:
                names[key].add(heading)
            elif key not in {'faculty', 'participating faculty', 'research areas', 'research groups', 'breadcrumb', 'main menu'}:
                heading = text
        elif 2 < len(heading) < 110:
            candidates = [text.split(':', 1)[0], *(node_text(link) for link in element.xpath('.//a'))]
            for candidate in candidates:
                name = person_name(candidate)
                if name in known_names:
                    names[name].add(heading)
    return names


def pdf_research(page, known_names):
    reader = PdfReader(BytesIO(base64.b64decode(page['body'])))
    aliases = defaultdict(set)
    for name in known_names:
        aliases[' '.join(part for part in name.split() if len(part) > 1)].add(name)
    current = None
    notes = defaultdict(list)
    for pdf_page in reader.pages:
        for line in (pdf_page.extract_text() or '').splitlines():
            line = clean(line)
            if not line or line in {'Faculty Research Interests', 'Core Faculty', 'Associated Faculty'}:
                continue
            name = person_name(line)
            shortened = ' '.join(part for part in name.split() if len(part) > 1)
            if name in known_names:
                current = name
            elif len(aliases.get(shortened, ())) == 1:
                current = next(iter(aliases[shortened]))
            elif current:
                notes[current].append(line)
    return {name: [' '.join(' '.join(lines).split()[:20])] for name, lines in notes.items()}


def profile_interests(page):
    topics = []
    content = document(page)
    for node in content.xpath('.//*[contains(@class,"field--name-field-research") or contains(@class,"field--name-field-interests")]'):
        text = node_text(node)
        if 8 <= len(text) <= 220:
            topics.append(text)
    for heading, text in page_blocks(page):
        if re.fullmatch(r'(?:research(?: areas| interests| focus)?|selected research interests)', heading, re.I):
            if 8 <= len(text) <= 220 and text != heading:
                topics.append(text)
    return sorted(set(topics))[:6]


MONTHS = 'January February March April May June July August September October November December'.split()
DATE_RE = re.compile(rf'\b({"|".join(MONTHS)})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(20\d{{2}}))?\b', re.I)
CYCLE_RE = re.compile(r'\b(?:fall|autumn)\s+(20\d{2})\b', re.I)

DEADLINES = {
    'mit': ('admissions', r'fill out the on.line application by', 'final'),
    'princeton': ('cycle', r'(?:eastern standard time|application deadline)', 'final'),
    'pacm': ('admissions', r'the application deadline is', 'final'),
    'berkeley': ('admissions', r'fall 20\d{2} application:\s|the deadline to apply is', 'final'),
    'brown_math': ('admissions', r'applications are due on', 'final'),
    'brown_applied': ('admissions', r'deadline of application is', 'final'),
    'uw_math_phd': ('admissions', r'applications must be complete by', 'final'),
    'uw_math_ms': ('admissions', r'applications due', 'final'),
    'uw_applied_phd': ('admissions', r'^phd\s*\|.*priority deadline', 'priority_final'),
    'uw_applied_ms': ('admissions', r'^ms campus programs\s*\(', 'final'),
    'uw_online': ('admissions', r'^acm ms online program\s*\|', 'cycle_final'),
}

SIGNALS = {
    'funding': r'funding|financial support|tuition|stipend|(?:teaching|research) assistantship|health (?:coverage|insurance)|fellowship',
    'tests': r'\b(?:GRE|TOEFL|IELTS|English language proficiency|English proficiency)\b',
    'preparation': r'prerequisite|abstract algebra|real analysis|advanced calculus|linear algebra|mathematical preparation|proof.oriented',
    'materials': r'letters? of recommendation|statement of (?:purpose|academic purpose)|transcript|writing sample|short video|application fee\b',
    'advisor_selection': r'(?:choos\w+|select\w*|find\w*|found|assign\w*|appoint\w*|designat\w+|identif\w+|settles on|match\w*)\b.{0,65}\b(?:advis[eo]r|supervisor|mentor)s?\b|(?:advis[eo]r|supervisor|mentor)\b.{0,65}\b(?:choose|select|assigned|secur)',
    'qualifying': r'qualifying (?:exam|examination)|general examination|preliminary exam|advance[sd]? to candidacy|oral exam|thesis defense',
    'program_structure': r'program length|first.year|core courses|teaching (?:requirement|duties|experience)|degree requirement|years to complete|course requirements',
    'costs': r'cost per credit|fee.based program|tuition rate|registration fee|course fees|nonresident supplemental tuition',
    'thesis_or_project': r'thesis option|non.thesis|capstone|research project|independent (?:study|research)|master.s thesis',
}


def short_excerpt(text, match):
    if len(text.split()) <= 24:
        return text
    words = text.split()
    position = len(text[:match.start()].split())
    left = max(0, position - 7)
    return ' '.join(words[left:left + 24])


def find_deadlines(program, blocks_by_page, pages):
    label, expr, mode = DEADLINES[program['deadline_rule']]
    if program['deadline_rule'] == 'pacm' and blocks_by_page.get('cycle'):
        label, expr, mode = DEADLINES['princeton']
    if program['deadline_rule'] in {'brown_math', 'brown_applied'}:
        for _, text in blocks_by_page.get('portal', []):
            cells = [v.strip() for v in text.split('|')]
            if len(cells) < 4 or cells[0] != program['name'] or cells[1] != 'Doctoral':
                continue
            if not re.fullmatch(r'\d{2}/\d{2}/20\d{2}', cells[3]):
                continue
            when = datetime.strptime(cells[3], '%m/%d/%Y').date()
            return [dict(kind='final', date=when.isoformat(), month_day=when.strftime('%m-%d'),
                         entry_year=when.year + (when.month >= 8), time='23:59', timezone='America/New_York',
                         source_url=pages['portal']['url'], observed_at=pages['portal']['checked_at'], evidence=text)]
    output = []
    blocks = blocks_by_page.get(label, [])
    year_signals = [int(y) for _, text in blocks for y in CYCLE_RE.findall(text)]
    cycle = max(year_signals, default=None)
    for heading, text in blocks:
        marker = re.search(expr, text, re.I)
        if not marker:
            continue
        dates = list(DATE_RE.finditer(text))
        if mode == 'cycle_final':
            dates = dates[-1:]
        elif mode != 'priority_final':
            dates = dates[:1]
        for index, match in enumerate(dates):
            month, day, year = match.groups()
            month_number = MONTHS.index(month.title()) + 1
            if not year and cycle and program['deadline_rule'] != 'mit':
                year = cycle - (month_number >= 8)
            when = date(int(year), month_number, int(day)).isoformat() if year else None
            kind = 'priority' if mode == 'priority_final' and index == 0 else 'final'
            clock = re.search(r'\b(\d{1,2}:\d{2}\s*(?:[ap]\.?m\.?)?)\s*,?\s*(Pacific Time|Eastern (?:Standard )?Time|EST|PST|ET|PT)\b', text, re.I)
            fact = dict(kind=kind, date=when, month_day=f'{month_number:02}-{int(day):02}', entry_year=cycle,
                        time=clean(clock[1]) if clock else None, timezone=clock[2] if clock else None,
                        source_url=pages[label]['url'], observed_at=pages[label]['checked_at'],
                        evidence=short_excerpt(text, match))
            if not any(f['kind'] == kind and f['month_day'] == fact['month_day'] for f in output):
                output.append(fact)
    reviewed = program.get('reviewed_deadline')
    if reviewed and (date.today() - date.fromisoformat(reviewed['observed_at'])).days < 180:
        checked = {**reviewed, 'kind': 'final', 'month_day': reviewed['date'][5:],
                   'evidence': 'Date checked against the graduate school application listing', 'method': 'manual_official_review'}
        if not output or len(output) == 1 and output[0]['date'] == reviewed['date'] and not output[0]['time']:
            return [checked]
    return output


FUNDING_YEARS_RE = re.compile(r'\b((?:one|two|three|four|five|six|seven)|[1-7])[- ]years?\b', re.I)
AMOUNT_RE = re.compile(r'\$([\d,]+(?:\.\d{2})?)\s*(?:per|/)\s*(month|year)\b', re.I)
YEAR_NUMBER = {name: value for value, name in enumerate('one two three four five six seven'.split(), 1)}


def funding_applies(heading, text, is_phd):
    doctoral = r'\b(?:Ph\.?D\.?|doctoral|doctorate)\b'
    masters = r"\b(?:master(?:'s| of science)|M\.?S\.? (?:program|students))\b"
    heading_phd = re.search(doctoral, heading, re.I)
    heading_ms = re.search(masters, heading, re.I)
    if bool(heading_phd) != bool(heading_ms):
        return bool(heading_phd) == is_phd
    phd = re.search(doctoral, text, re.I)
    ms = re.search(masters, text, re.I)
    return bool(phd) == bool(ms) or bool(phd) == is_phd


def funding_facts(blocks_by_page, pages, is_phd):
    output = []
    for label, blocks in blocks_by_page.items():
        if (label in {'portal', 'masters_scope'} or label.startswith('handbook_') or not is_phd and label.startswith('phd_')
                or is_phd and label.startswith('ms_')):
            continue
        for heading, text in blocks:
            if not re.search(SIGNALS['funding'], heading + ' ' + text, re.I):
                continue
            if not funding_applies(heading, text, is_phd):
                continue
            years = FUNDING_YEARS_RE.search(text)
            terms = None
            if years:
                span = text[max(0, years.start() - 105):years.end() + 110]
                if re.search(r'guarantee|pledges?|commit(?:ment)? to financial support|full financial support|full funding', span, re.I):
                    terms = 'conditional_guarantee'
                elif re.search(r'limited to|maximum|up to', span, re.I):
                    terms = 'maximum_duration'
            payments = [dict(currency='USD', amount=m[1].replace(',', ''), unit=m[2].lower())
                        for m in AMOUNT_RE.finditer(text)]
            if terms or payments:
                duration = years[1].lower() if terms else None
                number = (int(duration) if duration.isdigit() else YEAR_NUMBER[duration]) if duration else None
                record = dict(kind=terms, years=number, payments=payments, heading=heading[:180],
                              evidence=short_excerpt(text, years if terms else AMOUNT_RE.search(text)),
                              source_url=pages[label]['url'], observed_at=pages[label]['checked_at'])
                if record not in output:
                    output.append(record)
    return output[:12]


def program_facts(program, pages, blocks_by_page=None):
    blocks_by_page = blocks_by_page if blocks_by_page is not None else {label: page_blocks(page) for label, page in pages.items()}
    if program.get('delivery') == 'online':
        blocks_by_page = {label: blocks for label, blocks in blocks_by_page.items() if label != 'funding_campus'}
    is_phd = program['degree'].startswith('PhD')
    facts = defaultdict(list)
    for label, blocks in blocks_by_page.items():
        if label in {'portal', 'masters_scope'}:
            continue
        if label.startswith('phd_') and not is_phd:
            continue
        if label.startswith('ms_') and is_phd:
            continue
        for heading, text in blocks:
            for kind, expr in SIGNALS.items():
                match = re.search(expr, text, re.I)
                if not match or len(facts.get(kind, [])) >= 6 or len(text.split()) < 6:
                    continue
                if kind == 'funding' and (label.startswith('handbook_') or re.search(r'\btravel|reimburse', heading, re.I)
                                          or not funding_applies(heading, text, is_phd)):
                    continue
                if kind == 'advisor_selection' and label in {'funding', 'funding_campus'}:
                    continue
                # Mixed degree admissions pages keep the passage's published scope.
                quote = short_excerpt(text, match)
                if not any(item['evidence'] == quote for item in facts[kind]):
                    facts[kind].append(dict(source_url=pages[label]['url'], observed_at=pages[label]['checked_at'],
                                            heading=heading[:180], evidence=quote, scope=label))
    for item in program.get('reviewed_evidence', []):
        if item['scope'] not in pages and (date.today() - date.fromisoformat(item['observed_at'])).days < 180:
            facts[item['kind']].append({key: val for key, val in item.items() if key != 'kind'} | {'method': 'manual_official_review'})
    return dict(deadlines=find_deadlines(program, blocks_by_page, pages),
                funding=funding_facts(blocks_by_page, pages, is_phd), evidence=dict(facts))
