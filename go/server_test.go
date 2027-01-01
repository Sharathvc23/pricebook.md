package pricebook

import (
	"crypto/ed25519"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

func makeSellerBody(t *testing.T, serial int, previous, book, asset string, usage bool) *Value {
	t.Helper()
	extra := ""
	if previous != "" {
		extra += fmt.Sprintf(`,"previous":"%s"`, previous)
	}
	if book != "" {
		extra += fmt.Sprintf(`,"book":"%s"`, book)
	}
	if usage {
		extra += `,"profiles":["usage"]`
	}
	raw := fmt.Sprintf(`{"spec":"pricebook.md/0.2","seller":{"origin":"https://seller.example","name":"Seller"},"serial":%d,"valid_from":"2027-01-01T00:00:00Z","valid_until":"2027-02-01T00:00:00Z","quote_ttl_seconds":900,"asset":{"code":"%s","scale":2},"items":[{"id":"api.call","model":"per_unit","per":"10","amount":"5","unit":"call"},{"id":"tokens","model":"graduated","per":"1000","unit":"token","bands":[{"up_to":"1000","amount":"500"},{"up_to":null,"amount":"200"}]},{"id":"priority.tx","model":"fixed","amount":"25"}],"entitlements":[{"id":"partner","discount_bps":1000,"items":["api.call","tokens"],"proof":"vc"}]%s}`, serial, asset, extra)
	return testBody(t, raw)
}

func TestAcceptorStatelessReplayAndRevocation(t *testing.T) {
	pub1, priv1, _ := GenerateKeyPair()
	pub2, priv2, _ := GenerateKeyPair()
	origin := "https://seller.example"
	now, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T10:00:00Z")
	checkAt := now.Add(5 * time.Minute)

	b1 := makeSellerBody(t, 1, "", "", "USD", false)
	b2 := makeSellerBody(t, 2, Digest(b1), "", "USD", false)
	s1, _ := SignPricebook(b1, priv1)
	s2, _ := SignPricebook(b2, priv2, priv1)

	archive, err := NewArchive(origin, KeySetJSON([]ed25519.PublicKey{pub2, pub1}, nil), s1, s2)
	if err != nil {
		t.Fatal(err)
	}
	acc := NewAcceptor(archive, nil, AcceptorOptions{})

	req1, err := BuildRequest(b1, []RequestLineInput{{Item: "api.call", Quantity: "20"}, {Item: "priority.tx", Quantity: "1"}}, BuildRequestOptions{EvaluatedAt: now})
	if err != nil {
		t.Fatal(err)
	}
	rec1, _ := Evaluate(b1, req1)
	rec1Digest := Digest(rec1)

	res, err := acc.AcceptDigest(Canonical(req1), rec1Digest, AcceptOptions{Now: checkAt})
	if err != nil || !res.Accepted || res.Total != "35" {
		t.Fatalf("expected accept, got %+v err=%v", res, err)
	}
	// Replay refused.
	replay, err := acc.AcceptDigest(Canonical(req1), rec1Digest, AcceptOptions{Now: checkAt})
	if err != nil || replay.Accepted || replay.Reason != "already_accepted" {
		t.Fatalf("expected already_accepted, got %+v err=%v", replay, err)
	}

	// Raise min_serial to withdraw serial 1 immediately.
	if err := archive.SetKeys(KeySetJSON([]ed25519.PublicKey{pub2, pub1}, map[string]int64{"default": 2})); err != nil {
		t.Fatal(err)
	}
	req1Again, _ := BuildRequest(b1, []RequestLineInput{{Item: "api.call", Quantity: "10"}}, BuildRequestOptions{EvaluatedAt: now})
	rec1Again, _ := Evaluate(b1, req1Again)
	revoked, err := acc.AcceptDigest(Canonical(req1Again), Digest(rec1Again), AcceptOptions{Now: checkAt})
	if err != nil || revoked.Accepted || revoked.FailedStep != 1 || revoked.Reason != "serial_revoked" {
		t.Fatalf("expected serial_revoked, got %+v err=%v", revoked, err)
	}

	// Serial 2 still accepted.
	req2, _ := BuildRequest(b2, []RequestLineInput{{Item: "api.call", Quantity: "10"}}, BuildRequestOptions{EvaluatedAt: now})
	rec2, _ := Evaluate(b2, req2)
	ok2, err := acc.AcceptDigest(Canonical(req2), Digest(rec2), AcceptOptions{Now: checkAt})
	if err != nil || !ok2.Accepted {
		t.Fatalf("expected serial 2 accepted, got %+v err=%v", ok2, err)
	}
}

func TestAcceptorUsageProfileConcurrencyAndMultiBook(t *testing.T) {
	pub, priv, _ := GenerateKeyPair()
	origin := "https://seller.example"
	now, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T10:00:00Z")
	checkAt := now.Add(5 * time.Minute)

	usd := makeSellerBody(t, 1, "", "", "USD", true)
	usdc := makeSellerBody(t, 1, "", "usdc", "USDC", true)
	sUSD, _ := SignPricebook(usd, priv)
	sUSDC, _ := SignPricebook(usdc, priv)

	archive, err := NewArchive(origin, KeySetJSON([]ed25519.PublicKey{pub}, nil), sUSD, sUSDC)
	if err != nil {
		t.Fatal(err)
	}
	acc := NewAcceptor(archive, NewMemoryStore(), AcceptorOptions{})

	// Missing BuyerID fails for usage receipt.
	reqNoBuyer, _ := BuildRequest(usd, []RequestLineInput{{Item: "tokens", Quantity: "600"}}, BuildRequestOptions{EvaluatedAt: now})
	recNoBuyer, _ := Evaluate(usd, reqNoBuyer)
	nb, err := acc.AcceptDigest(Canonical(reqNoBuyer), Digest(recNoBuyer), AcceptOptions{Now: checkAt})
	if err != nil || nb.Accepted || nb.Reason != "buyer_required" {
		t.Fatalf("expected buyer_required, got %+v err=%v", nb, err)
	}

	// Cap adds nothing to prior usage.
	capReq, _ := BuildRequest(usd, []RequestLineInput{{Item: "tokens", Quantity: "600"}}, BuildRequestOptions{Mode: "cap", EvaluatedAt: now})
	capRec, _ := Evaluate(usd, capReq)
	capRes, err := acc.Accept(Canonical(capReq), Canonical(capRec), AcceptOptions{BuyerID: "b1", Now: checkAt})
	if err != nil || !capRes.Accepted {
		t.Fatalf("expected cap accepted, got %+v err=%v", capRes, err)
	}
	u0, _ := acc.PriorUsage("b1", "", nil, checkAt)
	if len(u0) != 0 {
		t.Fatalf("expected empty usage after cap, got %v", u0)
	}

	// Concurrent split order across USD & USDC books assuming prior=0: strictly one succeeds.
	r1, _ := BuildRequest(usd, []RequestLineInput{{Item: "tokens", Quantity: "600"}}, BuildRequestOptions{EvaluatedAt: now})
	r2, _ := BuildRequest(usdc, []RequestLineInput{{Item: "tokens", Quantity: "600"}}, BuildRequestOptions{EvaluatedAt: now})
	d1, _ := Evaluate(usd, r1)
	d2, _ := Evaluate(usdc, r2)

	results := make([]*AcceptResult, 2)
	var wg sync.WaitGroup
	wg.Add(2)
	go func() {
		defer wg.Done()
		results[0], _ = acc.AcceptDigest(Canonical(r1), Digest(d1), AcceptOptions{BuyerID: "b1", Now: checkAt})
	}()
	go func() {
		defer wg.Done()
		results[1], _ = acc.AcceptDigest(Canonical(r2), Digest(d2), AcceptOptions{BuyerID: "b1", Now: checkAt})
	}()
	wg.Wait()

	accepted, step6Fail := 0, 0
	for _, r := range results {
		if r.Accepted {
			accepted++
		} else if r.FailedStep == 6 {
			step6Fail++
		}
	}
	if accepted != 1 || step6Fail != 1 {
		t.Fatalf("expected 1 accepted & 1 step-6 failure under concurrency, got %+v %+v", results[0], results[1])
	}

	// Follow-up in USDC book with prior=600 succeeds and reaches 1200.
	r3, _ := BuildRequest(usdc, []RequestLineInput{{Item: "tokens", Quantity: "600", PriorQuantity: "600"}}, BuildRequestOptions{EvaluatedAt: now})
	d3, _ := Evaluate(usdc, r3)
	d3Digest := Digest(d3)
	res3, err := acc.AcceptDigest(Canonical(r3), d3Digest, AcceptOptions{BuyerID: "b1", Now: checkAt})
	if err != nil || !res3.Accepted || res3.Book != "usdc" {
		t.Fatalf("expected r3 accepted in usdc, got %+v err=%v", res3, err)
	}
	// Replaying r3 returns already_accepted even after usage shifted.
	rep3, err := acc.AcceptDigest(Canonical(r3), d3Digest, AcceptOptions{BuyerID: "b1", Now: checkAt})
	if err != nil || rep3.Accepted || rep3.Reason != "already_accepted" {
		t.Fatalf("expected already_accepted on usage replay, got %+v err=%v", rep3, err)
	}
	uFinal, _ := acc.PriorUsage("b1", "", nil, checkAt)
	if uFinal["tokens"] != "1200" {
		t.Fatalf("expected tokens=1200, got %v", uFinal)
	}
}

func TestAcceptorEntitlementsAndLoadArchiveDir(t *testing.T) {
	pub, priv, _ := GenerateKeyPair()
	origin := "https://seller.example"
	now, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T10:00:00Z")
	checkAt := now.Add(5 * time.Minute)
	proof := "sha256:" + strings.Repeat("c", 64)

	body := makeSellerBody(t, 1, "", "", "USD", false)
	signed, _ := SignPricebook(body, priv)

	dir := t.TempDir()
	wk := filepath.Join(dir, ".well-known")
	if err := os.MkdirAll(wk, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(wk, "pricebook-keys.json"), KeySetJSON([]ed25519.PublicKey{pub}, nil), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(wk, "pricebook.json"), signed, 0o644); err != nil {
		t.Fatal(err)
	}

	archive, err := LoadArchiveDir(origin, dir, "")
	if err != nil {
		t.Fatal(err)
	}
	req, _ := BuildRequest(body, []RequestLineInput{{Item: "api.call", Quantity: "20"}}, BuildRequestOptions{
		EvaluatedAt: now,
		Claims:      []ClaimInput{{ID: "partner", ProofDigest: proof}},
	})
	rec, _ := Evaluate(body, req)

	noCb, err := NewAcceptor(archive, nil, AcceptorOptions{}).AcceptDigest(Canonical(req), Digest(rec), AcceptOptions{Now: checkAt})
	if err != nil || noCb.Accepted || noCb.Reason != "entitlement_unverified" {
		t.Fatalf("expected entitlement_unverified, got %+v err=%v", noCb, err)
	}

	okAcc := NewAcceptor(archive, nil, AcceptorOptions{
		VerifyEntitlement: func(id, pd string, _ *Entitlement) bool { return id == "partner" && pd == proof },
	})
	okRes, err := okAcc.AcceptDigest(Canonical(req), Digest(rec), AcceptOptions{Now: checkAt})
	if err != nil || !okRes.Accepted {
		t.Fatalf("expected accepted with entitlement, got %+v err=%v", okRes, err)
	}
}
