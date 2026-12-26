package recommendation

import (
	"encoding/json"
	"testing"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
)

func TestKeywordQuery(t *testing.T) {
	for _, tc := range []struct {
		query, text string
		want        float64
	}{
		{"AI ML RL ODE", "training HTML world models", 0},
		{"偏微分方程", "Analysis & PDEs", 1},
		{"我想研究数论和代数几何", "algebraic geometry", .5},
		{"偏微分方程", "ordinary differential equations", 0},
		{"machine learning", "statistical learning on a machine", 0},
		{"机器学习 ML machine-learning and NLP", "机器学习", .5},
		{"图神经网络", "GNNs for chemistry", 1},
		{"概率论", "Probability theory", 1},
		{"AI算法", "artificial intelligence algorithms", 1},
		{"量子纠缠与机器学习", "machine learning", .5},
		{"量子纠缠与机器学习", "量子纠缠", .5},
		{"量子纠缠", "多体量子纠缠", 1},
		{"模拟电路与硅光", "Silicon photonics and analog IC design", 1},
		{"电子设计自动化", "RTL verification and EDA tools", 1},
		{"微机电系统", "MEMS sensors and actuators", 1},
		{"结构生物学", "Cryo-EM structural biology of membrane proteins", 1},
		{"神经科学和基因编辑", "CRISPR genome editing in neuroscience", 1},
		{"肿瘤生物学", "Cancer biology and tumor immunology", 1},
		{"robotics", "", Unknown},
	} {
		if got := NewKeywordQuery(tc.query).Score(&d.Entry{Research: tc.text}); got != tc.want {
			t.Errorf("%s in %s: got %v, want %v", tc.query, tc.text, got, tc.want)
		}
	}
	var e d.Entry
	if err := json.Unmarshal([]byte(`[{"kind":"other","title":"PDEs"},{"title":"Machine"},{"title":"Learning"},{"title":"Number Theory"}]`), &e.Advisor.Papers); err != nil {
		t.Fatal(err)
	}
	if got := NewKeywordQuery("偏微分方程 机器学习 数论").Score(&e); got != 1./3 {
		t.Fatal(got)
	}
}
