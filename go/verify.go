// Signed files, key sets and verification (SPEC sections 5 and 6).

package pricebook

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"regexp"
)

var (
	reAlg   = regexp.MustCompile(`^[A-Za-z0-9-]{1,32}$`)
	reKeyID = regexp.MustCompile(`^[A-Za-z0-9_-]{43}$`)
	reB64   = regexp.MustCompile(`^[A-Za-z0-9_-]+$`)
)

// maxSigChars is the longest sig member a file may hold (SPEC 5.1).
const maxSigChars = 131072

// sigContext is the line that precedes the canonical body in the signed
// bytes (SPEC 5.2).
const sigContext = "pricebook.md/0.2/pricebook\n"

// decodeCanonicalB64 decodes unpadded base64url and refuses any spelling that
// is not the canonical one for the decoded bytes.
func decodeCanonicalB64(s string) ([]byte, bool) {
	b, err := base64.RawURLEncoding.Strict().DecodeString(s)
	if err != nil {
		return nil, false
	}
	if base64.RawURLEncoding.EncodeToString(b) != s {
		return nil, false
	}
	return b, true
}

// KeySet maps a key id (RFC 7638 thumbprint) to an Ed25519 public key.
type KeySet map[string]ed25519.PublicKey

// ParseKeySetBytes reads the bytes of a key set file (SPEC 5.3). A failure of
// the strict profile has the reason section 3.1 gives it.
func ParseKeySetBytes(b []byte) (KeySet, *Refusal) {
	v, r := Parse(b)
	if r != nil {
		return nil, r
	}
	return ParseKeySet(v)
}

// ParseKeySet reads a key set that has already been parsed (SPEC 5.3).
func ParseKeySet(v *Value) (KeySet, *Refusal) {
	if _, r := MinSerials(v); r != nil {
		return nil, r
	}
	return parseKeys(v)
}

// MinSerials reads a key set's min_serial (SPEC 5.3): book name to the lowest
// serial still in force. A key set without one gives an empty map.
func MinSerials(v *Value) (map[string]int64, *Refusal) {
	bad := func(d string) (map[string]int64, *Refusal) { return nil, refuse("keys_invalid", d) }
	if v == nil || v.K != KObj {
		return bad("key set is not an object")
	}
	out := map[string]int64{}
	mv := v.Get("min_serial")
	if mv == nil {
		return out, nil
	}
	if mv.K != KObj || len(mv.O) > 64 {
		return bad("min_serial is not an object of at most 64 members")
	}
	for _, m := range mv.O {
		if !reBook.MatchString(m.Name) {
			return bad("min_serial: a key is not a book name")
		}
		if m.Val.K != KInt || m.Val.I < 1 || m.Val.I > MaxSafe {
			return bad("min_serial: a value is not an integer from 1 to 2^53 - 1")
		}
		out[m.Name] = m.Val.I
	}
	return out, nil
}

func parseKeys(v *Value) (KeySet, *Refusal) {
	bad := func(d string) (KeySet, *Refusal) { return nil, refuse("keys_invalid", d) }
	if v == nil || v.K != KObj {
		return bad("key set is not an object")
	}
	kv := v.Get("keys")
	if kv == nil || kv.K != KArr {
		return bad("keys is not an array")
	}
	ks := KeySet{}
	for _, k := range kv.A {
		if k.K != KObj {
			return bad("key is not an object")
		}
		kty, crv := k.Get("kty"), k.Get("crv")
		if kty == nil || kty.K != KStr || kty.S != "OKP" || crv == nil || crv.K != KStr || crv.S != "Ed25519" {
			continue
		}
		// Rule 1: 43 base64url characters, the canonical spelling of 32 bytes.
		x := k.Get("x")
		if x == nil || x.K != KStr || !reKeyID.MatchString(x.S) {
			return bad("Ed25519 key: x is not 43 base64url characters")
		}
		pub, ok := decodeCanonicalB64(x.S)
		if !ok || len(pub) != 32 {
			return bad("Ed25519 key: x is not the canonical spelling of 32 bytes")
		}
		// Rule 2: the bytes decode to a point by RFC 8032 section 5.1.3.
		pt, ok := decodePoint(pub)
		if !ok {
			return bad("Ed25519 key: x does not decode to a point")
		}
		// Rule 3: not a point of small order.
		if pt.smallOrder() {
			return bad("Ed25519 key: point of small order")
		}
		h := sha256.Sum256([]byte(`{"crv":"Ed25519","kty":"OKP","x":"` + x.S + `"}`))
		ks[base64.RawURLEncoding.EncodeToString(h[:])] = ed25519.PublicKey(pub)
	}
	return ks, nil
}

// validEd25519 applies the four rules of SPEC 5.2 to one signature entry.
// pub has already passed the key rules of 5.3.
func validEd25519(pub ed25519.PublicKey, msg []byte, sigB64 string) bool {
	// Rule 1: the canonical base64url spelling of exactly 64 bytes.
	sig, ok := decodeCanonicalB64(sigB64)
	if !ok || len(sig) != 64 {
		return false
	}
	// Rule 2: S is below the group order.
	if littleEndian(sig[32:]).Cmp(groupL) >= 0 {
		return false
	}
	// Rule 4: R is not a point of small order. An R that does not decode
	// cannot satisfy rule 3 either.
	r, ok := decodePoint(sig[:32])
	if !ok || r.smallOrder() {
		return false
	}
	// Rule 3: crypto/ed25519 computes [S]B - [k]A, encodes it and compares
	// the 32 bytes with R. It does not multiply by the cofactor.
	return ed25519.Verify(pub, msg, sig)
}

type sigEntry struct{ alg, keyID, sig string }

// Verified is what a successful verification yields.
type Verified struct {
	Body   *Body
	Digest string
	KeyID  string
}

// Verify implements SPEC section 6 for a key set given as the bytes of the
// key set file. origin, book and pin are optional (nil). book is the book the
// file was fetched as (SPEC 4.8).
func Verify(file, keySet []byte, origin, book, pin *string) (*Verified, *Refusal) {
	return verify(file, func() (*Value, *Refusal) { return Parse(keySet) }, origin, book, pin)
}

// VerifyParsed is Verify for a key set that the caller has already parsed
// under the strict profile.
func VerifyParsed(file []byte, keySet *Value, origin, book, pin *string) (*Verified, *Refusal) {
	return verify(file, func() (*Value, *Refusal) { return keySet, nil }, origin, book, pin)
}

func verify(file []byte, keySet func() (*Value, *Refusal), origin, book, pin *string) (*Verified, *Refusal) {
	// 1. The bytes parse under the strict profile.
	v, r := Parse(file)
	if r != nil {
		return nil, r
	}
	// 2. The bytes are the canonical form of the parsed value.
	if !bytes.Equal(Canonical(v), file) {
		return nil, refuse("non_canonical", "file bytes are not the canonical form")
	}
	// 3. The value is a file as in 5.1 and its body is valid.
	if v.K != KObj || len(v.O) != 2 || v.Get("pricebook") == nil || v.Get("signatures") == nil {
		return nil, refuse("schema_invalid", "file is not {pricebook, signatures}")
	}
	sv := v.Get("signatures")
	if sv.K != KArr || len(sv.A) < 1 || len(sv.A) > 8 {
		return nil, refuse("schema_invalid", "signatures is not an array of 1 to 8 entries")
	}
	var sigs []sigEntry
	for _, s := range sv.A {
		if s.K != KObj || len(s.O) != 3 {
			return nil, refuse("schema_invalid", "signature entry does not have exactly three members")
		}
		a, k, g := s.Get("alg"), s.Get("key_id"), s.Get("sig")
		if a == nil || k == nil || g == nil || a.K != KStr || k.K != KStr || g.K != KStr ||
			!reAlg.MatchString(a.S) || !reKeyID.MatchString(k.S) ||
			!reB64.MatchString(g.S) || len(g.S) > maxSigChars {
			return nil, refuse("schema_invalid", "signature entry member is malformed")
		}
		sigs = append(sigs, sigEntry{a.S, k.S, g.S})
	}
	body, r := ValidateBody(v.Get("pricebook"))
	if r != nil {
		return nil, r
	}
	// 4. The origin the key set came from.
	if origin != nil && body.Origin != *origin {
		return nil, refuse("origin_mismatch", body.Origin+" is not "+*origin)
	}
	// 5. The book the file was fetched as.
	if book != nil && body.Book != *book {
		return nil, refuse("book_mismatch", body.Book+" is not "+*book)
	}
	// 6. The pinned digest.
	if pin != nil && body.Digest != *pin {
		return nil, refuse("digest_mismatch", body.Digest+" is not "+*pin)
	}
	// 7. The key set.
	kv, r := keySet()
	if r != nil {
		return nil, r
	}
	ks, r := ParseKeySet(kv)
	if r != nil {
		return nil, r
	}
	floors, _ := MinSerials(kv)
	// 8. Ed25519 entries that name a key in the set.
	var cands []sigEntry
	for _, s := range sigs {
		if s.alg != "Ed25519" {
			continue
		}
		if _, ok := ks[s.keyID]; ok {
			cands = append(cands, s)
		}
	}
	if len(cands) == 0 {
		return nil, refuse("no_trusted_signature", "no Ed25519 entry names a key in the set")
	}
	// 9. The first of those that is valid by 5.2.
	msg := append([]byte(sigContext), Canonical(body.V)...)
	for _, s := range cands {
		if validEd25519(ks[s.keyID], msg, s.sig) {
			// 10. The serial is not below the key set's min_serial for its book.
			if floor, ok := floors[body.Book]; ok && body.Serial < floor {
				return nil, refuse("serial_revoked", "serial is below min_serial")
			}
			return &Verified{Body: body, Digest: body.Digest, KeyID: s.keyID}, nil
		}
	}
	return nil, refuse("signature_invalid", "no candidate signature is valid")
}
