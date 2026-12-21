// Replacing a pricebook (SPEC section 10).

package pricebook

// Known is the last pricebook a consumer accepted from an origin.
type Known struct {
	Serial int64
	Digest string
}

// Succeed implements SPEC section 10. It returns "first", "unchanged" or
// "advanced".
func Succeed(known *Known, cand *Body) (string, *Refusal) {
	if known == nil {
		return "first", nil
	}
	switch {
	case cand.Serial < known.Serial:
		return "", refuse("serial_rollback", "candidate serial is lower")
	case cand.Serial == known.Serial:
		if cand.Digest == known.Digest {
			return "unchanged", nil
		}
		return "", refuse("serial_conflict", "same serial, different digest")
	case cand.Serial == known.Serial+1:
		if cand.Previous == known.Digest {
			return "advanced", nil
		}
		return "", refuse("previous_mismatch", "previous is not the remembered digest")
	}
	return "advanced", nil
}
