// Package pricebook implements pricebook.md/0.1: strict JSON and canonical
// form, pricebook bodies, signed files and key sets, the PRICEBOOK.md pin,
// succession, and the evaluation of quote requests into receipts.
//
// It was written from the text of SPEC.md alone, without reading any other
// implementation, and uses only the Go standard library.
//
// This file holds the strict JSON profile, the canonical form and digests
// (SPEC section 3).
package pricebook

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"sort"
	"strconv"
	"unicode/utf8"
)

const (
	MaxBytes        = 1048576
	MaxReceiptBytes = 2097152 // SPEC 9.4: receipts only
	MaxDepth        = 32
	MaxSafe         = 9007199254740991 // 2^53 - 1
	SpecID          = "pricebook.md/0.1"
)

// Refusal is a reason code from SPEC section 14.
type Refusal struct {
	Reason string
	Detail string
}

func (r *Refusal) Error() string { return r.Reason + ": " + r.Detail }

func refuse(reason, detail string) *Refusal { return &Refusal{reason, detail} }

type Kind uint8

const (
	KNull Kind = iota
	KBool
	KInt
	KStr
	KArr
	KObj
	KBadNum // only produced by the lenient loader (fraction, exponent, out of range)
)

type Member struct {
	Name string
	Val  *Value
}

type Value struct {
	K   Kind
	B   bool
	I   int64
	S   string
	A   []*Value
	O   []Member
	Raw string // KBadNum: the number as written
}

func (v *Value) Get(name string) *Value {
	if v == nil || v.K != KObj {
		return nil
	}
	for i := range v.O {
		if v.O[i].Name == name {
			return v.O[i].Val
		}
	}
	return nil
}

func Str(s string) *Value   { return &Value{K: KStr, S: s} }
func Int(i int64) *Value    { return &Value{K: KInt, I: i} }
func Arr(a []*Value) *Value { return &Value{K: KArr, A: a} }

type parser struct {
	b      []byte
	i      int
	depth  int
	strict bool
}

// Parse reads a document under the strict profile (SPEC 3.1). It is for every
// document but a receipt: pricebook files, key sets and requests.
func Parse(b []byte) (*Value, *Refusal) { return parse(b, true, MaxBytes) }

// ParseReceipt reads a receipt under the strict profile, with the size limit
// of SPEC 9.4 in place of 1,048,576 bytes (SPEC 9.3 step 3).
func ParseReceipt(b []byte) (*Value, *Refusal) { return parse(b, true, MaxReceiptBytes) }

// ParseLenient reads ordinary JSON. It exists to load the conformance vector
// files, which may hold values the strict profile refuses: it keeps
// non-integer and out-of-range numbers as KBadNum, and has no size, depth or
// key-charset limit.
func ParseLenient(b []byte) (*Value, *Refusal) { return parse(b, false, 0) }

func parse(b []byte, strict bool, limit int) (*Value, *Refusal) {
	if strict && len(b) > limit {
		return nil, refuse("too_large", "document over "+strconv.Itoa(limit)+" bytes")
	}
	if !utf8.Valid(b) {
		return nil, refuse("invalid_utf8", "not valid UTF-8")
	}
	p := &parser{b: b, strict: strict}
	p.ws()
	v, r := p.value()
	if r != nil {
		return nil, r
	}
	p.ws()
	if p.i != len(p.b) {
		return nil, refuse("malformed_json", "trailing data")
	}
	return v, nil
}

func (p *parser) ws() {
	for p.i < len(p.b) {
		switch p.b[p.i] {
		case ' ', '\t', '\n', '\r':
			p.i++
		default:
			return
		}
	}
}

func (p *parser) bad(detail string) *Refusal {
	return refuse("malformed_json", detail+" at byte "+strconv.Itoa(p.i))
}

func (p *parser) value() (*Value, *Refusal) {
	if p.i >= len(p.b) {
		return nil, p.bad("unexpected end")
	}
	c := p.b[p.i]
	switch {
	case c == '{':
		return p.object()
	case c == '[':
		return p.array()
	case c == '"':
		s, r := p.str()
		if r != nil {
			return nil, r
		}
		return &Value{K: KStr, S: s}, nil
	case c == 't':
		return p.lit("true", &Value{K: KBool, B: true})
	case c == 'f':
		return p.lit("false", &Value{K: KBool, B: false})
	case c == 'n':
		return p.lit("null", &Value{K: KNull})
	case c == '-' || (c >= '0' && c <= '9'):
		return p.number()
	}
	return nil, p.bad("unexpected byte")
}

func (p *parser) lit(word string, v *Value) (*Value, *Refusal) {
	if len(p.b)-p.i < len(word) || string(p.b[p.i:p.i+len(word)]) != word {
		return nil, p.bad("bad literal")
	}
	p.i += len(word)
	return v, nil
}

func isDigit(c byte) bool { return c >= '0' && c <= '9' }

func (p *parser) number() (*Value, *Refusal) {
	start := p.i
	neg := false
	if p.b[p.i] == '-' {
		neg = true
		p.i++
	}
	if p.i >= len(p.b) || !isDigit(p.b[p.i]) {
		return nil, p.bad("bad number")
	}
	intStart := p.i
	if p.b[p.i] == '0' {
		p.i++
		if p.i < len(p.b) && isDigit(p.b[p.i]) {
			return nil, p.bad("leading zero")
		}
	} else {
		for p.i < len(p.b) && isDigit(p.b[p.i]) {
			p.i++
		}
	}
	intEnd := p.i
	nonInt := false
	if p.i < len(p.b) && p.b[p.i] == '.' {
		nonInt = true
		p.i++
		if p.i >= len(p.b) || !isDigit(p.b[p.i]) {
			return nil, p.bad("bad fraction")
		}
		for p.i < len(p.b) && isDigit(p.b[p.i]) {
			p.i++
		}
	}
	if p.i < len(p.b) && (p.b[p.i] == 'e' || p.b[p.i] == 'E') {
		nonInt = true
		p.i++
		if p.i < len(p.b) && (p.b[p.i] == '+' || p.b[p.i] == '-') {
			p.i++
		}
		if p.i >= len(p.b) || !isDigit(p.b[p.i]) {
			return nil, p.bad("bad exponent")
		}
		for p.i < len(p.b) && isDigit(p.b[p.i]) {
			p.i++
		}
	}
	raw := string(p.b[start:p.i])
	if nonInt {
		if p.strict {
			return nil, refuse("non_integer_number", raw)
		}
		return &Value{K: KBadNum, Raw: raw}, nil
	}
	digits := string(p.b[intStart:intEnd])
	inRange := len(digits) <= 16
	var n uint64
	if inRange {
		n, _ = strconv.ParseUint(digits, 10, 64)
		inRange = n <= MaxSafe
	}
	if !inRange {
		if p.strict {
			return nil, refuse("integer_out_of_range", raw)
		}
		return &Value{K: KBadNum, Raw: raw}, nil
	}
	i := int64(n)
	if neg {
		i = -i
	}
	return &Value{K: KInt, I: i}, nil
}

func hex4(b []byte) (rune, bool) {
	if len(b) < 4 {
		return 0, false
	}
	var r rune
	for _, c := range b[:4] {
		r <<= 4
		switch {
		case c >= '0' && c <= '9':
			r |= rune(c - '0')
		case c >= 'a' && c <= 'f':
			r |= rune(c-'a') + 10
		case c >= 'A' && c <= 'F':
			r |= rune(c-'A') + 10
		default:
			return 0, false
		}
	}
	return r, true
}

// str parses a string token starting at the opening quote and returns the
// decoded value.
func (p *parser) str() (string, *Refusal) {
	p.i++ // opening quote
	var out []byte
	for {
		if p.i >= len(p.b) {
			return "", p.bad("unterminated string")
		}
		c := p.b[p.i]
		switch {
		case c == '"':
			p.i++
			return string(out), nil
		case c < 0x20:
			return "", p.bad("raw control character in string")
		case c == '\\':
			p.i++
			if p.i >= len(p.b) {
				return "", p.bad("unterminated escape")
			}
			e := p.b[p.i]
			p.i++
			switch e {
			case '"':
				out = append(out, '"')
			case '\\':
				out = append(out, '\\')
			case '/':
				out = append(out, '/')
			case 'b':
				out = append(out, 0x08)
			case 'f':
				out = append(out, 0x0C)
			case 'n':
				out = append(out, 0x0A)
			case 'r':
				out = append(out, 0x0D)
			case 't':
				out = append(out, 0x09)
			case 'u':
				r, ok := hex4(p.b[p.i:])
				if !ok {
					return "", p.bad("bad \\u escape")
				}
				p.i += 4
				if r >= 0xDC00 && r <= 0xDFFF {
					return "", refuse("invalid_string", "lone low surrogate")
				}
				if r >= 0xD800 && r <= 0xDBFF {
					// must be followed by \uDC00..\uDFFF
					if p.i+6 <= len(p.b) && p.b[p.i] == '\\' && p.b[p.i+1] == 'u' {
						lo, ok2 := hex4(p.b[p.i+2:])
						if ok2 && lo >= 0xDC00 && lo <= 0xDFFF {
							p.i += 6
							r = 0x10000 + (r-0xD800)<<10 + (lo - 0xDC00)
						} else {
							return "", refuse("invalid_string", "lone high surrogate")
						}
					} else {
						return "", refuse("invalid_string", "lone high surrogate")
					}
				}
				out = utf8.AppendRune(out, r)
			default:
				return "", p.bad("bad escape")
			}
		default:
			out = append(out, c)
			p.i++
		}
	}
}

func (p *parser) enter() *Refusal {
	p.depth++
	if p.strict && p.depth > MaxDepth {
		return refuse("too_deep", "nested more than 32 deep")
	}
	return nil
}

func (p *parser) array() (*Value, *Refusal) {
	if r := p.enter(); r != nil {
		return nil, r
	}
	p.i++
	v := &Value{K: KArr, A: []*Value{}}
	p.ws()
	if p.i < len(p.b) && p.b[p.i] == ']' {
		p.i++
		p.depth--
		return v, nil
	}
	for {
		p.ws()
		e, r := p.value()
		if r != nil {
			return nil, r
		}
		v.A = append(v.A, e)
		p.ws()
		if p.i >= len(p.b) {
			return nil, p.bad("unterminated array")
		}
		if p.b[p.i] == ',' {
			p.i++
			continue
		}
		if p.b[p.i] == ']' {
			p.i++
			p.depth--
			return v, nil
		}
		return nil, p.bad("expected , or ]")
	}
}

func (p *parser) object() (*Value, *Refusal) {
	if r := p.enter(); r != nil {
		return nil, r
	}
	p.i++
	v := &Value{K: KObj, O: []Member{}}
	seen := map[string]bool{}
	p.ws()
	if p.i < len(p.b) && p.b[p.i] == '}' {
		p.i++
		p.depth--
		return v, nil
	}
	for {
		p.ws()
		if p.i >= len(p.b) || p.b[p.i] != '"' {
			return nil, p.bad("expected member name")
		}
		name, r := p.str()
		if r != nil {
			return nil, r
		}
		if p.strict {
			for i := 0; i < len(name); i++ {
				if name[i] >= 0x80 {
					return nil, refuse("non_ascii_key", "member name outside ASCII")
				}
			}
		}
		if seen[name] {
			return nil, refuse("duplicate_key", "duplicate member "+strconv.Quote(name))
		}
		seen[name] = true
		p.ws()
		if p.i >= len(p.b) || p.b[p.i] != ':' {
			return nil, p.bad("expected :")
		}
		p.i++
		p.ws()
		e, r := p.value()
		if r != nil {
			return nil, r
		}
		v.O = append(v.O, Member{name, e})
		p.ws()
		if p.i >= len(p.b) {
			return nil, p.bad("unterminated object")
		}
		if p.b[p.i] == ',' {
			p.i++
			continue
		}
		if p.b[p.i] == '}' {
			p.i++
			p.depth--
			return v, nil
		}
		return nil, p.bad("expected , or }")
	}
}

// Canonical returns the canonical form (SPEC 3.2).
func Canonical(v *Value) []byte {
	var buf bytes.Buffer
	writeCanon(&buf, v)
	return buf.Bytes()
}

const hexdigits = "0123456789abcdef"

func writeString(buf *bytes.Buffer, s string) {
	buf.WriteByte('"')
	for i := 0; i < len(s); i++ {
		c := s[i]
		switch {
		case c == '"':
			buf.WriteString(`\"`)
		case c == '\\':
			buf.WriteString(`\\`)
		case c == 0x08:
			buf.WriteString(`\b`)
		case c == 0x09:
			buf.WriteString(`\t`)
		case c == 0x0A:
			buf.WriteString(`\n`)
		case c == 0x0C:
			buf.WriteString(`\f`)
		case c == 0x0D:
			buf.WriteString(`\r`)
		case c < 0x20:
			buf.WriteString(`\u00`)
			buf.WriteByte(hexdigits[c>>4])
			buf.WriteByte(hexdigits[c&15])
		default:
			buf.WriteByte(c)
		}
	}
	buf.WriteByte('"')
}

func writeCanon(buf *bytes.Buffer, v *Value) {
	switch v.K {
	case KNull:
		buf.WriteString("null")
	case KBool:
		if v.B {
			buf.WriteString("true")
		} else {
			buf.WriteString("false")
		}
	case KInt:
		buf.WriteString(strconv.FormatInt(v.I, 10))
	case KBadNum:
		// Not representable; only reachable from the lenient loader.
		buf.WriteString(v.Raw)
	case KStr:
		writeString(buf, v.S)
	case KArr:
		buf.WriteByte('[')
		for i, e := range v.A {
			if i > 0 {
				buf.WriteByte(',')
			}
			writeCanon(buf, e)
		}
		buf.WriteByte(']')
	case KObj:
		ms := make([]Member, len(v.O))
		copy(ms, v.O)
		sort.Slice(ms, func(i, j int) bool { return ms[i].Name < ms[j].Name })
		buf.WriteByte('{')
		for i, m := range ms {
			if i > 0 {
				buf.WriteByte(',')
			}
			writeString(buf, m.Name)
			buf.WriteByte(':')
			writeCanon(buf, m.Val)
		}
		buf.WriteByte('}')
	}
}

// Digest returns "sha256:" + hex(SHA-256(canonical(v))) (SPEC 3.3).
func Digest(v *Value) string {
	h := sha256.Sum256(Canonical(v))
	return "sha256:" + hex.EncodeToString(h[:])
}

// hasBadNum reports whether a lenient-loaded value holds a number the strict
// profile would have refused.
func hasBadNum(v *Value) bool {
	switch v.K {
	case KBadNum:
		return true
	case KArr:
		for _, e := range v.A {
			if hasBadNum(e) {
				return true
			}
		}
	case KObj:
		for _, m := range v.O {
			if hasBadNum(m.Val) {
				return true
			}
		}
	}
	return false
}
