"""Evidence-backed search facets from departmental text only."""
import re

# Only whole words in the faculty research text qualify, never menus or papers.
FACETS = {
    "model_organisms": {
        "小鼠": r"mice|mouse|mus musculus",
        "斑马鱼": r"zebrafish|danio rerio",
        "果蝇": r"drosophila(?: melanogaster)?|fruit flies|fruit fly",
        "秀丽隐杆线虫": r"(?:c\.|caenorhabditis) elegans",
        "拟南芥": r"arabidopsis thaliana",
        "酵母": r"yeasts?|saccharomyces cerevisiae",
        "大鼠": r"rats?|rattus norvegicus",
        "非洲爪蟾": r"xenopus laevis",
    },
    "biological_systems": {
        "细胞": r"cells?|cellular", "干细胞": r"stem[ -]cells?",
        "基因": r"genes?|gene expression", "基因组": r"genomes?",
        "蛋白质": r"proteins?|proteome", "RNA": r"(?:m|mi|si)?RNA[s]?",
        "DNA": r"DNA", "酶": r"enzymes?|enzymatic",
        "神经系统": r"neurons?|neuronal|nervous system|brain|neural circuits?",
        "免疫系统": r"immune system|immune cells?|lymphocytes?",
        "植物": r"plants?", "染色体": r"chromosomes?", "心脏": r"heart|cardiac", "组织": r"tissues?", "种群": r"populations?",
        "生态系统": r"ecosystems?", "微生物群落": r"microbiomes?|microbial communities",
    },
    "research_methods": {
        "结构生物学": r"structural biology", "生物信息学": r"bioinformatics",
        "计算生物学": r"computational biology", "计算建模": r"computational model(?:s|ing|ling)?",
        "数学建模": r"mathematical model(?:s|ing|ling)?", "显微成像": r"microscopy",
        "系统生物学": r"systems biology", "野外研究": r"field (?:studies|research|work)",
        "统计分析": r"statistical (?:analysis|methods|analyses)",
    },
    "disease_focus": {
        "感染性疾病": r"infectious diseases?|malaria", "肿瘤": r"cancers?|tumou?rs?|carcinomas?|leukemia|lymphomas?",
        "神经退行性疾病": r"neurodegenerati(?:on|ve diseases?)|alzheimer[’']?s|parkinson[’']?s",
        "糖尿病": r"diabetes", "心血管疾病": r"cardiovascular diseases?",
        "自身免疫疾病": r"autoimmune (?:diseases?|disorders?)|autoimmunity",
        "成瘾": r"addiction", "抑郁症": r"depression|depressive disorders?",
        "遗传性疾病": r"genetic (?:disorders?|diseases?)",
    },
    "subfields": {
        "发育生物学": r"developmental biology|embryonic development|evolution of development",
        "遗传学": r"genetics", "免疫学": r"immunology",
        "细胞生物学": r"cell biology", "结构生物学": r"structural biology",
        "生态学": r"ecology", "生物信息学": r"bioinformatics",
        "神经科学": r"neuroscience", "生物化学": r"biochemistry",
    },
}
RULES = [(field, label, re.compile(r"\b(?:" + pattern + r")\b", re.I))
         for field, entries in FACETS.items() for label, pattern in entries.items()]


def annotate(row):
    row["lab_url"] = row["group"]["links"].get("lab")
    row["program_id"] = row["school_key"] + "-biology-phd"
    row["facet_evidence"] = []
    for field in FACETS:
        row.setdefault(field, [])
    for i, statement in enumerate(row["research_statements"]):
        text = statement["quote"]
        for field, label, pattern in RULES:
            if label in row[field]:
                continue
            for hit in pattern.finditer(text):
                prefix = re.split(r"[.;!?]", text[:hit.start()])[-1]
                if re.search(r"\b(?:no|not|without|unlike|rather than|excluding)\b", prefix, re.I):
                    continue
                row[field].append(label)
                row["facet_evidence"].append(dict(field=field, value=label, match=hit[0],
                                                  statement_index=i, source=statement["source"]))
                break


def program(school, url):
    policy = {
        "mit": {"status": "standard_rotations", "count": 3, "weeks_each": 4,
                "scope": "Biology PhD, regular first-year program",
                "source": "https://biology.mit.edu/graduate/why-mit-biology/"},
        "stanford": {"status": "check_track", "count": None, "weeks_each": None,
                     "scope": "Biology PhD, verify track requirements",
                     "source": "https://biology.stanford.edu/academics/phd-program/information-and-forms"},
    }
    return {"id": school + "-biology-phd", "url": url,
            "rotation_policy": dict(policy[school], origin="manual_review")}
