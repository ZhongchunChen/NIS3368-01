const catalog = [
    {
      id: "evelyn", name: "Evelyn Chen", initials: "EC", school: "Northbridge University",
      college: "计算机学院", majors: ["计算机科学与技术", "人工智能"], region: "北美",
      directions: "大语言模型 · 模型评估", academicField: "模型评估",
      publications: 42, citations: 3280, rankScore: 91.2, languages: ["大语言模型", "人工智能"],
      recent: { publications: 22, citations: 1370, rankScore: 89.1 },
      tags: ["模型压缩", "推理加速", "量化", "低资源", "评估", "quantization", "compression", "benchmark"],
      paper: "Efficient Quantization for Language Models", paperYear: 2025, hasProfile: true,
      reason: "你的研究兴趣与该导师的模型压缩和评估研究相关。",
      outreach: "model compression and evaluation"
    },
    {
      id: "daniel", name: "Daniel Park", initials: "DP", school: "Westmere Institute",
      college: "计算机学院", majors: ["计算机科学与技术", "软件工程"], region: "英国",
      directions: "自然语言处理 · 模型推理", academicField: "模型推理",
      publications: 36, citations: 2415, rankScore: 84.6, languages: ["大语言模型", "自然语言处理", "人工智能"],
      recent: { publications: 18, citations: 1020, rankScore: 82.4 },
      tags: ["推理", "自然语言处理", "语言理解", "inference", "nlp"],
      paper: "Efficient Inference for Language Models", paperYear: 2024, hasProfile: true,
      reason: "研究方向有一定关联，应用场景不同。",
      outreach: "language model inference"
    },
    {
      id: "maya", name: "Maya Lin", initials: "ML", school: "Lakeshore University",
      college: "信息学院", majors: ["软件工程", "人工智能"], region: "北美",
      directions: "多模态 · 大语言模型", academicField: "多模态",
      publications: 31, citations: 1860, rankScore: 78.4, languages: ["大语言模型", "多模态", "人工智能"],
      recent: { publications: 15, citations: 965, rankScore: 80.2 },
      tags: ["多模态", "视觉语言", "对齐", "视觉问答", "multimodal", "vision"],
      paper: "Learning Across Visual and Linguistic Modalities", paperYear: 2025, hasProfile: false,
      reason: "你的研究兴趣与该导师的视觉语言对齐研究相关。",
      outreach: "multimodal language models"
    }
  ];

if (typeof module !== "undefined") module.exports = catalog;
