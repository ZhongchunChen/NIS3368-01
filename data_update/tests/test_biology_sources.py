"""Offline policy, identity and evidence checks for department profiles."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from biology import ucla
from biology.__main__ import CaltechProfileRedirect, Reader, department_target
from biology.profiles import fetch, tokens


def row(name="Rivera, Alex", title=None):
    return dict(name=name, title=title, current_appointment={"source": "department", "title": title})


def link(name="Alex Rivera", url="/people/alex/"):
    return f'<table><tr><th class="faculty-name"><a href="{url}">{name}</a></th></tr></table>'.encode()


def profile(name="Alex T. Rivera", subject="Molecular, Cell and Developmental Biology"):
    return f"""
        <div class="bio-info"><h3>{name}</h3>
        <div class="titles"><p class="role">
        <strong>Associate Professor</strong>, {subject}, University of California Los Angeles
        </p></div></div>""".encode()


class GraduateProgram(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)

    def test_evidence_is_replayable_and_existing_title_wins(self):
        existing = row("Blair Smith", "Lecturer")
        for online in (True, False):
            candidate = row()
            with patch.object(ucla, "Reader") as client:
                client.return_value.get.side_effect = [link(), profile()]
                ucla.supplement([candidate, existing], self.cache, tokens, online=online)
                if online:
                    self.assertEqual(client.return_value.get.call_count, 2)
                    client.return_value.session.close.assert_called_once()
                else:
                    client.assert_not_called()
            self.assertEqual(candidate["title"], "Associate Professor")
            self.assertEqual(candidate["current_appointment"], {
                "title": "Associate Professor", "source": "https://bioscience.ucla.edu/people/alex/",
            })
            self.assertEqual(existing, row("Blair Smith", "Lecturer"))

    def test_no_ambiguous_offsite_or_mismatched_programs(self):
        for directory, page in (
            (link() + link("Alex M. Rivera", "/people/other/"), None),
            (link(url="//other.example/people/alex/"), None),
            (link(url="/people/alex/?q=more"), None),
            (link("Alexander Rivera"), None),
            (link(), profile(subject="Medicine")),
            (link(), profile(name="Alex Morgan")),
        ):
            with self.subTest(directory=directory), TemporaryDirectory() as tmp, patch.object(ucla, "Reader") as client:
                candidate = row()
                client.return_value.get.side_effect = [directory, page]
                ucla.supplement([candidate], Path(tmp), tokens, online=True)
                self.assertEqual(client.return_value.get.call_count, 2 if page else 1)
                self.assertEqual(candidate, row())

    def test_ambiguous_department_names_and_rate_limit(self):
        with patch.object(ucla, "Reader") as client:
            ucla.supplement([row(), row("Alex M. Rivera")], self.cache, tokens, online=True)
            client.assert_not_called()
            client.return_value.get.side_effect = [link(), ValueError("HTTP 429")]
            for _ in range(2):
                ucla.supplement([row()], self.cache, tokens, online=True)
            self.assertEqual(client.return_value.get.call_count, 2)


class CampusProfiles(TestCase):
    def test_only_department_redirects(self):
        source = "https://www.bbe.caltech.edu/people/example"
        for target in ("//www.cce.caltech.edu/news/example", "https://example.edu/people/example",
                       "https://www.cce.caltech.edu/people/example?x=1", "https://www.cce.caltech.edu/people/..",
                       "//user@www.cce.caltech.edu/people/example", "http://eas.caltech.edu/people/example"):
            with self.assertRaisesRegex(ValueError, "unsafe"):
                department_target(source, target)
        with self.assertRaises(CaltechProfileRedirect) as moved:
            department_target(source, "http://www.hss.caltech.edu/people/example")
        self.assertEqual(moved.exception.target, "https://www.hss.caltech.edu/people/example")
        origin = "https://as.vanderbilt.edu/biological-sciences/bio/"
        self.assertEqual(department_target(origin + "old/", origin + "new/"), origin + "new/")
        with self.assertRaisesRegex(ValueError, "unsafe"):
            department_target(origin + "old/", "/login/")

    def test_separate_site_policy_and_no_replay_on_denial(self):
        url = "https://www.bbe.caltech.edu/people/example"
        target = "https://www.cce.caltech.edu/people/example"
        with TemporaryDirectory() as tmp, patch("biology.profiles.Reader") as factory:
            primary, other = Mock(), Mock()
            primary.get.side_effect = CaltechProfileRedirect(target)
            other.get.side_effect = ValueError("HTTP 403")
            factory.side_effect = [primary, other]
            for _ in range(2):
                fetch("caltech", [dict(official_profile=url, directory_id="id")], Path(tmp))
            self.assertEqual([call.args[0] for call in factory.call_args_list], [url, target])
            other.get.assert_called_once_with(target)
            self.assertFalse((Path(tmp) / "id.html").exists())
            primary.session.close.assert_called_once()
            other.session.close.assert_called_once()

    def test_rate_and_crawl_delay(self):
        with patch.object(Reader, "get", return_value=b"User-agent: *\nRequest-rate: 2/30\nCrawl-delay: 8"):
            reader = Reader("https://biology.washington.edu/")
            self.addCleanup(reader.session.close)
            self.assertEqual(reader.delay, 15)

    @patch("biology.__main__.time.sleep")
    def test_retry_after_stops_the_batch(self, _sleep):
        with patch("requests.Session.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 404
            reader = Reader("https://example.edu/")
            self.addCleanup(reader.session.close)
            response.status_code = 503
            response.headers = {"Retry-After": "1800"}
            with self.assertRaisesRegex(ValueError, "pause"):
                reader.get("https://example.edu/a")
            with self.assertRaisesRegex(ValueError, "site policy"):
                reader.get("https://example.edu/b")
            self.assertEqual(get.call_count, 2)
