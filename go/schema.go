// The pricebook body (SPEC section 4).

package pricebook

import (
	"math/big"
	"regexp"
	"strings"
	"unicode/utf8"
)

var (
	reDigest = regexp.MustCompile(`^sha256:[0-9a-f]{64}$`)
	reIdent  = regexp.MustCompile(`^[a-z0-9][a-z0-9._-]{0,63}$`)
	reLabel  = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`)
	rePort   = regexp.MustCompile(`^[1-9][0-9]{0,4}$`)
	reCode   = regexp.MustCompile(`^[A-Z0-9]{2,12}$`)
	reUnit   = regexp.MustCompile(`^[a-z0-9_]{1,32}$`)
	rePeriod = regexp.MustCompile(`^P[1-9][0-9]{0,3}[DWMY]$`)
	reDigits = regexp.MustCompile(`^(0|[1-9][0-9]*)$`)
	reTS     = regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$`)
	reBook   = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,31}$`)
)

type Band struct {
	UpTo   *big.Int // nil when null
	Amount *big.Int
}

type Item struct {
	ID        string
	Model     string
	Amount    *big.Int // fixed, per_unit
	Period    string   // fixed, "" when absent
	Per       *big.Int
	Bands     []Band
	MinQty    *big.Int // nil when absent
	MinCharge *big.Int
	MaxCharge *big.Int
}

type Entitlement struct {
	ID    string
	Bps   int64
	Items map[string]bool
}

// DefaultBook names the book of a body without a book member (SPEC 4.8).
const DefaultBook = "default"

type Body struct {
	V          *Value
	Digest     string
	Origin     string
	Book       string // DefaultBook when absent
	Usage      bool   // the usage profile (SPEC 4.9)
	Serial     int64
	Previous   string // "" when absent
	ValidFrom  string
	ValidUntil string
	TTL        int64
	AssetCode  string
	Asset      *Value
	Items      []*Item
	ItemByID   map[string]*Item
	Ents       map[string]*Entitlement
}

// fail carries a refusal out of a validator through panic and recover.
type fail struct{ r *Refusal }

func schemaFail(detail string) { panic(fail{refuse("schema_invalid", detail)}) }

// members checks that v is an object whose member names are all in allowed
// and returns them as a map.
func members(v *Value, what string, bad func(string), allowed ...string) map[string]*Value {
	if v == nil || v.K != KObj {
		bad(what + " is not an object")
	}
	m := map[string]*Value{}
	for _, mem := range v.O {
		ok := false
		for _, a := range allowed {
			if a == mem.Name {
				ok = true
				break
			}
		}
		if !ok {
			bad(what + " has unknown member " + mem.Name)
		}
		m[mem.Name] = mem.Val
	}
	return m
}

func reqStr(m map[string]*Value, name, what string, bad func(string)) string {
	v, ok := m[name]
	if !ok {
		bad(what + "." + name + " is missing")
	}
	if v.K != KStr {
		bad(what + "." + name + " is not a string")
	}
	return v.S
}

// charLen counts characters, which are Unicode code points (SPEC 1.3).
func charLen(s string) int { return utf8.RuneCountInString(s) }

func optText(m map[string]*Value, name, what string, max int, bad func(string)) {
	v, ok := m[name]
	if !ok {
		return
	}
	if v.K != KStr {
		bad(what + "." + name + " is not a string")
	}
	if n := charLen(v.S); n < 1 || n > max {
		bad(what + "." + name + " length out of range")
	}
}

func reqInt(m map[string]*Value, name, what string, lo, hi int64, bad func(string)) int64 {
	v, ok := m[name]
	if !ok {
		bad(what + "." + name + " is missing")
	}
	if v.K != KInt {
		bad(what + "." + name + " is not an integer")
	}
	if v.I < lo || v.I > hi {
		bad(what + "." + name + " out of range")
	}
	return v.I
}

// digitString parses a digit string of at most maxDigits digits.
func digitString(v *Value, maxDigits int, what string, bad func(string)) *big.Int {
	if v == nil {
		bad(what + " is missing")
	}
	if v.K != KStr {
		bad(what + " is not a string")
	}
	if !reDigits.MatchString(v.S) || len(v.S) > maxDigits {
		bad(what + " is not a digit string of at most the allowed length")
	}
	n, _ := new(big.Int).SetString(v.S, 10)
	return n
}

func amount(v *Value, what string, bad func(string)) *big.Int {
	return digitString(v, 30, what, bad)
}
func quantity(v *Value, what string, bad func(string)) *big.Int {
	return digitString(v, 18, what, bad)
}

func daysIn(year, month int) int {
	switch month {
	case 4, 6, 9, 11:
		return 30
	case 2:
		if year%4 == 0 && (year%100 != 0 || year%400 == 0) {
			return 29
		}
		return 28
	}
	return 31
}

func atoi(s string) int {
	n := 0
	for i := 0; i < len(s); i++ {
		n = n*10 + int(s[i]-'0')
	}
	return n
}

// validTimestamp checks the form YYYY-MM-DDTHH:MM:SSZ (SPEC section 4).
func validTimestamp(s string) bool {
	if !reTS.MatchString(s) {
		return false
	}
	y, mo, d := atoi(s[0:4]), atoi(s[5:7]), atoi(s[8:10])
	h, mi, se := atoi(s[11:13]), atoi(s[14:16]), atoi(s[17:19])
	if y < 2000 || y > 9998 || mo < 1 || mo > 12 || d < 1 || d > daysIn(y, mo) {
		return false
	}
	return h <= 23 && mi <= 59 && se <= 59
}

func timestamp(m map[string]*Value, name, what string, bad func(string)) string {
	s := reqStr(m, name, what, bad)
	if !validTimestamp(s) {
		bad(what + "." + name + " is not a timestamp")
	}
	return s
}

var one = big.NewInt(1)

// ValidateBody checks a pricebook body against SPEC section 4.
func ValidateBody(v *Value) (body *Body, ref *Refusal) {
	defer func() {
		if x := recover(); x != nil {
			if f, ok := x.(fail); ok {
				body, ref = nil, f.r
				return
			}
			panic(x)
		}
	}()
	bad := schemaFail
	if v == nil || v.K != KObj {
		bad("body is not an object")
	}
	// spec is checked first, and an unsupported version stops every other rule.
	sv := v.Get("spec")
	if sv == nil || sv.K != KStr {
		bad("spec missing or not a string")
	}
	if sv.S != SpecID {
		return nil, refuse("unsupported_spec", sv.S)
	}
	if hasBadNum(v) {
		bad("number outside the strict profile")
	}
	m := members(v, "body", bad, "spec", "seller", "serial", "previous", "valid_from",
		"valid_until", "quote_ttl_seconds", "asset", "items", "entitlements", "extensions", "book", "profiles")
	b := &Body{V: v, Book: DefaultBook, ItemByID: map[string]*Item{}, Ents: map[string]*Entitlement{}}

	// seller
	if _, ok := m["seller"]; !ok {
		bad("seller missing")
	}
	sm := members(m["seller"], "seller", bad, "origin", "name")
	b.Origin = reqStr(sm, "origin", "seller", bad)
	if !validOrigin(b.Origin) {
		bad("seller.origin is not an origin")
	}
	optText(sm, "name", "seller", 200, bad)

	// serial / previous
	b.Serial = reqInt(m, "serial", "body", 1, MaxSafe, bad)
	if pv, ok := m["previous"]; ok {
		if pv.K != KStr || !reDigest.MatchString(pv.S) {
			bad("previous is not a digest")
		}
		if b.Serial == 1 {
			bad("serial 1 has previous")
		}
		b.Previous = pv.S
	} else if b.Serial > 1 {
		bad("serial above 1 lacks previous")
	}

	b.ValidFrom = timestamp(m, "valid_from", "body", bad)
	b.ValidUntil = timestamp(m, "valid_until", "body", bad)
	if !(b.ValidFrom < b.ValidUntil) {
		bad("valid_from is not earlier than valid_until")
	}
	b.TTL = reqInt(m, "quote_ttl_seconds", "body", 1, 2592000, bad)

	// asset
	if _, ok := m["asset"]; !ok {
		bad("asset missing")
	}
	am := members(m["asset"], "asset", bad, "code", "scale", "ref")
	b.AssetCode = reqStr(am, "code", "asset", bad)
	if !reCode.MatchString(b.AssetCode) {
		bad("asset.code does not match")
	}
	reqInt(am, "scale", "asset", 0, 30, bad)
	optText(am, "ref", "asset", 200, bad)
	b.Asset = m["asset"]

	// items
	iv, ok := m["items"]
	if !ok || iv.K != KArr {
		bad("items missing or not an array")
	}
	if len(iv.A) < 1 || len(iv.A) > 1024 {
		bad("items count out of range")
	}
	for _, e := range iv.A {
		it := validateItem(e, bad)
		if _, dup := b.ItemByID[it.ID]; dup {
			bad("duplicate item id " + it.ID)
		}
		b.ItemByID[it.ID] = it
		b.Items = append(b.Items, it)
	}

	// entitlements
	if ev, ok := m["entitlements"]; ok {
		if ev.K != KArr {
			bad("entitlements is not an array")
		}
		if len(ev.A) > 64 {
			bad("too many entitlements")
		}
		for _, e := range ev.A {
			em := members(e, "entitlement", bad, "id", "discount_bps", "items", "proof", "description")
			id := reqStr(em, "id", "entitlement", bad)
			if !reIdent.MatchString(id) {
				bad("entitlement.id is not an identifier")
			}
			if _, dup := b.Ents[id]; dup {
				bad("duplicate entitlement id " + id)
			}
			ent := &Entitlement{ID: id, Items: map[string]bool{}}
			ent.Bps = reqInt(em, "discount_bps", "entitlement", 1, 10000, bad)
			li, ok := em["items"]
			if !ok || li.K != KArr || len(li.A) < 1 {
				bad("entitlement.items missing, not an array, or empty")
			}
			for _, x := range li.A {
				if x.K != KStr || !reIdent.MatchString(x.S) {
					bad("entitlement.items entry is not an identifier")
				}
				if ent.Items[x.S] {
					bad("entitlement.items repeats " + x.S)
				}
				if _, known := b.ItemByID[x.S]; !known {
					bad("entitlement.items names unknown item " + x.S)
				}
				ent.Items[x.S] = true
			}
			if pv, ok := em["proof"]; ok {
				if pv.K != KStr || !reIdent.MatchString(pv.S) {
					bad("entitlement.proof is not an identifier")
				}
			}
			optText(em, "description", "entitlement", 500, bad)
			b.Ents[id] = ent
		}
	}

	// extensions: any object
	if xv, ok := m["extensions"]; ok {
		if xv.K != KObj {
			bad("extensions is not an object")
		}
	}

	// book (4.8): the default book is written by leaving book out.
	if bv, ok := m["book"]; ok {
		if bv.K != KStr || !reBook.MatchString(bv.S) || bv.S == DefaultBook {
			bad("book is not a book name")
		}
		b.Book = bv.S
	}

	// profiles (4.9): 1 to 8 distinct profiles this version defines.
	if pv, ok := m["profiles"]; ok {
		if pv.K != KArr || len(pv.A) < 1 || len(pv.A) > 8 {
			bad("profiles is not an array of 1 to 8 entries")
		}
		for _, p := range pv.A {
			if p.K != KStr || p.S != "usage" || b.Usage {
				bad("profiles: unknown or repeated profile")
			}
			b.Usage = true
		}
	}

	b.Digest = Digest(v)
	return b, nil
}

// validOrigin checks an origin (SPEC 4.1): https://, a host of dot-joined
// labels of at most 253 characters, and optionally a port that is at most
// 65535 and is not 443.
func validOrigin(s string) bool {
	rest, ok := strings.CutPrefix(s, "https://")
	if !ok {
		return false
	}
	host, port, hasPort := strings.Cut(rest, ":")
	if hasPort {
		if !rePort.MatchString(port) {
			return false
		}
		if n := atoi(port); n > 65535 || n == 443 {
			return false
		}
	}
	if len(host) < 1 || len(host) > 253 {
		return false
	}
	for _, label := range strings.Split(host, ".") {
		if !reLabel.MatchString(label) {
			return false
		}
	}
	return true
}

func validateItem(e *Value, bad func(string)) *Item {
	if e == nil || e.K != KObj {
		bad("item is not an object")
	}
	mv := e.Get("model")
	if mv == nil || mv.K != KStr {
		bad("item.model missing or not a string")
	}
	common := []string{"id", "model", "description", "unit"}
	var allowed []string
	switch mv.S {
	case "fixed":
		allowed = append(common, "amount", "period")
	case "per_unit":
		allowed = append(common, "per", "amount", "minimum_quantity", "minimum_charge", "maximum_charge")
	case "graduated", "volume":
		allowed = append(common, "per", "bands", "minimum_quantity", "minimum_charge", "maximum_charge")
	default:
		bad("unknown model " + mv.S)
	}
	m := members(e, "item", bad, allowed...)
	it := &Item{Model: mv.S}
	it.ID = reqStr(m, "id", "item", bad)
	if !reIdent.MatchString(it.ID) {
		bad("item.id is not an identifier")
	}
	optText(m, "description", "item", 500, bad)
	if uv, ok := m["unit"]; ok {
		if uv.K != KStr || !reUnit.MatchString(uv.S) {
			bad("item.unit does not match")
		}
	}
	switch it.Model {
	case "fixed":
		it.Amount = amount(m["amount"], "item.amount", bad)
		if pv, ok := m["period"]; ok {
			if pv.K != KStr || !rePeriod.MatchString(pv.S) {
				bad("item.period does not match")
			}
			it.Period = pv.S
		}
		return it
	case "per_unit":
		it.Per = quantity(m["per"], "item.per", bad)
		it.Amount = amount(m["amount"], "item.amount", bad)
	default:
		it.Per = quantity(m["per"], "item.per", bad)
		bv, ok := m["bands"]
		if !ok || bv.K != KArr {
			bad("item.bands missing or not an array")
		}
		if len(bv.A) < 1 || len(bv.A) > 64 {
			bad("item.bands count out of range")
		}
		var prev *big.Int
		for i, be := range bv.A {
			bm := members(be, "band", bad, "up_to", "amount")
			uv, ok := bm["up_to"]
			if !ok {
				bad("band.up_to missing")
			}
			var band Band
			if uv.K == KNull {
				if i != len(bv.A)-1 {
					bad("only the last band may have up_to null")
				}
			} else {
				band.UpTo = quantity(uv, "band.up_to", bad)
				if band.UpTo.Cmp(one) < 0 {
					bad("band.up_to below 1")
				}
				if prev != nil && band.UpTo.Cmp(prev) <= 0 {
					bad("band.up_to not strictly increasing")
				}
				prev = band.UpTo
			}
			band.Amount = amount(bm["amount"], "band.amount", bad)
			it.Bands = append(it.Bands, band)
		}
	}
	if it.Per.Cmp(one) < 0 {
		bad("item.per below 1")
	}
	if v, ok := m["minimum_quantity"]; ok {
		it.MinQty = quantity(v, "item.minimum_quantity", bad)
	}
	if v, ok := m["minimum_charge"]; ok {
		it.MinCharge = amount(v, "item.minimum_charge", bad)
	}
	if v, ok := m["maximum_charge"]; ok {
		it.MaxCharge = amount(v, "item.maximum_charge", bad)
	}
	if it.MinCharge != nil && it.MaxCharge != nil && it.MinCharge.Cmp(it.MaxCharge) > 0 {
		bad("minimum_charge exceeds maximum_charge")
	}
	return it
}
