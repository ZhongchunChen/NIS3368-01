package handler

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	r "github.com/ZhongchunChen/NIS3368-01/backend/internal/recommendation"
)

// TestTopicPilot replays anonymous directory tags. It simulates truncation, not
// the production vector provider or the exhaustive keyword fallback.
func TestTopicPilot(t *testing.T) {
	base := os.Getenv("JL_PILOT_DIR")
	if base == "" {
		t.Skip("requires reviewed, anonymous topics.tsv")
	}
	f, err := os.Open(filepath.Join(base, "topics.tsv"))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	dir := &directory{
		Catalog: &d.Catalog{ByID: map[string]*d.Entry{}},
		engines: r.Engines{"cs": &r.Engine{Policy: r.CS()["cs"].Policy}},
	}
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		school, tags, ok := strings.Cut(sc.Text(), "\t")
		if !ok || tags == "" || school == "" {
			t.Fatal("invalid topics row")
		}
		id := fmt.Sprintf("a%04d", len(dir.ByID)+1)
		dir.ByID[id] = &d.Entry{ID: id, Discipline: "cs", School: school, Research: tags}
	}
	if sc.Err() != nil {
		t.Fatal(sc.Err())
	}
	const release = "cs-20261225-topics-1"
	var cases []map[string]any
	for i, q := range []struct {
		query, school, group string
		weight               float64
	}{
		{"机器学习 机器人", "1", "研究优先", 80}, {"人工智能 自然语言处理", "3", "研究优先", 80},
		{"机器学习 计算机视觉", "5", "研究优先", 80}, {"安全 隐私", "6", "研究优先", 80},
		{"人工智能 机器人", "9", "均衡", 50}, {"机器学习 数据库", "11", "均衡", 50},
		{"分布式系统 安全", "12", "均衡", 50}, {"人工智能 计算机视觉", "14", "均衡", 50},
		{"机器学习 自然语言处理", "15", "院校优先", 10}, {"人工智能 数据库", "16", "院校优先", 10},
		{"机器学习 安全", "9", "院校优先", 10}, {"人工智能 算法", "5", "院校优先", 10},
	} {
		query := r.NewKeywordQuery(q.query)
		pref := r.Preferences{First: []string{q.school}}
		items := map[string]any{}
		var rows []candidate
		for id, e := range dir.ByID {
			score := query.Score(e)
			if score <= 0 {
				continue
			}
			values := dir.engines["cs"].Observe(e, pref, score)
			rows = append(rows, candidate{ID: id, Values: values})
			school := "非首选院校"
			if e.School == q.school {
				school = "首选院校"
			}
			items[id] = map[string]any{"eligible": true, "discipline": "cs", "evidence": []string{e.Research, school}}
		}
		if len(rows) < 100 {
			t.Fatalf("q%d only %d matches", i+1, len(rows))
		}
		research := rank(rows, dir, r.Weights{"semantic": 100}, "keywords")
		// Reserve up to 20 of 100 places for additional preferred-school matches.
		single := make([]candidate, 100)
		for j, v := range research[:100] {
			single[j] = v.candidate
		}
		mixed := slices.Clone(single[:80])
		for _, preferred := range []bool{true, false} {
			for _, v := range research[80:] {
				if len(mixed) == 100 {
					break
				}
				if (dir.ByID[v.ID].School == q.school) == preferred {
					mixed = append(mixed, v.candidate)
				}
			}
		}
		if len(mixed) != len(single) {
			t.Fatal("different candidate budgets")
		}
		rankings := map[string][]string{}
		for method, pool := range map[string][]candidate{"v1": single, "v2": mixed, "full": rows} {
			for _, v := range rank(pool, dir, r.Weights{"semantic": q.weight, "school": 100 - q.weight}, "keywords") {
				rankings[method] = append(rankings[method], v.ID)
			}
			if len(rankings[method]) != len(pool) {
				t.Fatal("ranking lost candidates")
			}
		}
		overlap := func(method string) int {
			hits := 0
			for _, id := range rankings[method][:10] {
				if slices.Contains(rankings["full"][:10], id) {
					hits++
				}
			}
			return hits
		}
		t.Logf("q%02d %s eligible=%d v1=%d/10 v2=%d/10", i+1, q.group, len(rows), overlap("v1"), overlap("v2"))
		profile := fmt.Sprintf("研究方向为%s。研究方向占 %.0f%%，首选院校占 %.0f%%。", strings.ReplaceAll(q.query, " ", "与"), q.weight, 100-q.weight)
		cases = append(cases, map[string]any{"id": fmt.Sprintf("q%02d", i+1), "releaseId": release, "group": q.group, "profile": profile, "candidates": items, "rankings": rankings})
	}
	out, err := os.OpenFile(filepath.Join(base, "source.json"), os.O_CREATE|os.O_WRONLY|os.O_EXCL, 0600)
	if err != nil {
		t.Fatal(err)
	}
	err = json.NewEncoder(out).Encode(map[string]any{"releaseId": release, "cases": cases})
	closeErr := out.Close()
	if err != nil {
		t.Fatal(err)
	}
	if closeErr != nil {
		t.Fatal(closeErr)
	}
}
