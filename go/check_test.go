package pricebook

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func loadAcme(t *testing.T) (pb, keys, req, rec []byte, recDigest, pinDigest string) {
	t.Helper()
	dir := filepath.Join("..", "examples", "acme")
	must := func(name string) []byte {
		b, err := os.ReadFile(filepath.Join(dir, name))
		if err != nil {
			t.Fatal(err)
		}
		return b
	}
	pb = must("pricebook.json")
	keys = must("pricebook-keys.json")
	req = must("request.json")
	rec = must("receipt.json")
	recDigest = strings.TrimSpace(string(must("receipt.digest")))
	pin, ref := ParsePin(must("PRICEBOOK.md"))
	if ref != nil {
		t.Fatal(ref)
	}
	return pb, keys, req, rec, recDigest, pin.Digest
}

func TestCheckReceiptAllSteps(t *testing.T) {
	pb, keys, req, rec, recDigest, pinDigest := loadAcme(t)
	origin := "https://acme.example"
	liveAt, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T18:20:00Z")

	// Bytes and digest both produce incomplete (entitlement + prior usage outstanding).
	for _, claimed := range [][]byte{rec, []byte(recDigest)} {
		out, err := CheckReceipt(pb, keys, req, claimed, CheckOptions{
			Origin: &origin,
			Pin:    &pinDigest,
			Now:    liveAt,
		})
		if err != nil {
			t.Fatal(err)
		}
		if out.Result != "incomplete" || !out.Recomputes || out.Total != "898" || out.ReceiptDigest != recDigest {
			t.Fatalf("unexpected check result: %+v", out)
		}
		if len(out.Outstanding) != 2 {
			t.Fatalf("expected 2 outstanding checks, got %+v", out.Outstanding)
		}
	}

	// Supplying entitlement verifier + prior=0 makes it hold.
	holds, err := CheckReceiptDigest(pb, keys, req, recDigest, CheckOptions{
		Origin: &origin,
		Pin:    &pinDigest,
		Now:    liveAt,
		Prior:  map[string]string{"attest.call": "0"},
		VerifyEntitlement: func(id, proof string, ent *Entitlement) bool {
			return id == "partner" && strings.HasPrefix(proof, "sha256:") && ent.Bps == 1500
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	if holds.Result != "holds" || len(holds.Outstanding) != 0 {
		t.Fatalf("expected holds, got %+v", holds)
	}

	// Step 1: wrong origin.
	wrong := "https://other.example"
	s1, err := CheckReceipt(pb, keys, req, rec, CheckOptions{Origin: &wrong, Pin: &pinDigest, Now: liveAt})
	if err != nil || s1.Result != "failed" || s1.FailedStep != 1 || s1.Reason != "origin_mismatch" {
		t.Fatalf("expected step 1 origin_mismatch, got %+v err=%v", s1, err)
	}

	// Step 3: wrong digest.
	s3, err := CheckReceiptDigest(pb, keys, req, "sha256:"+strings.Repeat("0", 64), CheckOptions{Origin: &origin, Now: liveAt})
	if err != nil || s3.Result != "failed" || s3.FailedStep != 3 {
		t.Fatalf("expected step 3 failure, got %+v err=%v", s3, err)
	}

	// Step 4: expired & historical.
	expiredAt, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T18:25:00Z")
	s4, err := CheckReceipt(pb, keys, req, rec, CheckOptions{Origin: &origin, Now: expiredAt})
	if err != nil || s4.Result != "failed" || s4.FailedStep != 4 {
		t.Fatalf("expected step 4 failure, got %+v err=%v", s4, err)
	}
	hist, err := CheckReceipt(pb, keys, req, rec, CheckOptions{Origin: &origin, Historical: true})
	if err != nil || hist.Result != "incomplete" || hist.Live != nil {
		t.Fatalf("expected historical incomplete, got %+v err=%v", hist, err)
	}

	// Step 5: entitlement denied.
	s5, err := CheckReceiptDigest(pb, keys, req, recDigest, CheckOptions{
		Origin:            &origin,
		Now:               liveAt,
		Prior:             map[string]string{"attest.call": "0"},
		VerifyEntitlement: func(string, string, *Entitlement) bool { return false },
	})
	if err != nil || s5.Result != "failed" || s5.FailedStep != 5 {
		t.Fatalf("expected step 5 failure, got %+v err=%v", s5, err)
	}

	// Step 6: wrong prior usage.
	s6, err := CheckReceiptDigest(pb, keys, req, recDigest, CheckOptions{
		Origin:            &origin,
		Now:               liveAt,
		Prior:             map[string]string{"attest.call": "5000"},
		VerifyEntitlement: func(string, string, *Entitlement) bool { return true },
	})
	if err != nil || s6.Result != "failed" || s6.FailedStep != 6 {
		t.Fatalf("expected step 6 failure, got %+v err=%v", s6, err)
	}
}
