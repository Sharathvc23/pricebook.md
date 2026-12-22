// Quote requests, evaluation and receipts (SPEC sections 7, 8 and 9).

package pricebook

import (
	"math/big"
	"regexp"
	"time"
)

var reNonce = regexp.MustCompile(`^[A-Za-z0-9_-]{22,86}$`)

var amountLimit = func() *big.Int {
	n := new(big.Int).Exp(big.NewInt(10), big.NewInt(30), nil)
	return n.Sub(n, one)
}()

type reqLine struct {
	Item     string
	Qty      *big.Int
	QtyStr   string
	Prior    *big.Int // nil when absent
	PriorStr string
}

type Request struct {
	V               *Value
	Digest          string
	PricebookDigest string
	Asset           string
	EvaluatedAt     string
	Nonce           string
	Mode            string
	Lines           []reqLine
	Claims          []string
}

func requestFail(detail string) { panic(fail{refuse("request_invalid", detail)}) }

// ValidateRequest checks a quote request against SPEC section 7.
func ValidateRequest(v *Value) (req *Request, ref *Refusal) {
	defer func() {
		if x := recover(); x != nil {
			if f, ok := x.(fail); ok {
				req, ref = nil, f.r
				return
			}
			panic(x)
		}
	}()
	bad := requestFail
	if v == nil || v.K != KObj {
		bad("request is not an object")
	}
	if hasBadNum(v) {
		bad("number outside the strict profile")
	}
	m := members(v, "request", bad, "spec", "pricebook_digest", "asset", "evaluated_at",
		"nonce", "mode", "lines", "entitlements")
	r := &Request{V: v}
	if reqStr(m, "spec", "request", bad) != SpecID {
		bad("spec is not " + SpecID)
	}
	r.PricebookDigest = reqStr(m, "pricebook_digest", "request", bad)
	if !reDigest.MatchString(r.PricebookDigest) {
		bad("pricebook_digest is not a digest")
	}
	r.Asset = reqStr(m, "asset", "request", bad)
	if !reCode.MatchString(r.Asset) {
		bad("asset is not an asset code")
	}
	r.EvaluatedAt = timestamp(m, "evaluated_at", "request", bad)
	r.Nonce = reqStr(m, "nonce", "request", bad)
	if !reNonce.MatchString(r.Nonce) {
		bad("nonce is not 22 to 86 base64url characters")
	}
	r.Mode = reqStr(m, "mode", "request", bad)
	if r.Mode != "final" && r.Mode != "cap" {
		bad("mode is not final or cap")
	}
	lv, ok := m["lines"]
	if !ok || lv.K != KArr || len(lv.A) < 1 || len(lv.A) > 256 {
		bad("lines missing, not an array, or count out of range")
	}
	for _, e := range lv.A {
		lm := members(e, "line", bad, "item", "quantity", "prior_quantity")
		var ln reqLine
		ln.Item = reqStr(lm, "item", "line", bad)
		if !reIdent.MatchString(ln.Item) {
			bad("line.item is not an identifier")
		}
		ln.Qty = quantity(lm["quantity"], "line.quantity", bad)
		ln.QtyStr = lm["quantity"].S
		if pv, ok := lm["prior_quantity"]; ok {
			ln.Prior = quantity(pv, "line.prior_quantity", bad)
			ln.PriorStr = pv.S
		}
		r.Lines = append(r.Lines, ln)
	}
	if ev, ok := m["entitlements"]; ok {
		if ev.K != KArr || len(ev.A) > 64 {
			bad("entitlements not an array or too many")
		}
		for _, e := range ev.A {
			cm := members(e, "claim", bad, "id", "proof_digest")
			id := reqStr(cm, "id", "claim", bad)
			if !reIdent.MatchString(id) {
				bad("claim.id is not an identifier")
			}
			if !reDigest.MatchString(reqStr(cm, "proof_digest", "claim", bad)) {
				bad("claim.proof_digest is not a digest")
			}
			r.Claims = append(r.Claims, id)
		}
	}
	r.Digest = Digest(v)
	return r, nil
}

func roundHalfUp(n, d *big.Int) *big.Int {
	num := new(big.Int).Lsh(n, 1)
	num.Add(num, d)
	den := new(big.Int).Lsh(d, 1)
	return num.Quo(num, den)
}

func obj(kv ...any) *Value {
	v := &Value{K: KObj}
	for i := 0; i < len(kv); i += 2 {
		v.O = append(v.O, Member{kv[i].(string), kv[i+1].(*Value)})
	}
	return v
}

func (v *Value) set(name string, val *Value) { v.O = append(v.O, Member{name, val}) }

func maxBig(a, b *big.Int) *big.Int {
	if a.Cmp(b) >= 0 {
		return a
	}
	return b
}
func minBig(a, b *big.Int) *big.Int {
	if a.Cmp(b) <= 0 {
		return a
	}
	return b
}

// grossLine implements SPEC 8.3. It fills the receipt line and returns the
// gross amount, or a rejection reason.
func grossLine(it *Item, ln reqLine, mode string, usage bool, out *Value) (*big.Int, string) {
	// 1
	if ln.Prior != nil && (!usage || it.Model != "graduated") {
		return nil, "prior_quantity_not_applicable"
	}
	// 2
	if it.Model == "fixed" {
		if ln.Qty.Cmp(one) != 0 {
			return nil, "invalid_quantity"
		}
		if it.Period != "" {
			out.set("period", Str(it.Period))
		}
		return it.Amount, ""
	}
	// 3
	if it.Model == "volume" && mode == "cap" {
		return nil, "cap_unavailable"
	}
	// 4
	b := ln.Qty
	if it.MinQty != nil {
		b = maxBig(b, it.MinQty)
	}
	// 5
	n := new(big.Int)
	var bands []*Value
	addBand := func(idx int, units *big.Int, amt *big.Int) {
		bands = append(bands, obj("band", Int(int64(idx+1)), "quantity", Str(units.String()), "amount", Str(amt.String())))
	}
	switch it.Model {
	case "per_unit":
		n.Mul(b, it.Amount)
	case "graduated":
		s := new(big.Int)
		if ln.Prior != nil {
			s = ln.Prior
		}
		e := new(big.Int).Add(s, b)
		last := it.Bands[len(it.Bands)-1]
		if last.UpTo != nil && e.Cmp(last.UpTo) > 0 {
			return nil, "quantity_out_of_range"
		}
		lower := new(big.Int)
		for i, bd := range it.Bands {
			upper := bd.UpTo
			if upper == nil {
				upper = e
			}
			u := new(big.Int).Sub(minBig(e, upper), maxBig(s, lower))
			if u.Sign() > 0 {
				n.Add(n, new(big.Int).Mul(u, bd.Amount))
				addBand(i, u, bd.Amount)
			}
			if bd.UpTo != nil {
				lower = bd.UpTo
			}
		}
		if usage {
			out.set("prior_quantity", Str(s.String()))
		}
	case "volume":
		if b.Sign() != 0 {
			last := it.Bands[len(it.Bands)-1]
			if last.UpTo != nil && b.Cmp(last.UpTo) > 0 {
				return nil, "quantity_out_of_range"
			}
			for i, bd := range it.Bands {
				if bd.UpTo == nil || bd.UpTo.Cmp(b) >= 0 {
					n.Mul(b, bd.Amount)
					addBand(i, b, bd.Amount)
					break
				}
			}
		}
	}
	out.set("billable_quantity", Str(b.String()))
	out.set("per", Str(it.Per.String()))
	if it.Model != "per_unit" {
		if bands == nil {
			bands = []*Value{}
		}
		out.set("bands", Arr(bands))
	}
	// 6
	gross := roundHalfUp(n, it.Per)
	// 7
	if it.MinCharge != nil && gross.Cmp(it.MinCharge) < 0 {
		gross = it.MinCharge
	}
	// 8
	if it.MaxCharge != nil && gross.Cmp(it.MaxCharge) > 0 {
		gross = it.MaxCharge
	}
	// 9
	if gross.Cmp(amountLimit) > 0 {
		return nil, "amount_overflow"
	}
	return gross, ""
}

// Evaluate implements SPEC sections 8 and 9. It returns a receipt, or a
// refusal when there is no receipt.
func Evaluate(bodyV, reqV *Value) (*Value, *Refusal) {
	// The body is checked first, whatever the request holds.
	body, r := ValidateBody(bodyV)
	if r != nil {
		return nil, r
	}
	req, r := ValidateRequest(reqV)
	if r != nil {
		return nil, r
	}
	reject := func(reason string) (*Value, *Refusal) {
		return obj(
			"spec", Str(SpecID),
			"outcome", Str("rejected"),
			"reason", Str(reason),
			"pricebook_digest", Str(body.Digest),
			"request_digest", Str(req.Digest),
			"evaluated_at", Str(req.EvaluatedAt),
			"nonce", Str(req.Nonce),
		), nil
	}
	// 8.2 steps 1-4
	if req.PricebookDigest != body.Digest {
		return reject("pricebook_mismatch")
	}
	if req.Asset != body.AssetCode {
		return reject("asset_mismatch")
	}
	if req.EvaluatedAt < body.ValidFrom {
		return reject("not_yet_valid")
	}
	if req.EvaluatedAt >= body.ValidUntil {
		return reject("expired")
	}
	// step 5
	claimed := map[string]bool{}
	for _, id := range req.Claims {
		if _, ok := body.Ents[id]; !ok {
			return reject("unknown_entitlement")
		}
		if claimed[id] {
			return reject("duplicate_entitlement")
		}
		claimed[id] = true
	}
	// step 6
	seen := map[string]bool{}
	total := new(big.Int)
	var lines []*Value
	for _, ln := range req.Lines {
		it, ok := body.ItemByID[ln.Item]
		if !ok {
			return reject("unknown_item")
		}
		if seen[ln.Item] {
			return reject("duplicate_item")
		}
		seen[ln.Item] = true
		out := obj("item", Str(it.ID), "model", Str(it.Model), "quantity", Str(ln.QtyStr))
		gross, reason := grossLine(it, ln, req.Mode, body.Usage, out)
		if reason != "" {
			return reject(reason)
		}
		// 8.4
		var bps int64
		var entID string
		for id := range claimed {
			e := body.Ents[id]
			if !e.Items[it.ID] {
				continue
			}
			if e.Bps > bps || (e.Bps == bps && (entID == "" || id < entID)) {
				bps, entID = e.Bps, id
			}
		}
		discount := roundHalfUp(new(big.Int).Mul(gross, big.NewInt(bps)), big.NewInt(10000))
		net := new(big.Int).Sub(gross, discount)
		// No line nets below its minimum charge; gross >= MinCharge, so discount >= 0.
		if it.MinCharge != nil && net.Cmp(it.MinCharge) < 0 {
			net = new(big.Int).Set(it.MinCharge)
			discount = new(big.Int).Sub(gross, net)
		}
		if entID != "" {
			out.set("entitlement", Str(entID))
		}
		out.set("gross", Str(gross.String()))
		out.set("discount_bps", Int(bps))
		out.set("discount", Str(discount.String()))
		out.set("net", Str(net.String()))
		lines = append(lines, out)
		total.Add(total, net)
	}
	// step 7
	if total.Cmp(amountLimit) > 0 {
		return reject("amount_overflow")
	}
	t, _ := time.Parse("2006-01-02T15:04:05Z", req.EvaluatedAt)
	expires := t.Add(time.Duration(body.TTL) * time.Second).UTC().Format("2006-01-02T15:04:05Z")
	return obj(
		"spec", Str(SpecID),
		"outcome", Str("quoted"),
		"reason", Str("ok"),
		"pricebook_digest", Str(body.Digest),
		"request_digest", Str(req.Digest),
		"seller_origin", Str(body.Origin),
		"serial", Int(body.Serial),
		"asset", body.Asset,
		"mode", Str(req.Mode),
		"evaluated_at", Str(req.EvaluatedAt),
		"expires_at", Str(expires),
		"nonce", Str(req.Nonce),
		"lines", Arr(lines),
		"total", Str(total.String()),
	), nil
}
