package recommendation

import "testing"

func TestAdapterContract(t *testing.T) {
	if err := Registered().Validate(); err != nil {
		t.Fatal(err)
	}
	for _, change := range []func(Registry){
		func(r Registry) { delete(r, "math") },
		func(r Registry) { r["math"] = r["cs"] },
		func(r Registry) { r["math"].Comparable[0] = "unknown" },
		func(r Registry) { r["math"].Policy.Presets()["balanced"][0]++ },
	} {
		reg := Registered()
		change(reg)
		if reg.Validate() == nil {
			t.Fatal("accepted inconsistent adapter")
		}
	}
}
