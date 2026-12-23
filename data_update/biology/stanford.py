"""Stanford Profiles supplement: public metadata only, never abstracts or contact details."""
import hashlib
import re
from urllib.parse import unquote, urlsplit

from cs30.net import txt, weburl
from .records import laboratory, same_person, statement


def publication_rows(row, page, source):
    works = {}
    for item in page.select("#allPublicationsContent li.publication"):
        cite = item.select_one("cite")
        if not cite:
            continue
        title = txt(cite.select_one(".title > span, .title > a"))
        if not title:
            continue
        venue = txt(cite.select_one(".title > i")) or None
        stamp = txt(cite.select_one(".year"))
        year = int(stamp) if re.fullmatch(r"(19|20)\d{2}", stamp) else None
        pmid = doi = None
        for a in item.select("a[href]"):
            if a.find_parent(class_="abstract"):
                continue
            url = weburl(source, a["href"])
            if not url:
                continue
            parsed = urlsplit(url)
            if parsed.hostname in {"www.ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov"}:
                m = re.fullmatch(r"/(?:pubmed/)?(\d{1,10})/?", parsed.path)
                if m:
                    pmid = m[1]
            if parsed.hostname in {"doi.org", "dx.doi.org"}:
                path = unquote(parsed.path[1:]).lower()
                if re.fullmatch(r"10\.\d{4,9}/\S+", path):
                    doi = path
        local = hashlib.sha256(str((row["id"], title, year, venue)).encode()).hexdigest()[:24]
        wid = "pmid:" + pmid if pmid else "doi:" + doi if doi else "local:" + local
        works[wid] = dict(faculty_id=row["id"], work_id=wid, title=title, year=year, venue=venue,
                          pmid=pmid, doi=doi, source=source, attribution="listed_on_official_profile",
                          url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else
                              f"https://doi.org/{doi}" if doi else None,
                          sections=["Stanford Profiles"], citation=txt(cite))
    return list(works.values())


def supplement(row, read):
    url = row.get("external_profile")
    if not url or not re.fullmatch(r"https://profiles\.stanford\.edu/[\w-][\w.-]*/?", url):
        row["supplement_status"] = "no_link"
        return []
    page = read(url)
    heading = txt(page.select_one(".nameAndTitle h1, h1"))
    if not same_person(row["name"], heading):
        row["supplement_status"] = "identity_review"
        return []
    row["supplement_status"] = "read"
    for a in page.select("#linksContent a[href]"):
        if re.search(r"\blab(?:oratory)?\b", txt(a), re.I):
            laboratory(row, a["href"], url)
    for tag in page.select("#currentResearchAndScholarlyInterestsContent > p"):
        statement(row, txt(tag), url)
    for field, node in (("education", "professionalEducationContent"), ("awards", "honorsAndAwardsContent")):
        entries = [{"value": txt(el), "source": url}
                   for el in page.select(f"#{node} li .description") if txt(el)]
        if entries:
            row[field] = entries
    for a in page.select(".orcid a[href], #linksContent a[href]"):
        if re.fullmatch(r"https://orcid\.org/\d{4}-\d{4}-\d{4}-\d{3}[\dX]/?", a["href"]):
            row["identifier_candidates"] = [{"url": a["href"], "source": url}]
            break
    papers = publication_rows(row, page, url)
    row["publication_summary"].update(listed_count=len(papers) or None, source=url)
    return papers
