package discipline

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"fmt"
	"testing"
)

func TestIntegrity(t *testing.T) {
	var b bytes.Buffer
	w := gzip.NewWriter(&b)
	w.Write([]byte(`{"rankingVersion":"cs-v2.0","firstYear":2022,"lastYear":2026,"entries":[{"disciplineId":"cs","appointmentId":"cs__a","advisor":{"id":"a"},"annual":{"2026":2}}]}`))
	w.Close()
	if _, err := decode("a", "bad", b.Bytes()); err == nil {
		t.Fatal("checksum accepted")
	}
	c, err := decode("a", fmt.Sprintf("%x", sha256.Sum256(b.Bytes())), b.Bytes())
	if err != nil || c.ByID["cs__a"].Annual[2026] != 2 {
		t.Fatal(err)
	}
}
