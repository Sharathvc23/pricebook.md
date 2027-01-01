package pricebook

import (
	"bytes"
	"crypto/ed25519"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestSellerMuxStaticAcceptReplayAndUsage(t *testing.T) {
	pub, priv, _ := GenerateKeyPair()
	origin := "https://seller.example"
	now, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T10:00:00Z")
	checkAt := now.Add(5 * time.Minute)

	body := makeSellerBody(t, 1, "", "", "USD", true)
	signed, _ := SignPricebook(body, priv)
	keys := KeySetJSON([]ed25519.PublicKey{pub}, nil)
	pin, _ := RenderPin(body, origin+"/.well-known/pricebook.json")

	dir := t.TempDir()
	wk := filepath.Join(dir, ".well-known")
	if err := os.MkdirAll(wk, 0o755); err != nil {
		t.Fatal(err)
	}
	_ = os.WriteFile(filepath.Join(wk, "pricebook.json"), signed, 0o644)
	_ = os.WriteFile(filepath.Join(wk, "pricebook-keys.json"), keys, 0o644)
	_ = os.WriteFile(filepath.Join(dir, "PRICEBOOK.md"), pin, 0o644)

	archive, err := LoadArchiveDir(origin, dir, "")
	if err != nil {
		t.Fatal(err)
	}
	acc := NewAcceptor(archive, nil, AcceptorOptions{})
	mux := SellerMux(dir, acc, HTTPHandlerOptions{
		BuyerFromRequest: func(r *http.Request) string { return r.Header.Get("X-Buyer-Id") },
		Now:              func() time.Time { return checkAt },
	})
	ts := httptest.NewServer(mux)
	defer ts.Close()

	// Static files serve exact raw bytes + CORS + Cache-Control: no-transform.
	resp, err := http.Get(ts.URL + "/.well-known/pricebook.json")
	if err != nil {
		t.Fatal(err)
	}
	gotBytes, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != 200 || !bytes.Equal(gotBytes, signed) || resp.Header.Get("Access-Control-Allow-Origin") != "*" || resp.Header.Get("Cache-Control") != "no-transform" {
		t.Fatalf("unexpected static response: status=%d headers=%v", resp.StatusCode, resp.Header)
	}

	// Default book path is 404.
	r404, _ := http.Get(ts.URL + "/.well-known/pricebook/default.json")
	r404.Body.Close()
	if r404.StatusCode != 404 {
		t.Fatalf("expected 404 for default.json, got %d", r404.StatusCode)
	}

	// POST /orders accepts valid receipt digest.
	reqV, _ := BuildRequest(body, []RequestLineInput{{Item: "tokens", Quantity: "600"}}, BuildRequestOptions{EvaluatedAt: now})
	recV, _ := Evaluate(body, reqV)
	payload := fmtJSON(t, map[string]any{
		"request":        json.RawMessage(Canonical(reqV)),
		"receipt_digest": Digest(recV),
	})

	postOrder := func() *http.Response {
		req, _ := http.NewRequest(http.MethodPost, ts.URL+"/orders", bytes.NewReader(payload))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Buyer-Id", "alice")
		res, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		return res
	}

	okRes := postOrder()
	var okBody map[string]any
	_ = json.NewDecoder(okRes.Body).Decode(&okBody)
	okRes.Body.Close()
	if okRes.StatusCode != 200 || okBody["accepted"] != true || okBody["total"] != "300" {
		t.Fatalf("expected 200 accepted, got %d %v", okRes.StatusCode, okBody)
	}

	// Replay -> 409 Conflict.
	repRes := postOrder()
	var repBody map[string]any
	_ = json.NewDecoder(repRes.Body).Decode(&repBody)
	repRes.Body.Close()
	if repRes.StatusCode != 409 || repBody["reason"] != "already_accepted" {
		t.Fatalf("expected 409 already_accepted, got %d %v", repRes.StatusCode, repBody)
	}

	// GET /usage -> tokens=600.
	uReq, _ := http.NewRequest(http.MethodGet, ts.URL+"/usage", nil)
	uReq.Header.Set("X-Buyer-Id", "alice")
	uRes, err := http.DefaultClient.Do(uReq)
	if err != nil {
		t.Fatal(err)
	}
	var uBody struct {
		BuyerID string            `json:"buyer_id"`
		Usage   map[string]string `json:"usage"`
	}
	_ = json.NewDecoder(uRes.Body).Decode(&uBody)
	uRes.Body.Close()
	if uRes.StatusCode != 200 || uBody.BuyerID != "alice" || uBody.Usage["tokens"] != "600" {
		t.Fatalf("unexpected usage response: %d %+v", uRes.StatusCode, uBody)
	}
}

func fmtJSON(t *testing.T, v any) []byte {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func TestHTTPSecurityHardening(t *testing.T) {
	pub, priv, _ := GenerateKeyPair()
	origin := "https://seller.example"
	now, _ := time.Parse("2006-01-02T15:04:05Z", "2027-01-05T10:00:00Z")
	checkAt := now.Add(5 * time.Minute)

	body := makeSellerBody(t, 1, "", "", "USD", true)
	signed, _ := SignPricebook(body, priv)
	keys := KeySetJSON([]ed25519.PublicKey{pub}, nil)

	dir := t.TempDir()
	wk := filepath.Join(dir, ".well-known")
	if err := os.MkdirAll(wk, 0o755); err != nil {
		t.Fatal(err)
	}
	_ = os.WriteFile(filepath.Join(wk, "pricebook.json"), signed, 0o644)
	_ = os.WriteFile(filepath.Join(wk, "pricebook-keys.json"), keys, 0o644)
	_ = os.WriteFile(filepath.Join(dir, "pricebook.private.json"), []byte(`{"secret":true}`), 0o644)

	archive, err := LoadArchiveDir(origin, dir, "")
	if err != nil {
		t.Fatal(err)
	}
	acc := NewAcceptor(archive, nil, AcceptorOptions{})

	// Default options: no BuyerFromRequest, no CORSOrigin.
	mux := SellerMux(dir, acc, HTTPHandlerOptions{Now: func() time.Time { return checkAt }})
	ts := httptest.NewServer(mux)
	defer ts.Close()

	// 1. Static files have wildcard CORS; API endpoints omit CORS by default.
	sRes, err := http.Get(ts.URL + "/.well-known/pricebook.json")
	if err != nil {
		t.Fatal(err)
	}
	sRes.Body.Close()
	if sRes.StatusCode != 200 || sRes.Header.Get("Access-Control-Allow-Origin") != "*" {
		t.Fatalf("expected static CORS *, got status=%d cors=%q", sRes.StatusCode, sRes.Header.Get("Access-Control-Allow-Origin"))
	}

	// 2. Fail-closed buyer auth: /usage?buyer_id=alice -> 401; body buyer_id ignored -> 422 buyer_required.
	uRes, err := http.Get(ts.URL + "/usage?buyer_id=alice")
	if err != nil {
		t.Fatal(err)
	}
	uRes.Body.Close()
	if uRes.StatusCode != 401 || uRes.Header.Get("Access-Control-Allow-Origin") != "" {
		t.Fatalf("expected 401 without API CORS, got status=%d cors=%q", uRes.StatusCode, uRes.Header.Get("Access-Control-Allow-Origin"))
	}

	reqV, _ := BuildRequest(body, []RequestLineInput{{Item: "tokens", Quantity: "600"}}, BuildRequestOptions{EvaluatedAt: now})
	recV, _ := Evaluate(body, reqV)
	unauthPayload := fmtJSON(t, map[string]any{
		"request":        json.RawMessage(Canonical(reqV)),
		"receipt_digest": Digest(recV),
		"buyer_id":       "alice",
	})
	oRes, err := http.Post(ts.URL+"/orders", "application/json", bytes.NewReader(unauthPayload))
	if err != nil {
		t.Fatal(err)
	}
	var oBody map[string]any
	_ = json.NewDecoder(oRes.Body).Decode(&oBody)
	oRes.Body.Close()
	if oRes.StatusCode != 422 || oBody["reason"] != "buyer_required" || oRes.Header.Get("Access-Control-Allow-Origin") != "" {
		t.Fatalf("expected 422 buyer_required without CORS, got status=%d body=%v cors=%q", oRes.StatusCode, oBody, oRes.Header.Get("Access-Control-Allow-Origin"))
	}

	// Explicit opt-in CORSOrigin and AllowUnauthenticatedBuyer work when configured.
	optInMux := SellerMux(dir, acc, HTTPHandlerOptions{
		Now:                       func() time.Time { return checkAt },
		CORSOrigin:                "https://buyer.example",
		AllowUnauthenticatedBuyer: true,
	})
	rec := httptest.NewRecorder()
	optInMux.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/usage?buyer_id=alice", nil))
	if rec.Code != 200 || rec.Header().Get("Access-Control-Allow-Origin") != "https://buyer.example" {
		t.Fatalf("expected opt-in 200 with configured CORS, got %d %q", rec.Code, rec.Header().Get("Access-Control-Allow-Origin"))
	}

	// 3. Strict outer JSON rejects duplicate keys, floats, and null receipt with 400.
	badPayloads := []string{
		`{"request":{},"receipt_digest":"a","receipt_digest":"b"}`,
		`{"request":{"x":1.5},"receipt_digest":"sha256:0000"}`,
		`{"request":{},"receipt":null}`,
	}
	for _, raw := range badPayloads {
		res, err := http.Post(ts.URL+"/orders", "application/json", bytes.NewBufferString(raw))
		if err != nil {
			t.Fatal(err)
		}
		res.Body.Close()
		if res.StatusCode != 400 {
			t.Fatalf("expected 400 for %s, got %d", raw, res.StatusCode)
		}
	}

	// 4. Path traversal and non-public files -> 404.
	client := &http.Client{
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	for _, p := range []string{
		"/.well-known/pricebook/default.json",
		"/.well-known/pricebook/..%2fpricebook-keys.json",
		"/pricebook.private.json",
		"/.git/HEAD",
	} {
		res, err := client.Get(ts.URL + p)
		if err != nil {
			t.Fatal(err)
		}
		res.Body.Close()
		if res.StatusCode == 200 {
			t.Fatalf("unexpected 200 for non-public path %s", p)
		}
	}

	// 5. Oversized request body (> MaxAcceptBodyBytes) -> 413 Payload Too Large.
	big := bytes.Repeat([]byte("a"), MaxAcceptBodyBytes+1)
	bigRes, err := http.Post(ts.URL+"/orders", "application/json", bytes.NewReader(big))
	if err != nil {
		t.Fatal(err)
	}
	var bigBody map[string]any
	_ = json.NewDecoder(bigRes.Body).Decode(&bigBody)
	bigRes.Body.Close()
	if bigRes.StatusCode != http.StatusRequestEntityTooLarge || bigBody["reason"] != "too_large" {
		t.Fatalf("expected 413 too_large, got %d %v", bigRes.StatusCode, bigBody)
	}
}
