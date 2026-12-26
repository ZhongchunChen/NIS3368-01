"""Initialize the fixed school scope before any faculty have been verified."""

# The school_sources.json order matches this published table, including ties.
RANK_SOURCE = "https://www.forwardpathway.us/us-colleges-ranking/science-grad-computer-science/2024"
SCHOOL_METADATA = {
    "cmu": (1, "卡内基梅隆大学"),
    "mit": (1, "麻省理工学院"),
    "stanford": (1, "斯坦福大学"),
    "berkeley": (1, "加州大学伯克利分校"),
    "illinois": (5, "伊利诺伊大学厄巴纳-香槟分校"),
    "cornell": (6, "康奈尔大学"),
    "gatech": (7, "佐治亚理工学院"),
    "utexas": (7, "得克萨斯大学奥斯汀分校"),
    "uw": (7, "华盛顿大学"),
    "princeton": (10, "普林斯顿大学"),
    "michigan": (10, "密歇根大学安娜堡分校"),
    "columbia": (12, "哥伦比亚大学"),
    "caltech": (13, "加州理工学院"),
    "ucla": (13, "加州大学洛杉矶分校"),
    "ucsd": (13, "加州大学圣迭戈分校"),
    "wisc": (13, "威斯康星大学麦迪逊分校"),
    "harvard": (17, "哈佛大学"),
    "maryland": (17, "马里兰大学学院公园分校"),
    "purdue": (19, "普渡大学"),
    "penn": (19, "宾夕法尼亚大学"),
    "duke": (21, "杜克大学"),
    "usc": (21, "南加州大学"),
    "yale": (21, "耶鲁大学"),
    "jhu": (24, "约翰斯·霍普金斯大学"),
    "chicago": (24, "芝加哥大学"),
    "umass": (24, "马萨诸塞大学阿默斯特分校"),
    "brown": (27, "布朗大学"),
    "nyu": (27, "纽约大学"),
    "ne": (27, "东北大学"),
    "northwestern": (27, "西北大学"),
}


def initial_state(schools):
    if set(schools) != SCHOOL_METADATA.keys():
        raise ValueError("The configured schools do not match the published bootstrap scope.")
    rows = []
    for position, (key, (rank, name_zh)) in enumerate(SCHOOL_METADATA.items(), start=1):
        school = schools[key]
        rows.append(dict(
            school_key=key,
            school=school["name"],
            name_zh=name_zh,
            short=school["short"],
            rank=rank,
            row=position,
            rank_source=RANK_SOURCE,
            package=key + ".zip",
            scope="Faculty with evidence of a current appointment",
            programs=[],
            appointment_review={},
            csrankings_reference_people=0,
            csrankings_distinct_names_matched=0,
            csrankings_unresolved=0,
        ))
    manifest = dict(
        as_of=None,
        school_count=len(rows),
        schools=rows,
        sources={"program_rankings": {"url": RANK_SOURCE, "edition": 2024}},
        appointment_review={"reason_labels_zh": {}},
        initialized_from="official_faculty_directories",
    )
    return manifest, {key: {} for key in schools}, {key: {} for key in schools}, {
        key: {"seen": {}, "decisions": {}} for key in schools
    }
