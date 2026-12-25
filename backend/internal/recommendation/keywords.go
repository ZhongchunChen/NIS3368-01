package recommendation

import (
	"strings"
	"unicode"
	"unicode/utf8"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

// Each row is one concept. Keep narrower topics separate from their parents.
var concepts = [][]string{
	{"人工智能", "artificial intelligence", "ai"},
	{"机器学习", "machine learning", "ml"},
	{"深度学习", "deep learning"},
	{"强化学习", "reinforcement learning", "rl"},
	{"自然语言处理", "natural language processing", "nlp"},
	{"大语言模型", "large language model", "large language models", "llm", "llms"},
	{"语言模型", "language model", "language models"},
	{"计算机视觉", "computer vision"},
	{"多模态", "multimodal", "multi modal"},
	{"机器人", "robotics", "robot", "robots"},
	{"智能体", "agents", "agent"},
	{"隐私", "privacy"},
	{"安全", "security", "cybersecurity"},
	{"计算机体系结构", "计算机架构", "computer architecture"},
	{"计算机网络", "computer networks", "computer networking"},
	{"数据库", "database", "databases"},
	{"分布式系统", "distributed systems"},
	{"理论计算机科学", "theoretical computer science"},
	{"算法", "algorithm", "algorithms"},
	{"图神经网络", "graph neural network", "graph neural networks", "gnn", "gnns"},
	{"偏微分方程", "partial differential equation", "partial differential equations", "pde", "pdes"},
	{"常微分方程", "ordinary differential equation", "ordinary differential equations", "ode", "odes"},
	{"微分方程", "differential equations", "differential equation"},
	{"代数几何", "algebraic geometry"},
	{"微分几何", "differential geometry"},
	{"几何", "geometry"},
	{"拓扑", "topology"},
	{"代数", "algebra"},
	{"数论", "number theory"},
	{"应用数学", "applied mathematics", "applied math"},
	{"计算数学", "computational mathematics"},
	{"数学分析", "mathematical analysis"},
	{"数值分析", "numerical analysis"},
	{"数学物理", "mathematical physics"},
	{"数理逻辑", "数学逻辑", "mathematical logic"},
	{"概率论", "概率", "probability", "probability theory"},
	{"统计学", "统计", "statistics"},
	{"离散数学", "discrete mathematics"},
	{"组合数学", "组合学", "combinatorics"},
	{"图论", "graph theory"},
	{"优化", "optimization", "optimisation"},
	// Microelectronics / ECE concepts
	{"集成电路", "integrated circuit", "integrated circuits", "vlsi", "asic"},
	{"模拟电路", "模拟集成电路", "analog circuits", "analog ic", "mixed signal"},
	{"射频电路", "射频集成电路", "rfic", "rf circuits", "radio frequency"},
	{"数字集成电路", "数字电路", "digital ic", "digital circuits", "rtl"},
	{"电子设计自动化", "eda", "electronic design automation"},
	{"半导体器件", "晶体管", "semiconductor devices", "transistor", "transistors", "mosfet", "cmos"},
	{"微纳制造", "先进封装", "nanofabrication", "microfabrication", "lithography", "advanced packaging"},
	{"存算一体", "非易失存储", "compute in memory", "in memory computing", "nvram", "reram", "mram", "sram", "dram"},
	{"功率半导体", "电源管理", "power electronics", "power semiconductor", "power management"},
	{"硅光", "集成光电子", "silicon photonics", "integrated photonics", "optoelectronics"},
	{"微机电系统", "mems", "microelectromechanical"},
	// Biology concepts
	{"分子生物学", "molecular biology"},
	{"细胞生物学", "cell biology", "cellular biology"},
	{"结构生物学", "structural biology", "cryo em"},
	{"发育生物学", "developmental biology"},
	{"计算生物学", "computational biology"},
	{"生物信息学", "bioinformatics"},
	{"系统生物学", "systems biology"},
	{"合成生物学", "synthetic biology"},
	{"进化生物学", "evolutionary biology"},
	{"植物生物学", "plant biology"},
	{"基因组学", "genomics", "genome"},
	{"表观遗传学", "epigenetics", "epigenomics"},
	{"遗传学", "genetics"},
	{"基因编辑", "crispr", "gene editing", "genome editing"},
	{"神经科学", "神经生物学", "neuroscience", "neurobiology"},
	{"免疫学", "immunology", "immune system"},
	{"微生物学", "microbiology", "microbiome"},
	{"肿瘤生物学", "肿瘤", "癌症", "cancer biology", "oncology", "cancer"},
	{"干细胞", "stem cell", "stem cells"},
	{"生物化学", "biochemistry"},
	{"生物物理学", "生物物理", "biophysics"},
	{"生态学", "ecology"},
	{"神经退行性疾病", "neurodegeneration", "neurodegenerative"},
}

type KeywordQuery struct {
	groups  [][]string
	literal string
}

func han(r rune) bool { return unicode.Is(unicode.Han, r) }

// Separate adjacent scripts (如 AI算法) and pad Latin words for exact boundaries.
func normalized(s string) string {
	var b strings.Builder
	b.Grow(len(s) + 2)
	b.WriteByte(' ')
	prev := 0
	for _, r := range s {
		kind := 0
		if han(r) {
			kind = 2
		} else if unicode.IsLetter(r) || unicode.IsNumber(r) {
			kind = 1
		}
		if prev != 0 && prev != kind {
			b.WriteByte(' ')
		}
		if kind != 0 {
			b.WriteRune(unicode.ToLower(r))
		}
		prev = kind
	}
	if prev != 0 {
		b.WriteByte(' ')
	}
	return b.String()
}

func pattern(s string) string {
	if strings.IndexFunc(s, han) >= 0 {
		return s
	}
	return " " + s + " "
}

func longestConcept(text string, chinese bool) (group []string, n int) {
	for _, g := range concepts {
		for _, a := range g {
			if len(a) > n && strings.HasPrefix(text, a) && (chinese || len(text) == len(a) || text[len(a)] == ' ') {
				group, n = g, len(a)
			}
		}
	}
	return
}

func addFragment(s string, add func([]string)) {
	s = strings.Trim(s, "和与及的")
	if utf8.RuneCountInString(s) < 2 {
		return
	}
	switch s {
	case "我想研究", "我想", "研究", "方向", "相关", "领域", "以及", "感兴趣", "我对":
		return
	}
	add([]string{s})
}

// Compile once per request. Match the longest phrase before its components,
// and count bilingual repetitions only once.
func NewKeywordQuery(raw string) KeywordQuery {
	q := KeywordQuery{literal: strings.ToLower(strings.TrimSpace(raw))}
	seen := map[string]bool{}
	add := func(group []string) {
		if seen[group[0]] {
			return
		}
		seen[group[0]] = true
		patterns := make([]string, len(group))
		for i, s := range group {
			patterns[i] = pattern(s)
		}
		q.groups = append(q.groups, patterns)
	}
	for _, line := range strings.Split(raw, "\n") {
		rest := strings.TrimPrefix(normalized(line), " ")
		for rest != "" {
			word, tail, _ := strings.Cut(rest, " ")
			if strings.IndexFunc(word, han) >= 0 {
				rest = tail
				// Preserve unlisted subjects alongside recognized ones.
				start := 0
				for pos := 0; pos < len(word); {
					g, n := longestConcept(word[pos:], true)
					if n == 0 {
						_, size := utf8.DecodeRuneInString(word[pos:])
						pos += size
						continue
					}
					addFragment(word[start:pos], add)
					add(g)
					pos += n
					start = pos
				}
				if start > 0 {
					addFragment(word[start:], add)
					continue
				}
			} else if g, n := longestConcept(rest, false); n > 0 {
				add(g)
				rest = rest[n+1:]
				continue
			}
			rest = tail
			switch word {
			case "and", "of", "in", "the", "for", "i", "am", "interested", "research", "on", "to", "with", "a", "an", "和", "与", "及":
				continue
			}
			add([]string{word})
		}
	}
	if len(q.groups) == 0 {
		for _, word := range strings.Fields(normalized(raw)) {
			add([]string{word})
		}
	}
	return q
}

func (q KeywordQuery) MatchesName(name string) bool {
	if len(q.literal) <= 3 && strings.IndexFunc(q.literal, han) < 0 {
		return strings.Contains(normalized(name), normalized(q.literal))
	}
	return strings.Contains(strings.ToLower(name), q.literal)
}

func (q KeywordQuery) Score(e *d.Entry) float64 {
	var b strings.Builder
	b.WriteString(normalized(e.Research))
	for _, p := range e.Advisor.Papers {
		if p.Kind != "other" {
			b.WriteString(normalized(p.Title))
		}
	}
	doc := b.String()
	if strings.TrimSpace(doc) == "" || len(q.groups) == 0 {
		return Unknown
	}
	hits := 0
	for _, group := range q.groups {
		for _, s := range group {
			if strings.Contains(doc, s) {
				hits++
				break
			}
		}
	}
	return float64(hits) / float64(len(q.groups))
}
