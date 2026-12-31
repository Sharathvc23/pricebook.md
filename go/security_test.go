package pricebook

import (
	"crypto/ed25519"
	"fmt"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestCrossBuyerConcurrentReplayRace(t *testing.T) {
	pub, priv, _ := GenerateKeyPair()
	origin := "https://seller.example"
	now, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T10:00:00Z")
	checkAt := now.Add(5 * time.Minute)

	body := makeSellerBody(t, 1, "", "", "USD", false)
	signed, _ := SignPricebook(body, priv)
	archive, err := NewArchive(origin, KeySetJSON([]ed25519.PublicKey{pub}, nil), signed)
	if err != nil {
		t.Fatal(err)
	}
	acc := NewAcceptor(archive, NewMemoryStore(), AcceptorOptions{})

	req, _ := BuildRequest(body, []RequestLineInput{{Item: "api.call", Quantity: "10"}}, BuildRequestOptions{EvaluatedAt: now})
	rec, _ := Evaluate(body, req)
	reqBytes := Canonical(req)
	recDigest := Digest(rec)

	const workers = 10
	results := make([]*AcceptResult, workers)
	var wg sync.WaitGroup
	wg.Add(workers)
	for i := 0; i < workers; i++ {
		i := i
		go func() {
			defer wg.Done()
			results[i], _ = acc.AcceptDigest(reqBytes, recDigest, AcceptOptions{
				BuyerID: fmt.Sprintf("buyer-%d", i),
				Now:     checkAt,
			})
		}()
	}
	wg.Wait()

	accepted, replayed := 0, 0
	for _, r := range results {
		if r.Accepted {
			accepted++
		} else if r.Reason == "already_accepted" {
			replayed++
		}
	}
	if accepted != 1 || replayed != workers-1 {
		t.Fatalf("expected 1 accepted and %d replayed, got accepted=%d replayed=%d", workers-1, accepted, replayed)
	}
}

func TestShortCircuitCallbacksAndKeyCompromise(t *testing.T) {
	pubOld, privOld, _ := GenerateKeyPair()
	pubNew, privNew, _ := GenerateKeyPair()
	origin := "https://seller.example"
	now, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T10:00:00Z")
	checkAt := now.Add(5 * time.Minute)
	proof := "sha256:" + strings.Repeat("a", 64)

	b1 := makeSellerBody(t, 1, "", "", "USD", false)
	b2 := makeSellerBody(t, 2, Digest(b1), "", "USD", false)
	s1, _ := SignPricebook(b1, privOld)
	s2, _ := SignPricebook(b2, privNew, privOld)

	archive, _ := NewArchive(origin, KeySetJSON([]ed25519.PublicKey{pubNew, pubOld}, nil), s1, s2)
	var calls atomic.Int32
	acc := NewAcceptor(archive, nil, AcceptorOptions{
		VerifyEntitlement: func(string, string, *Entitlement) bool {
			calls.Add(1)
			return true
		},
	})

	r1, _ := BuildRequest(b1, []RequestLineInput{{Item: "api.call", Quantity: "10"}}, BuildRequestOptions{
		EvaluatedAt: now,
		Claims:      []ClaimInput{{ID: "partner", ProofDigest: proof}},
	})
	rec1, _ := Evaluate(b1, r1)
	r1Bytes := Canonical(r1)
	rec1Digest := Digest(rec1)

	// Forged digest -> step 3, zero entitlement callbacks.
	if res, _ := acc.AcceptDigest(r1Bytes, "sha256:"+strings.Repeat("0", 64), AcceptOptions{Now: checkAt}); res.FailedStep != 3 || calls.Load() != 0 {
		t.Fatalf("forged should fail step 3 with 0 callbacks: res=%+v calls=%d", res, calls.Load())
	}
	// Expired -> step 4, zero entitlement callbacks.
	if res, _ := acc.AcceptDigest(r1Bytes, rec1Digest, AcceptOptions{Now: now.Add(time.Hour)}); res.FailedStep != 4 || calls.Load() != 0 {
		t.Fatalf("expired should fail step 4 with 0 callbacks: res=%+v calls=%d", res, calls.Load())
	}
	// Remove compromised key -> step 1 no_trusted_signature, zero entitlement callbacks.
	if err := archive.SetKeys(KeySetJSON([]ed25519.PublicKey{pubNew}, nil)); err != nil {
		t.Fatal(err)
	}
	if res, _ := acc.AcceptDigest(r1Bytes, rec1Digest, AcceptOptions{Now: checkAt}); res.Reason != "no_trusted_signature" || calls.Load() != 0 {
		t.Fatalf("compromised key should fail step 1 with 0 callbacks: res=%+v calls=%d", res, calls.Load())
	}

	// Dual-signed b2 survives and invokes callback exactly once.
	r2, _ := BuildRequest(b2, []RequestLineInput{{Item: "api.call", Quantity: "10"}}, BuildRequestOptions{
		EvaluatedAt: now,
		Claims:      []ClaimInput{{ID: "partner", ProofDigest: proof}},
	})
	rec2, _ := Evaluate(b2, r2)
	if res, _ := acc.AcceptDigest(Canonical(r2), Digest(rec2), AcceptOptions{Now: checkAt}); !res.Accepted || calls.Load() != 1 {
		t.Fatalf("dual-signed b2 should accept with 1 callback: res=%+v calls=%d", res, calls.Load())
	}
}

func TestMinimumQuantityBillableUsageAndPeriodRollover(t *testing.T) {
	pub, priv, _ := GenerateKeyPair()
	origin := "https://seller.example"
	now, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T10:00:00Z")
	checkAt := now.Add(5 * time.Minute)

	body := testBody(t, `{"spec":"pricebook.md/0.2","seller":{"origin":"https://seller.example"},"serial":1,"valid_from":"2027-01-01T00:00:00Z","valid_until":"2027-02-01T00:00:00Z","quote_ttl_seconds":900,"asset":{"code":"USD","scale":2},"profiles":["usage"],"items":[{"id":"tokens","model":"graduated","per":"100","minimum_quantity":"100","bands":[{"up_to":"100","amount":"500"},{"up_to":null,"amount":"200"}]}]}`)
	signed, _ := SignPricebook(body, priv)
	archive, _ := NewArchive(origin, KeySetJSON([]ed25519.PublicKey{pub}, nil), signed)
	acc := NewAcceptor(archive, nil, AcceptorOptions{})

	// Raw quantity 10 bills 100 (minimum_quantity), crediting prior_usage=100.
	r1, _ := BuildRequest(body, []RequestLineInput{{Item: "tokens", Quantity: "10"}}, BuildRequestOptions{EvaluatedAt: now})
	rec1, _ := Evaluate(body, r1)
	if res, _ := acc.AcceptDigest(Canonical(r1), Digest(rec1), AcceptOptions{BuyerID: "b1", Period: "2027-01", Now: checkAt}); !res.Accepted {
		t.Fatalf("expected accepted: %+v", res)
	}
	u1, _ := acc.PriorUsage("b1", "2027-01", nil, checkAt)
	if u1["tokens"] != "100" {
		t.Fatalf("expected billable usage 100, got %v", u1)
	}

	// Next order in 2027-01 assuming prior=10 fails at step 6.
	rBad, _ := BuildRequest(body, []RequestLineInput{{Item: "tokens", Quantity: "100", PriorQuantity: "10"}}, BuildRequestOptions{EvaluatedAt: now})
	recBad, _ := Evaluate(body, rBad)
	if res, _ := acc.AcceptDigest(Canonical(rBad), Digest(recBad), AcceptOptions{BuyerID: "b1", Period: "2027-01", Now: checkAt}); res.Accepted || res.FailedStep != 6 {
		t.Fatalf("expected step 6 failure, got %+v", res)
	}

	// Rollover to 2027-02 resets prior usage to 0.
	rRoll, _ := BuildRequest(body, []RequestLineInput{{Item: "tokens", Quantity: "100", PriorQuantity: "0"}}, BuildRequestOptions{EvaluatedAt: now})
	recRoll, _ := Evaluate(body, rRoll)
	if res, _ := acc.AcceptDigest(Canonical(rRoll), Digest(recRoll), AcceptOptions{BuyerID: "b1", Period: "2027-02", Now: checkAt}); !res.Accepted {
		t.Fatalf("expected rollover accepted, got %+v", res)
	}

	// Hostile duplicate-key JSON request fails cleanly at step 2.
	dup := []byte(`{"spec":"pricebook.md/0.2","spec":"pricebook.md/0.2"}`)
	if res, _ := acc.AcceptDigest(dup, "sha256:"+strings.Repeat("0", 64), AcceptOptions{Now: checkAt}); res.Accepted || res.FailedStep != 2 || res.Reason != "duplicate_key" {
		t.Fatalf("expected step 2 duplicate_key, got %+v", res)
	}
}
