import unittest

from data_update.math_pilot.bibliography import compute_rankings, msc_from_publisher
from data_update.math_pilot.pipeline import check, snapshot_id
from data_update.math_pilot.sources import find_deadlines, funding_facts, parse_roster, program_facts


OBSERVED = '2026-12-22T07:00:00+00:00'


class MathPilotTest(unittest.TestCase):
    def test_brown_central_deadline_keeps_applied_and_pure_distinct(self):
        program = {'name': 'Mathematics', 'deadline_rule': 'brown_math'}
        portal = [('Applications', 'Applied Mathematics | Doctoral | 09/08/2026 | 12/09/2026'),
                  ('Applications', 'Mathematics | Doctoral | 09/08/2026 | 01/01/2027')]
        facts = find_deadlines(program, {'portal': portal}, {'portal': {'url': 'https://example.org', 'checked_at': OBSERVED}})
        self.assertEqual([(r['date'], r['time'], r['entry_year']) for r in facts], [('2027-01-01', '23:59', 2027)])

    def test_uw_applied_phd_has_two_deadlines(self):
        program = {'name': 'Applied Mathematics', 'deadline_rule': 'uw_applied_phd'}
        admissions = [('Autumn 2027', 'PhD | Priority Deadline: December 1, 2026 Final Deadline: January 12, 2027')]
        rows = find_deadlines(program, {'admissions': admissions}, {'admissions': {'url': 'https://example.org', 'checked_at': OBSERVED}})
        self.assertEqual([(r['kind'], r['date']) for r in rows], [('priority','2026-12-01'),('final','2027-01-12')])

    def test_mit_roster_preserves_research_and_separates_emeritus(self):
        page = dict(url='https://math.mit.edu/directory/faculty/', final_url='https://math.mit.edu/directory/faculty/',
                    checked_at=OBSERVED, body='<main><div class="person"><a href="/directory/profile.html?pid=1">Example, Alice</a>'
                    '<div class="title">Professor Emerita</div><div class="research"><a>Analysis</a></div></div></main>')
        [record] = parse_roster(page, 'mit')
        self.assertEqual((record['name'], record['roster_role'], record['research_interests']), ('Alice Example', 'emeritus', ['Analysis']))

    def test_brown_roster_keeps_name_when_profile_link_is_absent(self):
        page = dict(url='https://mathematics.brown.edu/dsf_people', final_url='https://mathematics.brown.edu/dsf_people',
                    checked_at=OBSERVED, body='<main><div class="dsf-person-info"><div class="dsf-name">Alice Example</div>'
                    '<p class="dsf-position">Assistant Professor</p></div></main>')
        [record] = parse_roster(page, 'brown_math')
        self.assertEqual((record['name'], record['roster_role'], record['profile_url']), ('Alice Example', 'core', None))

    def test_funding_keeps_maximum_separate_from_guarantee(self):
        blocks = [('Funding', 'Financial support for doctoral studies is limited to five years after admission.')]
        [record] = funding_facts({'phd_degree': blocks}, {'phd_degree': {'url': 'https://example.org', 'checked_at': OBSERVED}}, True)
        self.assertEqual((record['kind'], record['years']), ('maximum_duration', 5))

    def test_online_ms_uses_program_financial_aid_instead_of_campus_funding(self):
        program = {'degree': 'MS', 'delivery': 'online', 'deadline_rule': 'uw_online'}
        blocks = {'funding_campus': [('Doctoral Program', 'We commit to financial support for five years after admission.')],
                  'specific': [('Financial Aid', 'Online students may apply for a limited set of sources of financial support.')]}
        pages = {label: {'url': f'https://example.org/{label}', 'checked_at': OBSERVED} for label in blocks}
        facts = program_facts(program, pages, blocks)
        self.assertEqual([v['scope'] for v in facts['evidence']['funding']], ['specific'])
        self.assertEqual(facts['funding'], [])

    def test_annals_msc_retains_publisher_version_and_primary_status(self):
        class StubFetcher:
            def get(self, url, kind):
                return {'body': '<main><p>10.4007/annals.2021.194.1.3</p>'
                                '<a rel="tag" href="/articles/PMSC2000/60g60">60G60</a>'
                                '<a rel="tag" href="/articles/SMSC2000/60h10">60H10</a></main>'}

        work = {'work_key': 'work', 'doi': '10.4007/annals.2021.194.1.3'}
        tags = msc_from_publisher(StubFetcher(), work, 'https://annals.math.princeton.edu/2021/194-1/p03')
        self.assertEqual([(v['taxonomy'], v['topic_code'], v['primary_topic']) for v in tags],
                         [('MSC2000', '60G60', True), ('MSC2000', '60H10', False)])

    def test_rank_uses_full_byline_and_all_affiliations(self):
        rows = [dict(work_key='w', affiliations=['I1', 'I2'], pilot_matches={'mit': 'a'}),
                dict(work_key='w', affiliations=['I1'], pilot_matches={'mit': 'b'})]
        topics = [dict(work_key='w', primary_topic=True, taxonomy='OpenAlex-subfield', topic_code='2602', topic_name='Algebra')]
        [rank] = compute_rankings([dict(work_key='w', author_count=4)], rows, topics, {'mit': [{'complete': False}]})
        self.assertEqual((rank['fractional_score'], rank['paper_count'], rank['matched_faculty'], rank['input_scope']),
                         ('0.37500000', 1, 2, 'openalex_sample'))

    def test_tampered_snapshot_is_rejected(self):
        snapshot = {'as_of': '2026-12-22'}
        snapshot['snapshot_id'] = snapshot_id(snapshot)
        snapshot['as_of'] = '2026-12-23'
        with self.assertRaisesRegex(ValueError, 'checksum'):
            check(snapshot)


if __name__ == '__main__':
    unittest.main()
