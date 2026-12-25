package telemetry

import (
	"sync"
	"testing"
	"time"
)

func TestConcurrentLatencyCounts(t *testing.T) {
	var c Counter
	var wg sync.WaitGroup
	for range 20 {
		wg.Go(func() {
			for _, s := range []int{200, 404, 503} {
				for _, n := range []int{100, 101, 501, 2001, 10001} {
					c.Record(s, time.Duration(n)*time.Millisecond)
				}
			}
		})
	}
	wg.Wait()
	var total counts
	for _, v := range c.take() {
		total.add(v)
	}
	if total.Requests != 300 || total.ServerErrors != 100 || total.ClientErrors != 100 || total.LE100 != 60 ||
		total.LE500 != 120 || total.LE2000 != 180 || total.LE10000 != 240 || len(c.take()) != 0 {
		t.Fatal(total)
	}
}
