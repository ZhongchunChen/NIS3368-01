"""Independent subject collections. Keep the CS release, ranks and history untouched."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import (
    citation_sources,
    directories,
    ee_collections,
    ee_sources,
    engine,
    first_party,
    identity,
    link_review,
    photos,
    publications,
)
from .net import Client, writejson


def sources(path):
    specs = json.loads(Path(path).read_bytes())
    all_schools = json.loads((engine.CODE / "school_sources.json").read_bytes())
    if not specs or set(specs) - all_schools.keys():
        raise ValueError("Unknown or empty set of schools")
    schools = {
        k: {**all_schools[k], "additional_domains": s.get("additional_domains", [])}
        for k, s in specs.items()
    }
    for k, spec in specs.items():
        for u in spec["urls"] + [
            a["url"] for a in spec.get("groups", []) + spec.get("programs", [])
        ]:
            if not u.startswith("https://") or not ee_sources.own_domain(u, schools[k]):
                raise ValueError("Expected an official campus directory for " + k)
    return specs, schools


def scan(specs, schools, client, workers, day):
    rosters, pages = ee_sources.collect(schools, specs, client, workers)
    extra, logs = ee_collections.collect(
        {k: v.get("programs", []) for k, v in specs.items()}, schools, client, workers
    )
    for k in schools:
        rosters[k].extend(extra[k])
        pages[k].extend(logs[k])
    missing = [k for k in schools if not rosters[k]]
    if missing and isinstance(client, Client):
        retry_urls = [
            u
            for k in missing
            for u in specs[k]["urls"]
            + [a["url"] for a in specs[k].get("groups", []) + specs[k].get("programs", [])]
        ]
        client.clear_errors(retry_urls)
        sub_schools = {k: schools[k] for k in missing}
        sub_specs = {k: specs[k] for k in missing}
        rec_rosters, rec_pages = ee_sources.collect(sub_schools, sub_specs, client, 1)
        rec_extra, rec_logs = ee_collections.collect(
            {k: v.get("programs", []) for k, v in sub_specs.items()},
            sub_schools,
            client,
            1,
        )
        for k in missing:
            rosters[k] = rec_rosters[k] + rec_extra[k]
            pages[k].extend(rec_pages[k])
            pages[k].extend(rec_logs[k])
        missing = [k for k in schools if not rosters[k]]
    writejson(
        client.path.parent / "source_rosters.json", {"rosters": rosters, "pages": pages}
    )
    if not any(rosters.values()):
        raise RuntimeError("No official directories parsed")
    print("EE/ECE directory cards", {k: len(v) for k, v in rosters.items()}, flush=True)
    if missing:
        raise RuntimeError(
            "Missing microelectronics directory cards: " + ", ".join(sorted(missing))
        )
    # Register entries must never create or qualify a faculty appointment.
    pp, _events, review, linked, _metrics = engine.scan(
        schools,
        {k: {} for k in schools},
        rosters,
        pages,
        {},
        {k: {"seen": {}, "decisions": {}} for k in schools},
        client,
        workers,
        day,
    )
    print("Appointment checks", {k: len(v) for k, v in pp.items()}, flush=True)
    links = link_review.apply(pp, schools, client, workers)
    return {
        "people": pp,
        "rosters": rosters,
        "pages": pages,
        "review": review,
        "linked": linked,
        "links": links,
    }


def bibliography(state, schools, client, day):
    pp = state["people"]
    refs, err = directories.csrankings(schools, client)
    register = identity.bind_register(pp, refs)
    works, meta, error = engine.update_papers(
        pp,
        {k: {} for k in pp},
        state["linked"],
        client.path,
        day,
        [],
        state["review"],
        {k: Counter() for k in pp},
    )
    client.current_dblp_md5 = meta.get("md5") if not error else None
    print("DBLP", sum(map(len, works.values())), error, flush=True)
    return {
        "works": works,
        "diagnostics": {
            "dblp": meta,
            "error": error,
            "registration": register,
            "register_error": err,
        },
        "refs": refs,
    }


def academic(state, bib, client, day):
    pp = state["people"]
    rosters = state["rosters"]
    refs = bib["refs"]
    db = bib["works"]
    stats = citation_sources.refresh(
        pp, refs, rosters, client, day, providers=("openalex",), works=db
    )
    rows = {i: p for g in pp.values() for i, p in g.items()}
    ids = citation_sources.collect_ids(pp, refs, rosters, client)
    from .attribution import expanded_search

    stats["expanded_authors"] = expanded_search(rows, ids, client, day)
    print("Authors", stats, flush=True)
    oa, work_stats = publications.openalex_works(rows, client, day)
    print("OpenAlex works", work_stats, flush=True)
    return oa, {"authors": stats, "works": work_stats}


def collect_data(specs, schools, client, day, workers, *, profiles_only=False):
    from . import lab_pages, micro_merge, micro_recovery, microelectronics

    state = scan(specs, schools, client, workers, day)
    details = {"day": day, "profiles_only": profiles_only, "run": client.run}
    pp = state["people"]
    rows = micro_merge.roster(pp)
    details["portraits"] = photos.verify_images(pp, client, workers)
    details["links"] = lab_pages.prepare(pp, schools, client, workers)
    lab, details["lab"] = lab_pages.crawl(pp, client, day, workers)
    details["held_labs"] = lab_pages.filter_history(pp, client)
    blank = {k: [] for k in pp}
    pre = microelectronics.classify(state, blank, client, schools)
    if profiles_only:
        works = blank
        bib = {"works": blank}
    else:
        home_links = {}
        home, details["personal"] = first_party.collect(
            pp, client, day, workers, linked=home_links
        )
        bib = bibliography(state, schools, client, day)
        oa, stats = academic(state, bib, client, day)
        details.update(dblp=bib["diagnostics"], openalex=stats)
        ids = citation_sources.collect_ids(pp, bib["refs"], state["rosters"], client)
        s2, details["extra_indices"] = micro_recovery.backup_indices(
            pp, bib, state["rosters"], client, day
        )
        extra = micro_merge.additional(rows, ids, client, day, pre, bib, home, lab, oa)
        details["secondary"] = extra["report"]
        links = micro_merge.doi_join(rows, home_links, client, day, [home, lab], bib)
        details["doi"] = links["report"]
        oa, details["extra_authors"] = micro_recovery.augment(pp, oa, ids, client, day)
        more, details["deep"] = lab_pages.refine_sites(
            pp, schools, client, day, workers, set(rows)
        )
        details["held_labs"] += lab_pages.filter_history(pp, client)
        complete = not any(
            check.get(k)
            for check in (
                stats["works"]["check"],
                details["extra_authors"].get("work_batches", {}).get("check", {}),
            )
            for k in (
                "incomplete_batches",
                "failed_pages",
                "http_429",
                "free_budget_guard",
            )
        )
        providers = [
            home,
            lab,
            more,
            s2,
            extra["registry"],
            extra["crossref"],
            links["works"],
        ]
        works, details["sources"] = micro_merge.merge(
            state, bib, oa, ids, client, day, providers, complete
        )
        preliminary, _ = microelectronics.resolve_labels(state, works, pre)
        fill, details["tail"] = micro_recovery.fill_tail(
            pp, works, preliminary, client, day, ids
        )
        if fill:
            works, details["sources"]["merge"] = publications.unify(
                pp, bib["works"], [oa, *providers, fill]
            )
    for p in rows.values():
        p["refresh"].pop("lab_doi_links", None)
    microelectronics.site_hints(pp, client)
    decisions, details["aliases"] = microelectronics.resolve_labels(state, works, pre)
    writejson(client.path.parent / "final_state.json", state)
    writejson(client.path.parent / "final_works.json", works)
    writejson(client.path.parent / "final_details.json", details)
    return state, works, details, bib, decisions


def interrupted_run(output):
    """Identify a single interrupted full crawl without touching any published output."""
    cache = output / "work" / "web" / "http.sqlite"
    if (not cache.is_file() or cache.resolve() != cache.absolute()
            or (output / "微电子导师库").exists() or (output / "微电子导师库").is_symlink()):
        raise ValueError("Expected an interrupted microelectronics cache without an export")
    db = sqlite3.connect(cache.as_uri() + "?mode=ro", uri=True)
    try:
        runs = db.execute("SELECT run, MIN(checked_at) FROM pages GROUP BY run LIMIT 2").fetchall()
        if len(runs) != 1 or not re.fullmatch(r"micro-[a-f0-9]{32}", runs[0][0] or ""):
            raise ValueError("Expected a single microelectronics run")
        if not 0 <= time.time() - runs[0][1] <= 86400:
            raise ValueError("Start a fresh collection for cached observations older than one day")
        paused = {urlsplit(key.partition(" POST ")[0]).netloc
                  for (key,) in db.execute("SELECT key FROM pages WHERE code=429")}
        return runs[0][0], paused
    finally:
        db.close()


def run(s, output, source_file, baseline=None, profiles_only=False, *, resume=False):
    from uuid import uuid4

    from .micro_archive import archive
    from .micro_export import publish

    specs, schools = sources(source_file)
    output = output.expanduser().absolute()
    if resume:
        if profiles_only or baseline:
            raise ValueError("Only the full manual collection can be resumed")
        run_id, paused = interrupted_run(output)
    elif output.exists():
        raise FileExistsError(
            "Choose a new output directory. Existing runs are preserved."
        )
    if baseline and not (baseline / "覆盖与来源.json").is_file():
        raise ValueError("Expected the extracted CS dataset as --compare-cs")
    today = datetime.now(ZoneInfo(s["timezone"])).date().isoformat()
    if not resume:
        output.mkdir(parents=True, exist_ok=False)
        run_id = "micro-" + uuid4().hex
    client = Client(
        output / "work" / "web",
        run_id,
        timeout=s["http_timeout_seconds"],
        gap=max(0.35, s["per_host_interval_seconds"]),
    )
    try:
        if resume:
            # Keep the run ID so that responses and explicit denials are reused.
            # The process-local Retry-After timers were lost at interruption.
            client.limited.update({host: float("inf") for host in paused})
            client.clear_errors()
        state, works, details, bib, decisions = collect_data(
            specs, schools, client, today, s["workers"], profiles_only=profiles_only
        )
        dest = output / "微电子导师库"
        result = publish(
            dest, state, works, details, decisions, schools, specs, baseline
        )
        archive(dest, specs, schools, state, details, works, bib)
        return result
    finally:
        client.db.close()
