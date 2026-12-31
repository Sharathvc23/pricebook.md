// Check a quote receipt against a signed pricebook and request (SPEC section 9.3).

package pricebook

import (
	"bytes"
	"fmt"
	"time"
)

// DefaultClockAllowance is the 60-second clock skew allowance suggested by SPEC 9.3 step 4.
const DefaultClockAllowance = 60 * time.Second

// EntitlementVerifier checks whether a buyer's entitlement claim is proved (SPEC 9.3 step 5).
type EntitlementVerifier func(entitlementID, proofDigest string, ent *Entitlement) bool

// PriorLookup returns the seller's recorded prior usage for graduated items on a usage receipt.
type PriorLookup func(items []string) map[string]string

// CheckOptions configures CheckReceipt and CheckReceiptDigest.
type CheckOptions struct {
	Origin            *string
	Book              *string
	Pin               *string
	Now               time.Time     // zero uses time.Now().UTC()
	Historical        bool          // skips step 4 lifetime check (SPEC 9.5)
	ClockAllowance    time.Duration // <= 0 uses DefaultClockAllowance unless ExactClock is true
	ExactClock        bool
	Prior             map[string]string
	PriorLookup       PriorLookup
	VerifyEntitlement EntitlementVerifier
}

// OutstandingCheck names one check that recomputation alone could not verify.
type OutstandingCheck struct {
	Check         string `json:"check"`
	Entitlement   string `json:"entitlement,omitempty"`
	ProofDigest   string `json:"proof_digest,omitempty"`
	Item          string `json:"item,omitempty"`
	PriorQuantity string `json:"prior_quantity,omitempty"`
	Stated        *bool  `json:"stated,omitempty"`
}

// EntitlementCheck records the verdict of VerifyEntitlement for one claim.
type EntitlementCheck struct {
	ID          string `json:"id"`
	ProofDigest string `json:"proof_digest"`
	Passes      bool   `json:"passes"`
}

// CheckResult is the structured verdict of SPEC 9.3 steps 1 to 6.
type CheckResult struct {
	Result          string             `json:"result"` // "holds", "incomplete" or "failed"
	FailedStep      int                `json:"failed_step,omitempty"`
	Reason          string             `json:"reason,omitempty"`
	Problem         string             `json:"problem,omitempty"`
	Recomputes      bool               `json:"recomputes"`
	ReceiptDigest   string             `json:"receipt_digest,omitempty"`
	PricebookDigest string             `json:"pricebook_digest,omitempty"`
	RequestDigest   string             `json:"request_digest,omitempty"`
	Outcome         string             `json:"outcome,omitempty"`
	OriginChecked   bool               `json:"origin_checked"`
	PinChecked      bool               `json:"pin_checked"`
	SellerOrigin    string             `json:"seller_origin,omitempty"`
	Serial          int64              `json:"serial,omitempty"`
	Asset           *Value             `json:"-"`
	Mode            string             `json:"mode,omitempty"`
	Total           string             `json:"total,omitempty"`
	EvaluatedAt     string             `json:"evaluated_at,omitempty"`
	ExpiresAt       string             `json:"expires_at,omitempty"`
	CheckedAt       string             `json:"checked_at,omitempty"`
	Live            *bool              `json:"live"`
	Outstanding     []OutstandingCheck `json:"outstanding"`
	Entitlements    []EntitlementCheck `json:"entitlements,omitempty"`
	PriorUsage      []PriorUsageEntry  `json:"prior_usage,omitempty"`
	Receipt         *Value             `json:"-"`
}

func matchesReceiptBytes(claimed, expectedBytes []byte, expectedDigest string) bool {
	if reDigest.Match(claimed) {
		return string(claimed) == expectedDigest
	}
	trimmed := bytes.TrimRight(claimed, "\r\n")
	if bytes.Equal(trimmed, expectedBytes) {
		return true
	}
	parsed, ref := ParseReceipt(claimed)
	if ref != nil {
		return false
	}
	return bytes.Equal(Canonical(parsed), expectedBytes)
}

// CheckReceiptDigest runs SPEC 9.3 steps 1 to 6 comparing against a sha256 receipt digest.
func CheckReceiptDigest(file, keySet, reqBytes []byte, claimedDigest string, opts CheckOptions) (*CheckResult, error) {
	return CheckReceipt(file, keySet, reqBytes, []byte(claimedDigest), opts)
}

// CheckReceipt runs SPEC 9.3 steps 1 to 6 against a signed pricebook file, key set,
// request bytes, and claimed receipt (canonical/JSON bytes or a sha256:... digest).
//
// Step 1 failures return a CheckResult with Result=="failed", FailedStep==1 and Reason set.
// Step 2 failures (malformed or invalid request) return a *Refusal error.
func CheckReceipt(file, keySet, reqBytes, claimedReceipt []byte, opts CheckOptions) (*CheckResult, error) {
	verified, ref := Verify(file, keySet, opts.Origin, opts.Book, opts.Pin)
	if ref != nil {
		return &CheckResult{
			Result:     "failed",
			FailedStep: 1,
			Reason:     ref.Reason,
			Problem:    ref.Detail,
		}, nil
	}
	body := verified.Body

	reqV, ref := Parse(reqBytes)
	if ref != nil {
		return nil, ref
	}
	computed, ref := Evaluate(body.V, reqV)
	if ref != nil {
		return nil, ref
	}

	expectedBytes := Canonical(computed)
	receiptDigest := Digest(computed)
	recomputes := matchesReceiptBytes(claimedReceipt, expectedBytes, receiptDigest)

	res := &CheckResult{
		Recomputes:      recomputes,
		ReceiptDigest:   receiptDigest,
		PricebookDigest: computed.Get("pricebook_digest").S,
		RequestDigest:   computed.Get("request_digest").S,
		Outcome:         computed.Get("outcome").S,
		Reason:          computed.Get("reason").S,
		OriginChecked:   opts.Origin != nil,
		PinChecked:      opts.Pin != nil,
		Outstanding:     []OutstandingCheck{},
		Receipt:         computed,
	}

	if res.Outcome == "quoted" {
		res.SellerOrigin = computed.Get("seller_origin").S
		res.Serial = computed.Get("serial").I
		res.Asset = computed.Get("asset")
		res.Mode = computed.Get("mode").S
		res.Total = computed.Get("total").S
		res.EvaluatedAt = computed.Get("evaluated_at").S
		res.ExpiresAt = computed.Get("expires_at").S

		if !opts.Historical {
			now := opts.Now
			if now.IsZero() {
				now = time.Now().UTC()
			} else {
				now = now.UTC()
			}
			allowance := opts.ClockAllowance
			if !opts.ExactClock && allowance <= 0 {
				allowance = DefaultClockAllowance
			}
			starts, _ := time.Parse("2006-01-02T15:04:05Z", res.EvaluatedAt)
			ends := starts.Add(time.Duration(body.TTL) * time.Second)
			live := !now.Before(starts.Add(-allowance)) && now.Before(ends)
			res.Live = &live
			res.CheckedAt = now.Format("2006-01-02T15:04:05Z")
		}

		if recomputes && (opts.Historical || (res.Live != nil && *res.Live)) {
			if entsV := reqV.Get("entitlements"); entsV != nil && entsV.K == KArr {
				for _, c := range entsV.A {
					cid := c.Get("id").S
					pd := c.Get("proof_digest").S
					if opts.VerifyEntitlement == nil {
						res.Outstanding = append(res.Outstanding, OutstandingCheck{
							Check:       "entitlement_evidence",
							Entitlement: cid,
							ProofDigest: pd,
						})
					} else {
						ok := opts.VerifyEntitlement(cid, pd, body.Ents[cid])
						res.Entitlements = append(res.Entitlements, EntitlementCheck{
							ID:          cid,
							ProofDigest: pd,
							Passes:      ok,
						})
					}
				}
			}

			var gradItems []string
			for _, ln := range computed.Get("lines").A {
				if ln.Get("prior_quantity") != nil {
					gradItems = append(gradItems, ln.Get("item").S)
				}
			}
			var recorded map[string]string
			if opts.PriorLookup != nil {
				if len(gradItems) > 0 {
					recorded = opts.PriorLookup(gradItems)
				}
			} else if len(opts.Prior) > 0 {
				recorded = opts.Prior
			}
			if len(recorded) > 0 {
				entries, err := CheckPriorUsage(body.V, reqV, computed, recorded)
				if err != nil {
					return nil, err
				}
				res.PriorUsage = entries
			}
			reqLines := reqV.Get("lines").A
			recLines := computed.Get("lines").A
			for i, priced := range recLines {
				pq := priced.Get("prior_quantity")
				if pq == nil {
					continue
				}
				item := priced.Get("item").S
				if _, ok := recorded[item]; !ok {
					stated := reqLines[i].Get("prior_quantity") != nil
					res.Outstanding = append(res.Outstanding, OutstandingCheck{
						Check:         "prior_usage",
						Item:          item,
						PriorQuantity: pq.S,
						Stated:        &stated,
					})
				}
			}
		}
	} else if len(opts.Prior) > 0 {
		return nil, fmt.Errorf("prior checks the prices of a quoted receipt; this one was rejected")
	}

	var failedEnt *EntitlementCheck
	for i := range res.Entitlements {
		if !res.Entitlements[i].Passes {
			failedEnt = &res.Entitlements[i]
			break
		}
	}
	var wrongPrior *PriorUsageEntry
	for i := range res.PriorUsage {
		if !res.PriorUsage[i].Passes {
			wrongPrior = &res.PriorUsage[i]
			break
		}
	}

	liveOK := opts.Historical || res.Outcome != "quoted" || (res.Live != nil && *res.Live)
	passes := recomputes && liveOK && failedEnt == nil && wrongPrior == nil

	if !passes {
		res.Result = "failed"
		switch {
		case !recomputes:
			res.FailedStep = 3
			res.Problem = "the receipt is not what this pricebook and request produce"
		case res.Live != nil && !*res.Live:
			res.FailedStep = 4
			res.Problem = "the quote is not live at the time checked: it has expired, or it is dated in the future"
		case failedEnt != nil:
			res.FailedStep = 5
			res.Problem = fmt.Sprintf("entitlement `%s` was not proved (SPEC.md 9.3 step 5)", failedEnt.ID)
		case wrongPrior != nil:
			res.FailedStep = 6
			if wrongPrior.Rejected != "" {
				res.Problem = fmt.Sprintf("with the seller's figures for prior usage the order cannot be priced: %s (SPEC.md 9.6)", wrongPrior.Rejected)
			} else {
				res.Problem = fmt.Sprintf(
					"prior usage of %s: the receipt states %s, the seller's figure is %s, which prices the line at %s, not %s (SPEC.md 9.6)",
					wrongPrior.Item, wrongPrior.Stated, wrongPrior.Recorded, wrongPrior.NetAtRecorded, wrongPrior.Net,
				)
			}
		}
	} else if len(res.Outstanding) > 0 {
		res.Result = "incomplete"
	} else {
		res.Result = "holds"
	}

	return res, nil
}
