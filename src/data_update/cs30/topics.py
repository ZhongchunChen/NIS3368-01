import re

patterns = {
    "语言模型与自然语言处理": r"\blanguage models?\b|natural language|language generation|large language|\bllms?\b|machine translation|language understanding|semantic parsing|retrieval.augmented",
    "智能体与工具使用": r"\bagentic\b|\blanguage agents?\b|\bLLM[- ](?:based )?agents?\b|computer.use agents?|tool.use|tool.calling|web agents?|coding agents?|multi.agent",
    "机器学习": r"machine learning|representation learning|deep learning|neural network|federated learning|contrastive learning|self.supervised",
    "人工智能安全与可信学习": r"\btrustworth|\bbackdoors?\b|adversarial (?:robustness|attack|training)|model alignment|(?:ai|agent|llm) safety|model editing|jailbreak|adversarial examples",
    "强化学习与决策": r"reinforcement learning|markov decision|policy gradient|offline rl|bandit|reward model|preference optimization",
    "计算机视觉与多模态": r"computer vision|video generation|image generation|image synthesis|object detection|image segmentation|3d reconstruction|multimodal|multi-modal|vision.language|visual reasoning",
    "机器学习系统": r"ml systems|llm serving|distributed training|inference serving|model serving|inference engine|training throughput|large.scale training|memory.efficient",
    "人机交互": r"human.computer interaction|user interface|user study|interaction design|human.ai interaction|personal informatics|participatory design|accessible computing",
    "数据库与数据管理": r"\bdatabases?\b|query optimiz|data management|transaction processing|relational data|data integration",
    "计算机系统与网络": r"distributed systems?|operating systems?|computer networks?|congestion control|cloud computing|network protocols?|datacenter|data center",
    "安全与隐私": r"\bprivacy\b|\bsecure\b|\bsecurity\b|\bcryptograph|\bcybersecur|authentication|vulnerability",
    "软件工程与程序语言": r"software engineering|programming languages?|program synthesis|program repair|code generation|formal verification|software testing|program analysis|static analysis",
    "机器人": r"\brobot|motion planning|autonomous driving|autonomous vehicle|manipulation polic",
    "理论计算机科学": r"approximation algorithm|computational complexity|combinatorial optimiz|online algorithm|graph algorithm|randomized algorithm|lower bounds?",
    "计算机体系结构": r"computer architecture|microarchitecture|instruction set|\baccelerators?\b|cache coher|\bfpga\b|\bvlsi\b",
    "计算生物与健康": r"computational biology|bioinformat|single.cell|genomics|clinical informatics|protein structure|health records",
    "图形学与可视化": r"computer graphics|\brendering\b|geometry processing|\bvisualization\b|ray tracing",
    "量子计算": r"quantum comput|quantum circuit|quantum algorithm|quantum error",
    "信息检索与推荐": r"information retrieval|recommender systems?|recommendation system|document retrieval|ranking model",
}
compiled = {k: re.compile(p, re.I) for k, p in patterns.items()}


def trends(works):
    mm = {}
    for label, regex in compiled.items():
        ss = [w for w in works if regex.search(w["title"])]
        if len(ss) >= 2:
            mm[label] = dict(
                label=label,
                matched_titles=len(ss),
                example_dblp_keys=[w["dblp_key"] for w in ss if w.get("dblp_key")][:3],
                **(
                    {"example_work_ids": [w["work_id"] for w in ss[:3]]}
                    if "work_id" in ss[0]
                    else {}
                ),
            )
    return sorted(mm.values(), key=lambda a: -a["matched_titles"])[:6]
