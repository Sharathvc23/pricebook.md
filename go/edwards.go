// Curve checks that SPEC sections 5.2 and 5.3 require and crypto/ed25519 does
// not make: strict point decoding (RFC 8032 section 5.1.3) and the test for
// the eight points of small order. Everything here handles public values
// only, so plain math/big arithmetic is used.

package pricebook

import "math/big"

var (
	// fieldP is 2^255 - 19.
	fieldP = func() *big.Int {
		p := new(big.Int).Lsh(big.NewInt(1), 255)
		return p.Sub(p, big.NewInt(19))
	}()
	// curveD is -121665/121666 mod p.
	curveD = func() *big.Int {
		d := new(big.Int).ModInverse(big.NewInt(121666), fieldP)
		d.Mul(d, big.NewInt(-121665))
		return d.Mod(d, fieldP)
	}()
	// groupL is the order of the base point: 2^252 + 27742317777372353535851937790883648493.
	groupL = func() *big.Int {
		l, _ := new(big.Int).SetString("27742317777372353535851937790883648493", 10)
		return l.Add(l, new(big.Int).Lsh(big.NewInt(1), 252))
	}()
)

// point is a point of edwards25519 in affine coordinates.
type point struct{ x, y *big.Int }

// littleEndian reads b as a little-endian integer.
func littleEndian(b []byte) *big.Int {
	be := make([]byte, len(b))
	for i, c := range b {
		be[len(b)-1-i] = c
	}
	return new(big.Int).SetBytes(be)
}

// decodePoint decodes 32 bytes by RFC 8032 section 5.1.3. It refuses a y
// coordinate that is not below p, a y with no matching x, and x = 0 with the
// sign bit set.
func decodePoint(b []byte) (*point, bool) {
	if len(b) != 32 {
		return nil, false
	}
	sign := uint(b[31] >> 7)
	yb := make([]byte, 32)
	copy(yb, b)
	yb[31] &= 0x7f
	y := littleEndian(yb)
	if y.Cmp(fieldP) >= 0 {
		return nil, false
	}
	// x^2 = (y^2 - 1) / (d*y^2 + 1)
	yy := new(big.Int).Mul(y, y)
	yy.Mod(yy, fieldP)
	u := new(big.Int).Sub(yy, big.NewInt(1))
	u.Mod(u, fieldP)
	v := new(big.Int).Mul(curveD, yy)
	v.Add(v, big.NewInt(1))
	v.Mod(v, fieldP)
	xx := new(big.Int).ModInverse(v, fieldP) // d is not a square, so v is never 0
	xx.Mul(xx, u)
	xx.Mod(xx, fieldP)
	x := new(big.Int).ModSqrt(xx, fieldP)
	if x == nil {
		return nil, false
	}
	if x.Sign() == 0 && sign == 1 {
		return nil, false
	}
	if x.Bit(0) != sign {
		x.Sub(fieldP, x)
	}
	return &point{x, y}, true
}

// add returns a + b by the complete addition law of the twisted Edwards
// curve -x^2 + y^2 = 1 + d*x^2*y^2.
func (a *point) add(b *point) *point {
	x1y2 := new(big.Int).Mul(a.x, b.y)
	x2y1 := new(big.Int).Mul(b.x, a.y)
	y1y2 := new(big.Int).Mul(a.y, b.y)
	x1x2 := new(big.Int).Mul(a.x, b.x)
	t := new(big.Int).Mul(x1x2, y1y2)
	t.Mod(t, fieldP)
	t.Mul(t, curveD)
	t.Mod(t, fieldP)
	one := big.NewInt(1)
	dx := new(big.Int).Add(one, t)
	dy := new(big.Int).Sub(one, t)
	dx.ModInverse(dx.Mod(dx, fieldP), fieldP)
	dy.ModInverse(dy.Mod(dy, fieldP), fieldP)
	x3 := x1y2.Add(x1y2, x2y1)
	x3.Mul(x3, dx)
	x3.Mod(x3, fieldP)
	y3 := y1y2.Add(y1y2, x1x2)
	y3.Mul(y3, dy)
	y3.Mod(y3, fieldP)
	return &point{x3, y3}
}

// isIdentity reports whether a is the neutral element (0, 1).
func (a *point) isIdentity() bool {
	return a.x.Sign() == 0 && a.y.Cmp(big.NewInt(1)) == 0
}

// smallOrder reports whether a is one of the eight points of small order,
// that is, whether [8]a is the identity.
func (a *point) smallOrder() bool {
	p := a
	for i := 0; i < 3; i++ {
		p = p.add(p)
	}
	return p.isIdentity()
}

// scalarMult returns [k]a, for tests.
func (a *point) scalarMult(k *big.Int) *point {
	r := &point{big.NewInt(0), big.NewInt(1)}
	for i := k.BitLen() - 1; i >= 0; i-- {
		r = r.add(r)
		if k.Bit(i) == 1 {
			r = r.add(a)
		}
	}
	return r
}
