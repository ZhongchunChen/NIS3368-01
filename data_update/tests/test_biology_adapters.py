import unittest
from unittest.mock import patch
import requests
from cs30.net import soup
from biology.__main__ import Reader
from biology.records import statement,same_person
from biology.stanford import supplement
from biology.directory_index import extract


class AdapterTests(unittest.TestCase):
    @patch("biology.__main__.time.sleep")
    def test_reconnect_bounded_without_bypassing_denials(self, sleep):
        with patch("requests.Session.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 404
            get.side_effect = [requests.exceptions.SSLError("EOF"), get.return_value]
            reader = Reader("https://example.edu")
            self.assertEqual(get.call_count, 2)
            get.reset_mock(side_effect=True)
            response.status_code = 502
            response.headers = {}
            with self.assertRaisesRegex(ValueError, "502"):
                reader.get("https://example.edu/directory")
            self.assertEqual(get.call_count, 3)
            get.reset_mock()
            response.status_code = 429
            with self.assertRaisesRegex(ValueError, "429"):
                reader.get("https://example.edu/directory")
            with self.assertRaisesRegex(ValueError, "site policy"):
                reader.get("https://example.edu/directory")
            self.assertEqual(get.call_count, 1)

    def test_nickname(self):
        self.assertTrue(same_person("A Person","A (B) Person"))
        self.assertFalse(same_person("A Person","A (B) Other"))
        self.assertFalse(same_person("A Person","A S Person"))

    def test_long(self):
        row={"research_statements":[]}
        value="Sample text "*195+"last word."
        statement(row,value,"https://example.org/")
        self.assertEqual(value," ".join(x["quote"] for x in row["research_statements"]))
        self.assertTrue(all(len(x["quote"])<=512 for x in row["research_statements"]))

    def test_wrong_person(self):
        row={"name":"A Person","external_profile":"https://profiles.stanford.edu/123"}
        self.assertEqual([],supplement(row,lambda url:soup(b"<h1>Other Person</h1>")))
        self.assertEqual(row["supplement_status"],"identity_review")

    def test_citations(self):
        row={"name":"A Person","external_profile":"https://profiles.stanford.edu/123",
             "id":"1","publication_summary":{}}
        article=b"""<li class="publication"><cite><span class="title"><span>Example</span>
            <i>Science</i></span><span class="year">2024</span></cite>
            <a href="https://doi.org/10.1234/ABC">DOI</a>
            <a href="https://www.ncbi.nlm.nih.gov/pubmed/456">PMID</a>
            <p class="abstract">Do not store</p></li>"""
        page=soup(b'<h1>A Person</h1><ul id="allPublicationsContent">'+article*2+b'</ul>')
        items=supplement(row,lambda url:page)
        self.assertEqual(len(items),1)
        self.assertEqual((items[0]["work_id"],items[0]["doi"]),("pmid:456","10.1234/abc"))
        self.assertNotIn("Do not store",str(items))

    def test_redirect(self):
        with patch("requests.Session.get") as get:
            get.return_value.__enter__.return_value.status_code=404
            r=Reader("https://profiles.stanford.edu/")
            r.delay=0
            resp=get.return_value.__enter__.return_value
            resp.status_code=302
            resp.headers={"Location":"https://other.example/test"}
            with self.assertRaises(ValueError):r.get("https://profiles.stanford.edu/1")
            self.assertEqual(get.call_count,2)

    def test_duke(self):
        page=b"""<div class="grid__content"><a href="https://scholars.duke.edu/person/p">A Person</a>
            <div class="h6"></div><div class="h6">Professor</div></div>"""
        self.assertEqual(extract("duke","https://biology.duke.edu/people/faculty",page)[0]["listing_detail"],"Professor")
