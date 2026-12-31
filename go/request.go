// Quote request builder (SPEC section 7).

package pricebook

import (
	"crypto/rand"
	"encoding/base64"
	"errors"
	"fmt"
	"time"
)

// RequestLineInput describes one line of a quote request to build.
type RequestLineInput struct {
	Item          string
	Quantity      string
	PriorQuantity string // optional; only for graduated items under the usage profile
}

// ClaimInput describes an entitlement claim to include on a quote request.
type ClaimInput struct {
	ID          string
	ProofDigest string
}

// BuildRequestOptions configures optional fields on a built quote request.
type BuildRequestOptions struct {
	Mode        string    // "final" (default) or "cap"
	EvaluatedAt time.Time // zero means current UTC time
	Nonce       string    // empty generates 16 random bytes (base64url)
	Claims      []ClaimInput
}

// BuildRequest builds and validates a quote request against a valid pricebook body.
func BuildRequest(bodyV *Value, lines []RequestLineInput, opts BuildRequestOptions) (*Value, error) {
	body, ref := ValidateBody(bodyV)
	if ref != nil {
		return nil, ref
	}
	if len(lines) == 0 {
		return nil, errors.New("request needs at least one line")
	}
	mode := opts.Mode
	if mode == "" {
		mode = "final"
	}
	at := opts.EvaluatedAt
	if at.IsZero() {
		at = time.Now().UTC()
	}
	nonce := opts.Nonce
	if nonce == "" {
		raw := make([]byte, 16)
		if _, err := rand.Read(raw); err != nil {
			return nil, err
		}
		nonce = base64.RawURLEncoding.EncodeToString(raw)
	}

	lineVals := make([]*Value, 0, len(lines))
	for _, ln := range lines {
		if _, ok := body.ItemByID[ln.Item]; !ok {
			return nil, fmt.Errorf("pricebook has no item %q", ln.Item)
		}
		lv := obj("item", Str(ln.Item), "quantity", Str(ln.Quantity))
		if ln.PriorQuantity != "" {
			if !body.Usage {
				return nil, fmt.Errorf("prior_quantity given for %q, but pricebook does not have the usage profile", ln.Item)
			}
			lv.set("prior_quantity", Str(ln.PriorQuantity))
		}
		lineVals = append(lineVals, lv)
	}

	req := obj(
		"spec", Str(SpecID),
		"pricebook_digest", Str(body.Digest),
		"asset", Str(body.AssetCode),
		"evaluated_at", Str(at.UTC().Format("2006-01-02T15:04:05Z")),
		"nonce", Str(nonce),
		"mode", Str(mode),
		"lines", Arr(lineVals),
	)
	if len(opts.Claims) > 0 {
		claimVals := make([]*Value, 0, len(opts.Claims))
		for _, c := range opts.Claims {
			if _, ok := body.Ents[c.ID]; !ok {
				return nil, fmt.Errorf("pricebook offers no entitlement %q", c.ID)
			}
			claimVals = append(claimVals, obj("id", Str(c.ID), "proof_digest", Str(c.ProofDigest)))
		}
		req.set("entitlements", Arr(claimVals))
	}
	if _, ref := ValidateRequest(req); ref != nil {
		return nil, ref
	}
	return req, nil
}
