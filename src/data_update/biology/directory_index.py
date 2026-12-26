"""Public directory index only. Run from data_update with python -m biology.directory_index."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urljoin
from bs4 import BeautifulSoup

# Card, name within card, individual link, accepted path fragment.
RULES = {
    'harvard': ('.profile','h3','a[href*="/directory/"]','/directory/'),
    'caltech': ('.person-teaser','.person-teaser__link','.person-teaser__link','/people/'),
    'berkeley': ('p a[href^="/faculty/"]',None,None,'/faculty/'),
    'cornell': ('.card-content','.card-title','a[href*="/people/"]','/people/'),
    'illinois': ('article.profile-card','[class*="dircore-display-name"]','a.profile-card__link','/directory/profile/'),
    'ucla': ('a.ucla-card__name-link',None,None,'/faculty-member/'),
    'rockefeller': ('.ru-teaser','h3','a[href*="/heads-of-laboratories/"]','/heads-of-laboratories/'),
    'unc': ('.row','.col-sm-10 p span','a[href*="/faculty-profile/"]','/faculty-profile/'),
    'utsw': ('.card__content','.card__title','.card__title a','/profile/'),
    'yale': ('.reference-card','h3','h3 a','/profile/'),
    'duke': ('.grid__content','a[href*="scholars.duke.edu/person/"]','a[href*="scholars.duke.edu/person/"]','/person/'),
    'uw': ('.directory-item','h2','h2 a','/people/'),
    'wustl': ('a.faculty-card-container','h3',None,'/people/'),
    'vanderbilt': ('a[href*="/biological-sciences/bio/"]',None,None,'/biological-sciences/bio/'),
    'bcm': ('div.p-20','div.text-blue-deep','a[href^="/people-search/"]','/people-search/'),
    'cmu': ('.js-list div','h2','a.btn.ghost','/bio/people/faculty/'),
}
# Keep directory candidates separate. Source-specific selectors must stay inside one card.
TITLES = {
    "unc": "em", "caltech": ".person-teaser__job-title",
    "illinois": ".profile-card__info .field__item", "yale": ".reference-card__subheading",
    "duke": ".h6", "rockefeller": ".ru-teaser__teaser-text p",
    "bcm": ".text-gray-darker", "wustl": ".dept",
}
SUMMARIES = {
    "harvard": ".content p", "ucla": ".ucla-card__description",
    "utsw": "p:not(.card__title)", "rockefeller": "h4",
}


def field(node):
    if not node:
        return None
    value = " ".join(node.get_text(" ", strip=True).split())
    if not value or "@" in value or re.search(r"(?:\d[ .()-]*){9}", value):
        return None
    return value


def card_details(k, el, url):
    title = field(el.select_one(TITLES[k])) if k in TITLES else None
    if k == "duke":
        title = next((field(x) for x in el.select(".h6") if field(x)), None)
    summary = field(el.select_one(SUMMARIES[k])) if k in SUMMARIES else None
    if k == "ucla":
        parent = el.find_parent("article")
        summary = field(parent.select_one(SUMMARIES[k])) if parent else None
    if k == "berkeley":
        parent = el.find_parent("p")
        if parent and len(parent.select("a[href]")) == 1:
            title = field(parent.select_one("br + strong"))
            if parent.find("br"):
                tail = parent.find_all("br")[-1]
                text = " ".join(str(v).strip() for v in tail.next_siblings if v.name is None).strip()
                if len(text)>8 and "@" not in text:
                    summary = text
    if k == "cmu":
        summary = next((field(p) for p in el.select("p") if (field(p) or "").startswith("Research Areas:")), None)
    if k == "cornell":
        title = (field(el.select_one(".card-title")) or "").partition(",")[2].strip() or None
    lab = None
    for a in el.select("a[href]"):
        if re.search(r"\blab(?:oratory)?\b",field(a) or "",re.I):
            dest = urlsplit(urljoin(url, a["href"]))
            if dest.scheme == "https" and dest.hostname and not dest.username and not dest.password:
                lab = dest._replace(query="",fragment="").geturl()
                break
    return title,summary,lab


def extract(k, url, data):
    soup=BeautifulSoup(data,'lxml',from_encoding='utf-8')
    card, name_sel, link_sel, part=RULES[k]
    items={}
    domain='.'.join(urlsplit(url).hostname.split('.')[-2:])
    for el in soup.select(card):
        name_el=el.select_one(name_sel) if name_sel else el
        a=el.select_one(link_sel) if link_sel else el
        if not name_el or not a or not a.get('href'): continue
        name=' '.join(name_el.get_text(' ',strip=True).replace(chr(8203),'').split())
        if k=='cornell': name=name.split(',')[0]
        if not 3<len(name)<100 or '@' in name or len(name.split())<2:continue
        addr=urlsplit(urljoin(url,a['href']))
        if addr.scheme!='https' or not addr.hostname or addr.username or addr.password:continue
        if not (addr.hostname==domain or addr.hostname.endswith('.'+domain)) or part not in addr.path:continue
        if k=='berkeley' and len(addr.path.strip('/').split('/')) != 3:continue
        link=addr._replace(query='',fragment='').geturl()
        if k=='harvard': topics=[x.get_text(' ',strip=True) for x in el.select('.profile__tooltip')]
        elif k=='uw': topics=[x.get_text(' ',strip=True) for x in el.parent.select('a.tags__link[href*="/fields/"]')]
        else: topics=[]
        detail,summary,lab = card_details(k,el,url)
        if detail and (detail == name or len(detail)>250):
            detail = None
        items[link.rstrip('/')]={'school_key':k,'name':name,'official_profile':link,'source':url,
           'directory_id':k+'-bio-dir-'+hashlib.sha256(link.rstrip('/').encode()).hexdigest()[:16],
           'listing_detail':detail or None,'directory_tags':topics,'status':'directory_only'}
        if summary:
            items[link.rstrip('/')]["directory_summary"] = summary
        if lab:
            items[link.rstrip('/')]["lab_url"] = lab
    return list(items.values())

def run(out, read, *, resume=False):
    if __package__ == "biology":
        from cs30.net import atomic, writejson
    else:
        from ..cs30.net import atomic, writejson

    report = out / "report.json"
    if resume:
        results = json.loads(report.read_text(encoding="utf-8"))
        if set(results) != set(RULES):
            raise ValueError("Unexpected biology directory report")
    else:
        out.mkdir(parents=True, exist_ok=False)
        results = {}
    urls=json.loads(Path(__file__).with_name('urls.json').read_text(encoding='utf-8-sig'))
    for k in RULES:
        if resume and type(results[k]) is int and results[k] > 0:
            continue
        try:
            rows=extract(k,urls[k],read(k,urls[k]))
            if not rows: raise ValueError('no matching cards')
            data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
            atomic(out / (k + ".jsonl"), data.encode("utf-8"))
            results[k]=len(rows)
        except Exception as exc:
            results[k]={'error':str(exc)[:160]}
        print(k,results[k],flush=True)
    writejson(report, results)

if __name__=='__main__':
    import argparse
    from .__main__ import Reader
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", type=Path)
    args = parser.parse_args()
    def fetch(k,url):
        reader=Reader(url)
        try: return reader.get(url)
        finally: reader.session.close()
    from .__main__ import output_root
    location = args.resume or output_root() / datetime.now(timezone.utc).strftime("directory-%Y%m%dT%H%M%SZ")
    print(location)
    run(location, fetch, resume=args.resume is not None)
