package recommendation

import (
	"math"
	"testing"

	d "github.com/ZhongchunChen/NIS3368-01/backend/internal/discipline"
	"github.com/ZhongchunChen/NIS3368-01/backend/internal/model"
)

func TestBioFacetPreferencesAndCrossDiscipline(t *testing.T) {
	cat := &d.Catalog{
		Version: "multi-v2.3",
		Sources: map[string]d.Window{
			d.Bio: {Date: "2026-12-23", First: 2022, Last: 2026, SnapshotID: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
			"cs":  {Date: "2026-12-07", First: 2022, Last: 2026},
		},
		Entries: []d.Entry{
			{
				ID: "bio__stanford-bio-1", Discipline: d.Bio, School: "stanford",
				Fields: []string{"遗传学"}, Research: "mouse cancer genetics",
				Bio: &d.BioFeatures{
					Facets: map[string][]string{
						"subfields":       {"遗传学"},
						"model_organisms": {"小鼠"},
						"disease_focus":   {"肿瘤"},
					},
					PaperScope: "profile_selection",
				},
				Advisor: model.AdvisorDTO{
					ID: "stanford-bio-1",
					Admissions: []model.AdvisorAdmissionDTO{
						{Year: 2027, Degree: "PhD", Status: "open", YearBasis: "entry"},
					},
				},
			},
			{
				ID: "bio__uw-bio-1", Discipline: d.Bio, School: "uw",
				Fields: []string{"神经科学"}, Research: "zebrafish microscopy",
				Bio: &d.BioFeatures{
					Facets: map[string][]string{
						"subfields":        {"神经科学"},
						"model_organisms":  {"斑马鱼"},
						"research_methods": {"显微成像"},
					},
					PaperScope: "profile_selection",
				},
				Advisor: model.AdvisorDTO{ID: "uw-bio-1"},
			},
			{
				ID: "cs__mit-1", Discipline: "cs", School: "mit",
				Advisor: model.AdvisorDTO{ID: "mit-1"},
			},
		},
	}

	reg := Registered()
	engines, err := reg.Build(cat)
	if err != nil {
		t.Fatalf("build engines: %v", err)
	}
	eng := engines[d.Bio]
	if got := reg[d.Bio].Policy.Metrics(); len(got) != 4 || got[0] != "semantic" || got[1] != "admission" || got[2] != "school" || got[3] != "bioFacet" {
		t.Fatalf("unexpected bio metrics: %v", got)
	}

	prefs := Preferences{
		Degree: "phd",
		Year:   2027,
		First:  []string{"stanford"},
		Bio: &BioPreferences{
			Subfields:      []string{"遗传学"},
			ModelOrganisms: []string{"小鼠", "斑马鱼"},
		},
	}
	if !prefs.Bio.Valid() {
		t.Fatal("expected valid bio preferences")
	}
	if (BioPreferences{ModelOrganisms: []string{"未知物种"}}).Valid() {
		t.Fatal("invalid organism must be rejected")
	}

	// Stanford hits 2/3 requested bio facets (遗传学 + 小鼠, misses 斑马鱼), admission=1, school=1, semantic=0.8.
	w := Weights{"semantic": 50, "admission": 10, "school": 15, "bioFacet": 25}
	obs1 := eng.Observe(&cat.Entries[0], prefs, 0.8)
	res1, ok := eng.Score(obs1, w, "semantic")
	if !ok {
		t.Fatal("expected valid score for stanford bio")
	}
	expected1 := 50*0.8 + 10*1.0 + 15*1.0 + 25*(2.0/3.0)
	if math.Abs(res1.Score-expected1) > 1e-6 || math.Abs(res1.Coverage-1.0) > 1e-6 {
		t.Fatalf("stanford score=%.4f want=%.4f coverage=%.4f", res1.Score, expected1, res1.Coverage)
	}

	// UW has no admission notice (Unknown -> redistributed over 90 weight), hits 1/3 facets (斑马鱼), school=0, semantic=0.8.
	obs2 := eng.Observe(&cat.Entries[1], prefs, 0.8)
	res2, ok := eng.Score(obs2, w, "semantic")
	if !ok {
		t.Fatal("expected valid score for uw bio")
	}
	expected2 := 100 * (50*0.8 + 15*0 + 25*(1.0/3.0)) / 90.0
	if math.Abs(res2.Score-expected2) > 1e-6 || math.Abs(res2.Coverage-0.9) > 1e-6 {
		t.Fatalf("uw score=%.4f want=%.4f coverage=%.4f", res2.Score, expected2, res2.Coverage)
	}

	// Cross-discipline cs + bio keeps only semantic and school.
	cross := reg.ComparableWeights([]string{"cs", d.Bio}, Weights{"semantic": 50, "admission": 10, "activity": 10, "citations": 10, "school": 20})
	if cross["semantic"] != 50 || cross["school"] != 20 || cross["admission"] != 0 || cross["activity"] != 0 || cross["citations"] != 0 {
		t.Fatalf("unexpected cross-discipline weights: %+v", cross)
	}
}
