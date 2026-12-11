from .net import weburl


def urls_for(person):
    """Keyed by URL to avoid reading a professor's home page several times."""
    out = {}

    def add(url, kind):
        if url and (key := weburl(url)):
            out.setdefault(key, set()).add(kind)

    add(person.get("official_profile"), "profile")
    add(person.get("personal_homepage"), "profile")
    for c in person.get("page_checks", []):
        if c.get("read") and c.get("kind") in ("faculty_profile", "personal_homepage"):
            add(c.get("final") or c.get("url"), "profile")
    appointment = person.get("current_appointment", {})
    if appointment.get("method") != "department_directory":
        add(appointment.get("source"), "appointment")
    admissions = person["admissions"]
    for xs in ("verified_notices", "dated_evidence_for_review", "visitor_evidence_for_review"):
        for v in admissions.get(xs, []):
            add(v.get("source"), "recruitment")
    for name in ("contact", "summer_or_visiting"):
        if admissions.get(name):
            add(admissions[name].get("source"), "recruitment")
    for k, u in person["group"].get("links", {}).items():
        if k in ("join", "joining", "prospective", "openings", "recruit", "positions", "opportunities"):
            add(u, "recruitment")
    return out
