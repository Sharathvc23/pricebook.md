// Prior usage check for graduated lines under the usage profile (SPEC section 9.6).

package pricebook

import (
	"errors"
	"fmt"
)

// PriorUsageEntry is the result of checking one graduated line's stated prior
// usage against the seller's recorded figure (SPEC 9.6).
type PriorUsageEntry struct {
	Item          string `json:"item"`
	Stated        string `json:"stated"`
	Recorded      string `json:"recorded"`
	Net           string `json:"net"`
	NetAtRecorded string `json:"net_at_recorded,omitempty"`
	Passes        bool   `json:"passes"`
	Rejected      string `json:"rejected,omitempty"`
}

func cloneValue(v *Value) *Value {
	if v == nil {
		return nil
	}
	cp := *v
	if v.A != nil {
		cp.A = make([]*Value, len(v.A))
		for i, e := range v.A {
			cp.A[i] = cloneValue(e)
		}
	}
	if v.O != nil {
		cp.O = make([]Member, len(v.O))
		for i, m := range v.O {
			cp.O[i] = Member{Name: m.Name, Val: cloneValue(m.Val)}
		}
	}
	return &cp
}

func setMember(o *Value, name string, val *Value) {
	for i := range o.O {
		if o.O[i].Name == name {
			o.O[i].Val = val
			return
		}
	}
	o.O = append(o.O, Member{Name: name, Val: val})
}

// CheckPriorUsage implements SPEC 9.3 step 6 (SPEC 9.6) for every graduated
// line whose item appears in recorded.
func CheckPriorUsage(bodyV, reqV, receiptV *Value, recorded map[string]string) ([]PriorUsageEntry, error) {
	body, ref := ValidateBody(bodyV)
	if ref != nil {
		return nil, ref
	}
	if receiptV == nil || receiptV.Get("outcome") == nil || receiptV.Get("outcome").S != "quoted" {
		return nil, errors.New("only a quoted receipt has prices to check")
	}
	if !body.Usage {
		return nil, errors.New("pricebook does not have the usage profile; no prior usage to check")
	}

	linesV := receiptV.Get("lines")
	graduated := map[string]bool{}
	if linesV != nil && linesV.K == KArr {
		for _, ln := range linesV.A {
			if ln.Get("model") != nil && ln.Get("model").S == "graduated" {
				graduated[ln.Get("item").S] = true
			}
		}
	}
	for item, fig := range recorded {
		if !graduated[item] {
			return nil, fmt.Errorf("%q is not a graduated line of this receipt", item)
		}
		if !reDigits.MatchString(fig) {
			return nil, fmt.Errorf("prior usage of %q: %q is not a non-negative integer", item, fig)
		}
	}

	again := cloneValue(reqV)
	if rLines := again.Get("lines"); rLines != nil && rLines.K == KArr {
		for _, ln := range rLines.A {
			item := ln.Get("item").S
			if fig, ok := recorded[item]; ok {
				setMember(ln, "prior_quantity", Str(fig))
			}
		}
	}

	repriced, evalRef := Evaluate(bodyV, again)
	nets := map[string]string{}
	var rejectedReason string
	if evalRef != nil {
		rejectedReason = evalRef.Reason
	} else if repriced.Get("outcome").S != "quoted" {
		rejectedReason = repriced.Get("reason").S
	} else {
		for _, ln := range repriced.Get("lines").A {
			nets[ln.Get("item").S] = ln.Get("net").S
		}
	}

	var out []PriorUsageEntry
	for _, ln := range linesV.A {
		item := ln.Get("item").S
		fig, ok := recorded[item]
		if !ok {
			continue
		}
		net := ln.Get("net").S
		netRec, hasNet := nets[item]
		entry := PriorUsageEntry{
			Item:     item,
			Stated:   ln.Get("prior_quantity").S,
			Recorded: fig,
			Net:      net,
			Passes:   hasNet && netRec == net && rejectedReason == "",
		}
		if hasNet {
			entry.NetAtRecorded = netRec
		}
		if rejectedReason != "" {
			entry.Rejected = rejectedReason
		}
		out = append(out, entry)
	}
	return out, nil
}
