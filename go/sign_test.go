package pricebook

import (
	"crypto/ed25519"
	"testing"
)

func testBody(t *testing.T, raw string) *Value {
	t.Helper()
	v, ref := Parse([]byte(raw))
	if ref != nil {
		t.Fatalf("parse body: %v", ref)
	}
	return v
}

func TestSignAndDualRotation(t *testing.T) {
	pub1, priv1, err := GenerateKeyPair()
	if err != nil {
		t.Fatal(err)
	}
	pub2, priv2, err := GenerateKeyPair()
	if err != nil {
		t.Fatal(err)
	}
	origin := "https://seller.example"
	book := DefaultBook
	body := testBody(t, `{"spec":"pricebook.md/0.2","seller":{"origin":"https://seller.example","name":"Seller"},"serial":1,"valid_from":"2027-01-01T00:00:00Z","valid_until":"2027-02-01T00:00:00Z","quote_ttl_seconds":900,"asset":{"code":"USD","scale":2},"items":[{"id":"api.call","model":"per_unit","per":"10","amount":"5","unit":"call"}]}`)

	signed, ref := SignPricebook(body, priv2, priv1)
	if ref != nil {
		t.Fatalf("sign: %v", ref)
	}
	pinBytes, ref := RenderPin(body, origin+"/.well-known/pricebook.json")
	if ref != nil {
		t.Fatalf("render pin: %v", ref)
	}
	pin, ref := ParsePin(pinBytes)
	if ref != nil {
		t.Fatalf("parse pin: %v", ref)
	}

	v1, ref := Verify(signed, KeySetJSON([]ed25519.PublicKey{pub1}, nil), &origin, &book, &pin.Digest)
	if ref != nil || v1.KeyID != KeyID(pub1) {
		t.Fatalf("verify with key 1: v=%v ref=%v", v1, ref)
	}
	v2, ref := Verify(signed, KeySetJSON([]ed25519.PublicKey{pub2}, nil), &origin, &book, &pin.Digest)
	if ref != nil || v2.KeyID != KeyID(pub2) {
		t.Fatalf("verify with key 2: v=%v ref=%v", v2, ref)
	}
}
