// The PRICEBOOK.md pin (SPEC section 2.1).

package pricebook

import (
	"bytes"
	"regexp"
	"strings"
	"unicode/utf8"
)

var rePinLine = regexp.MustCompile(`^([a-z][a-z0-9_]{0,63}): "([^"\\]*)"$`)

// Pin is what a PRICEBOOK.md front matter block names.
type Pin struct{ URL, Digest string }

// ParsePin reads the pin at the head of a PRICEBOOK.md file.
func ParsePin(md []byte) (*Pin, *Refusal) {
	bad := func(d string) (*Pin, *Refusal) { return nil, refuse("pin_invalid", d) }
	// Rule 1: size and encoding of the whole file.
	if len(md) > MaxBytes {
		return nil, refuse("too_large", "file over 1,048,576 bytes")
	}
	if !utf8.Valid(md) {
		return nil, refuse("invalid_utf8", "not valid UTF-8")
	}
	// Rule 2: lines end with LF or CRLF; the first is exactly "---".
	// A CR is part of a line ending only when an LF follows it, so the last
	// piece, which no LF follows, keeps any CR it ends with.
	lines := bytes.Split(md, []byte("\n"))
	line := func(i int) string {
		if i == len(lines)-1 {
			return string(lines[i])
		}
		return strings.TrimSuffix(string(lines[i]), "\r")
	}
	if line(0) != "---" {
		return bad("first line is not ---")
	}
	// Rules 3 and 4: name: "value" lines, no name twice.
	vals := map[string]string{}
	closed := false
	for i := 1; i < len(lines); i++ {
		ln := line(i)
		if ln == "---" {
			closed = true
			break
		}
		m := rePinLine.FindStringSubmatch(ln)
		if m == nil {
			return bad("line does not match name: \"value\"")
		}
		name, val := m[1], m[2]
		if utf8.RuneCountInString(val) > 2048 {
			return bad("value over 2,048 characters")
		}
		for _, c := range val {
			if c < 0x20 {
				return bad("code point below U+0020 in value")
			}
		}
		if _, dup := vals[name]; dup {
			return bad("name appears twice: " + name)
		}
		vals[name] = val
	}
	if !closed {
		return bad("front matter is not closed")
	}
	// Rule 5: the spec version, decided before rule 6.
	spec, ok := vals["pricebook_spec"]
	if !ok {
		return bad("pricebook_spec is missing")
	}
	if spec != SpecID {
		return nil, refuse("unsupported_spec", spec)
	}
	// Rule 6: the URL and the digest.
	url, ok := vals["pricebook_url"]
	if !ok || !validPinURL(url) {
		return bad("pricebook_url is missing or does not match")
	}
	dg, ok := vals["pricebook_digest"]
	if !ok || !reDigest.MatchString(dg) {
		return bad("pricebook_digest is missing or is not a digest")
	}
	return &Pin{URL: url, Digest: dg}, nil
}

// validPinURL matches https://[!-~]{1,2040}. It is written out because Go's
// regexp package caps repeat counts at 1,000.
func validPinURL(s string) bool {
	rest, ok := strings.CutPrefix(s, "https://")
	if !ok || len(rest) < 1 || len(rest) > 2040 {
		return false
	}
	for i := 0; i < len(rest); i++ {
		if rest[i] < '!' || rest[i] > '~' {
			return false
		}
	}
	return true
}
