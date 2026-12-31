// Publisher signing helpers (SPEC sections 2.1, 5.1, 5.2 and 5.3).

package pricebook

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"fmt"
)

// KeyID returns the RFC 7638 thumbprint of an Ed25519 public key (SPEC 5.3).
func KeyID(pub ed25519.PublicKey) string {
	x := base64.RawURLEncoding.EncodeToString(pub)
	h := sha256.Sum256([]byte(`{"crv":"Ed25519","kty":"OKP","x":"` + x + `"}`))
	return base64.RawURLEncoding.EncodeToString(h[:])
}

// PublicJWK returns the public JWK Value for an Ed25519 public key.
func PublicJWK(pub ed25519.PublicKey) *Value {
	return obj(
		"kty", Str("OKP"),
		"crv", Str("Ed25519"),
		"x", Str(base64.RawURLEncoding.EncodeToString(pub)),
	)
}

// KeySetJSON returns the canonical JSON bytes of a JWK Set holding pubs and
// an optional min_serial map (SPEC 5.3).
func KeySetJSON(pubs []ed25519.PublicKey, minSerial map[string]int64) []byte {
	keys := make([]*Value, 0, len(pubs))
	for _, pub := range pubs {
		keys = append(keys, PublicJWK(pub))
	}
	v := obj("keys", Arr(keys))
	if len(minSerial) > 0 {
		ms := &Value{K: KObj}
		for book, serial := range minSerial {
			ms.set(book, Int(serial))
		}
		v.set("min_serial", ms)
	}
	return Canonical(v)
}

// GenerateKeyPair creates a new Ed25519 key pair for signing pricebooks.
func GenerateKeyPair() (ed25519.PublicKey, ed25519.PrivateKey, error) {
	return ed25519.GenerateKey(rand.Reader)
}

// SignPricebook signs a valid pricebook body with one to eight Ed25519 private
// keys (pass both incoming and outgoing keys during rotation, SPEC 5.3) and
// returns the canonical signed file bytes.
func SignPricebook(bodyV *Value, keys ...ed25519.PrivateKey) ([]byte, *Refusal) {
	body, r := ValidateBody(bodyV)
	if r != nil {
		return nil, r
	}
	if len(keys) < 1 || len(keys) > 8 {
		return nil, refuse("schema_invalid", "signatures must have 1 to 8 entries")
	}
	msg := append([]byte(sigContext), Canonical(body.V)...)
	sigs := make([]*Value, 0, len(keys))
	for _, priv := range keys {
		if len(priv) != ed25519.PrivateKeySize {
			return nil, refuse("schema_invalid", "private key is not a 64-byte Ed25519 key")
		}
		pub := priv.Public().(ed25519.PublicKey)
		sig := ed25519.Sign(priv, msg)
		sigs = append(sigs, obj(
			"alg", Str("Ed25519"),
			"key_id", Str(KeyID(pub)),
			"sig", Str(base64.RawURLEncoding.EncodeToString(sig)),
		))
	}
	return Canonical(obj("pricebook", body.V, "signatures", Arr(sigs))), nil
}

// RenderPin returns a minimal PRICEBOOK.md front-matter pin block for bodyV
// published at url (SPEC 2.1), verified with ParsePin before returning.
func RenderPin(bodyV *Value, url string) ([]byte, *Refusal) {
	body, r := ValidateBody(bodyV)
	if r != nil {
		return nil, r
	}
	md := []byte(fmt.Sprintf(
		"---\npricebook_spec: \"%s\"\npricebook_url: \"%s\"\npricebook_digest: \"%s\"\n---\n",
		SpecID, url, body.Digest,
	))
	if _, r := ParsePin(md); r != nil {
		return nil, r
	}
	return md, nil
}
