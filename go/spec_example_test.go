// Tests written from the text of SPEC.md, independent of the vectors.

package pricebook

import (
	"crypto/ed25519"
	"encoding/base64"
	"math/big"
	"testing"
)

// Built from the text of SPEC section 15 only. Checks the arithmetic the
// section states.
func TestWorkedExample(t *testing.T) {
	body := `{"spec":"pricebook.md/0.1","seller":{"origin":"https://acme.example"},"serial":1,
"valid_from":"2026-01-01T00:00:00Z","valid_until":"2027-01-01T00:00:00Z","quote_ttl_seconds":900,
"asset":{"code":"USD","scale":2},
"items":[
 {"id":"attest.call","model":"graduated","per":"1000","bands":[{"up_to":"1000","amount":"500"},{"up_to":"10000","amount":"350"},{"up_to":null,"amount":"200"}]},
 {"id":"sandbox.second","model":"per_unit","per":"100000","amount":"25","minimum_quantity":"60"},
 {"id":"priority.tx","model":"fixed","amount":"25"}],
"entitlements":[{"id":"partner","discount_bps":1500,"items":["attest.call","sandbox.second"]}]}`
	bv, r := Parse([]byte(body))
	if r != nil {
		t.Fatal(r)
	}
	b, r := ValidateBody(bv)
	if r != nil {
		t.Fatal(r)
	}
	req := `{"spec":"pricebook.md/0.1","pricebook_digest":"` + b.Digest + `","asset":"USD",
"evaluated_at":"2026-06-01T00:00:00Z","nonce":"AAAAAAAAAAAAAAAAAAAAAA","mode":"final",
"lines":[{"item":"attest.call","quantity":"2500"},{"item":"sandbox.second","quantity":"6000"},{"item":"priority.tx","quantity":"1"}],
"entitlements":[{"id":"partner","proof_digest":"sha256:0000000000000000000000000000000000000000000000000000000000000000"}]}`
	rv, r := Parse([]byte(req))
	if r != nil {
		t.Fatal(r)
	}
	rec, r := Evaluate(bv, rv)
	if r != nil {
		t.Fatal(r)
	}
	t.Log(string(Canonical(rec)))
	if rec.Get("total").S != "898" {
		t.Fatalf("total %s", rec.Get("total").S)
	}
	want := [][3]string{{"1025", "154", "871"}, {"2", "0", "2"}, {"25", "0", "25"}}
	for i, l := range rec.Get("lines").A {
		if l.Get("gross").S != want[i][0] || l.Get("discount").S != want[i][1] || l.Get("net").S != want[i][2] {
			t.Errorf("line %d: %s", i, Canonical(l))
		}
	}
	if rec.Get("expires_at").S != "2026-06-01T00:15:00Z" {
		t.Errorf("expires_at %s", rec.Get("expires_at").S)
	}
}

// The curve arithmetic is checked against facts that follow from the curve
// equation and RFC 8032, not against any library.
func TestCurveChecks(t *testing.T) {
	enc := func(y *big.Int, sign byte) []byte {
		b := make([]byte, 32)
		for i, c := range y.FillBytes(make([]byte, 32)) {
			b[31-i] = c
		}
		b[31] |= sign << 7
		return b
	}
	pMinus1 := new(big.Int).Sub(fieldP, big.NewInt(1))
	// (0, 1) is the identity, (0, -1) has order 2, (+-sqrt(-1), 0) have order 4.
	for _, b := range [][]byte{enc(big.NewInt(1), 0), enc(pMinus1, 0), enc(big.NewInt(0), 0), enc(big.NewInt(0), 1)} {
		pt, ok := decodePoint(b)
		if !ok || !pt.smallOrder() {
			t.Errorf("%x: want a point of small order", b)
		}
	}
	// x = 0 with the sign bit set, and y >= p, are refused.
	for _, b := range [][]byte{enc(big.NewInt(1), 1), enc(pMinus1, 1), enc(fieldP, 0), enc(new(big.Int).Add(fieldP, big.NewInt(1)), 0)} {
		if _, ok := decodePoint(b); ok {
			t.Errorf("%x: want refusal", b)
		}
	}
	// The base point has y = 4/5 and positive x, is not of small order, and
	// has order L.
	y := new(big.Int).ModInverse(big.NewInt(5), fieldP)
	y.Mul(y, big.NewInt(4)).Mod(y, fieldP)
	base, ok := decodePoint(enc(y, 0))
	if !ok || base.smallOrder() {
		t.Fatal("base point")
	}
	if !base.scalarMult(groupL).isIdentity() {
		t.Error("[L]B is not the identity")
	}
	if base.scalarMult(new(big.Int).Sub(groupL, big.NewInt(1))).isIdentity() {
		t.Error("[L-1]B is the identity")
	}
	// A key made by crypto/ed25519 decodes and is not of small order.
	pub, priv, _ := ed25519.GenerateKey(nil)
	pt, ok := decodePoint(pub)
	if !ok || pt.smallOrder() {
		t.Error("generated key refused")
	}
	msg := []byte("m")
	sig := ed25519.Sign(priv, msg)
	if !validEd25519(pub, msg, base64.RawURLEncoding.EncodeToString(sig)) {
		t.Error("good signature refused")
	}
	// S + L is the same scalar modulo L and must be refused.
	s := littleEndian(sig[32:])
	s.Add(s, groupL)
	bad := append([]byte{}, sig[:32]...)
	bad = append(bad, enc(s, 0)...)
	if validEd25519(pub, msg, base64.RawURLEncoding.EncodeToString(bad)) {
		t.Error("S + L accepted")
	}
}

// SPEC 4: the latest expires_at, 9999-01-30T23:59:58Z, is the latest
// evaluated_at (one second before the latest valid_until) plus the longest
// quote_ttl_seconds. It falls in year 9999, which no input may use.
func TestLatestExpiresAt(t *testing.T) {
	body := `{"spec":"pricebook.md/0.1","seller":{"origin":"https://acme.example"},"serial":1,
"valid_from":"9998-01-01T00:00:00Z","valid_until":"9998-12-31T23:59:59Z","quote_ttl_seconds":2592000,
"asset":{"code":"USD","scale":2},"items":[{"id":"x","model":"fixed","amount":"1"}]}`
	bv, r := Parse([]byte(body))
	if r != nil {
		t.Fatal(r)
	}
	b, r := ValidateBody(bv)
	if r != nil {
		t.Fatal(r)
	}
	req := `{"spec":"pricebook.md/0.1","pricebook_digest":"` + b.Digest + `","asset":"USD",
"evaluated_at":"9998-12-31T23:59:58Z","nonce":"AAAAAAAAAAAAAAAAAAAAAA","mode":"final",
"lines":[{"item":"x","quantity":"1"}]}`
	rv, r := Parse([]byte(req))
	if r != nil {
		t.Fatal(r)
	}
	rec, r := Evaluate(bv, rv)
	if r != nil {
		t.Fatal(r)
	}
	if got := rec.Get("expires_at").S; got != "9999-01-30T23:59:58Z" {
		t.Errorf("expires_at %s", got)
	}
	if validTimestamp("9999-01-01T00:00:00Z") {
		t.Error("year 9999 accepted as an input timestamp")
	}
}

// SPEC 9.4: a receipt is read with a 2,097,152-byte limit; every other
// document keeps the 1,048,576-byte limit of 3.1.
func TestReceiptSizeLimit(t *testing.T) {
	doc := func(n int) []byte {
		b := make([]byte, n)
		b[0], b[n-1] = '"', '"'
		for i := 1; i < n-1; i++ {
			b[i] = 'a'
		}
		return b
	}
	if _, r := Parse(doc(MaxBytes + 1)); r == nil || r.Reason != "too_large" {
		t.Errorf("Parse over 1 MiB: %v", r)
	}
	if _, r := ParseReceipt(doc(MaxBytes + 1)); r != nil {
		t.Errorf("ParseReceipt over 1 MiB: %v", r)
	}
	if _, r := ParseReceipt(doc(MaxReceiptBytes)); r != nil {
		t.Errorf("ParseReceipt at 2 MiB: %v", r)
	}
	if _, r := ParseReceipt(doc(MaxReceiptBytes + 1)); r == nil || r.Reason != "too_large" {
		t.Errorf("ParseReceipt over 2 MiB: %v", r)
	}
}
