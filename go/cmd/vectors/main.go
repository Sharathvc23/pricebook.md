// Command vectors runs the seven conformance vector files.
package main

import (
	"bytes"
	"encoding/base64"
	"fmt"
	"os"
	"path/filepath"

	pb "github.com/Sharathvc23/pricebook.md/go"
)

type result struct {
	id       string
	ok       bool
	expected string
	got      string
}

func load(dir, name string) *pb.Value {
	b, err := os.ReadFile(filepath.Join(dir, name))
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	v, r := pb.ParseLenient(b)
	if r != nil {
		fmt.Fprintln(os.Stderr, name, r)
		os.Exit(2)
	}
	return v
}

func str(v *pb.Value, name string) string {
	x := v.Get(name)
	if x == nil || x.K != pb.KStr {
		return ""
	}
	return x.S
}

func optStr(v *pb.Value, name string) *string {
	x := v.Get(name)
	if x == nil || x.K != pb.KStr {
		return nil
	}
	return &x.S
}

func b64(v *pb.Value, name string) []byte {
	b, err := base64.StdEncoding.DecodeString(str(v, name))
	if err != nil {
		panic(err)
	}
	return b
}

func boolOf(v *pb.Value, name string) bool {
	x := v.Get(name)
	return x != nil && x.K == pb.KBool && x.B
}

func clip(s string) string {
	if len(s) > 1500 {
		return s[:1500] + "...(" + fmt.Sprint(len(s)) + " bytes)"
	}
	return s
}

func runParse(c *pb.Value) (string, string) {
	exp := c.Get("expect")
	in := b64(c, "input_b64")
	v, r := pb.Parse(in)
	var got string
	if r != nil {
		got = "refused " + r.Reason
	} else {
		canon := pb.Canonical(v)
		got = fmt.Sprintf("ok canonical=%q digest=%s is_canonical=%v", canon, pb.Digest(v), bytes.Equal(canon, in))
	}
	var want string
	if boolOf(exp, "ok") {
		want = fmt.Sprintf("ok canonical=%q digest=%s is_canonical=%v", b64(exp, "canonical_b64"), str(exp, "digest"), boolOf(exp, "is_canonical"))
	} else {
		want = "refused " + str(exp, "reason")
	}
	return want, got
}

func runSchema(c *pb.Value) (string, string) {
	exp := c.Get("expect")
	body, r := pb.ValidateBody(c.Get("pricebook"))
	var got string
	if r != nil {
		got = "refused " + r.Reason + " (" + r.Detail + ")"
	} else {
		got = "ok " + body.Digest
	}
	var want string
	if boolOf(exp, "ok") {
		want = "ok " + str(exp, "pricebook_digest")
	} else {
		want = "refused " + str(exp, "reason")
		if r != nil && r.Reason == str(exp, "reason") {
			got = want
		}
	}
	return want, got
}

func runVerify(c *pb.Value) (string, string) {
	exp := c.Get("expect")
	var res *pb.Verified
	var r *pb.Refusal
	if c.Get("keys_b64") != nil {
		res, r = pb.Verify(b64(c, "file_b64"), b64(c, "keys_b64"), optStr(c, "origin"), optStr(c, "book"), optStr(c, "pin"))
	} else {
		res, r = pb.VerifyParsed(b64(c, "file_b64"), c.Get("keys"), optStr(c, "origin"), optStr(c, "book"), optStr(c, "pin"))
	}
	var got string
	if r != nil {
		got = "failed " + r.Reason
	} else {
		got = "verified " + res.Digest + " " + res.KeyID
	}
	var want string
	if str(exp, "result") == "verified" {
		want = "verified " + str(exp, "pricebook_digest") + " " + str(exp, "key_id")
	} else {
		want = "failed " + str(exp, "reason")
	}
	return want, got
}

func runPin(c *pb.Value) (string, string) {
	exp := c.Get("expect")
	md := []byte(str(c, "markdown"))
	if c.Get("markdown_b64") != nil {
		md = b64(c, "markdown_b64")
	}
	pin, r := pb.ParsePin(md)
	var got string
	if r != nil {
		got = "refused " + r.Reason + " (" + r.Detail + ")"
	} else {
		got = "ok " + pin.URL + " " + pin.Digest
	}
	var want string
	if boolOf(exp, "ok") {
		want = "ok " + str(exp.Get("pin"), "url") + " " + str(exp.Get("pin"), "digest")
	} else {
		want = "refused " + str(exp, "reason")
		if r != nil && r.Reason == str(exp, "reason") {
			got = want
		}
	}
	return want, got
}

func runSuccession(c *pb.Value) (string, string) {
	exp := c.Get("expect")
	var want string
	if boolOf(exp, "ok") {
		want = "ok " + str(exp, "result")
	} else {
		want = "refused " + str(exp, "reason")
	}
	body, r := pb.ValidateBody(c.Get("candidate"))
	if r != nil {
		return want, "candidate refused " + r.Reason + " (" + r.Detail + ")"
	}
	var known *pb.Known
	if k := c.Get("known"); k != nil && k.K == pb.KObj {
		known = &pb.Known{Serial: k.Get("serial").I, Digest: str(k, "digest")}
	}
	res, r := pb.Succeed(known, body)
	if r != nil {
		return want, "refused " + r.Reason
	}
	return want, "ok " + res
}

func runEvaluate(books, c *pb.Value) (string, string) {
	exp := c.Get("expect")
	body := books.Get(str(c, "pricebook"))
	if body == nil {
		return "?", "runner: no pricebook named " + str(c, "pricebook")
	}
	rec, r := pb.Evaluate(body, c.Get("request"))
	var got string
	if r != nil {
		got = "error " + r.Reason + " (" + r.Detail + ")"
	} else {
		got = "receipt " + pb.Digest(rec) + " " + string(pb.Canonical(rec))
	}
	var want string
	if e := exp.Get("error"); e != nil {
		want = "error " + e.S
		if r != nil && r.Reason == e.S {
			got = want
		}
	} else {
		want = "receipt " + str(exp, "receipt_digest") + " " + string(pb.Canonical(exp.Get("receipt")))
	}
	return want, got
}

// runLarge is runEvaluate for large.json, whose cases give only the digest and
// length of the receipt. The receipt is also read back with ParseReceipt, which
// must accept it although it is over the 1 MiB limit of SPEC 3.1 (SPEC 9.4).
func runLarge(books, c *pb.Value) (string, string) {
	exp := c.Get("expect")
	want := fmt.Sprintf("receipt %s %d", str(exp, "receipt_digest"), exp.Get("receipt_length").I)
	body := books.Get(str(c, "pricebook"))
	if body == nil {
		return want, "runner: no pricebook named " + str(c, "pricebook")
	}
	rec, r := pb.Evaluate(body, c.Get("request"))
	if r != nil {
		return want, "error " + r.Reason + " (" + r.Detail + ")"
	}
	canon := pb.Canonical(rec)
	if _, r := pb.ParseReceipt(canon); r != nil {
		return want, "receipt not readable: " + r.Reason
	}
	return want, fmt.Sprintf("receipt %s %d", pb.Digest(rec), len(canon))
}

func main() {
	dir := "../vectors"
	if len(os.Args) > 1 {
		dir = os.Args[1]
	}
	files := []string{"parse", "schema", "verify", "pin", "succession", "evaluate", "large"}
	allPass := true
	totalP, totalN := 0, 0
	for _, f := range files {
		doc := load(dir, f+".json")
		cases := doc.Get("cases").A
		var fails []result
		for _, c := range cases {
			var want, got string
			func() {
				defer func() {
					if x := recover(); x != nil {
						got = fmt.Sprint("PANIC: ", x)
					}
				}()
				switch f {
				case "parse":
					want, got = runParse(c)
				case "schema":
					want, got = runSchema(c)
				case "verify":
					want, got = runVerify(c)
				case "pin":
					want, got = runPin(c)
				case "succession":
					want, got = runSuccession(c)
				case "evaluate":
					want, got = runEvaluate(doc.Get("pricebooks"), c)
				case "large":
					want, got = runLarge(doc.Get("pricebooks"), c)
				}
			}()
			if want != got || want == "" {
				fails = append(fails, result{str(c, "id"), false, want, got})
			}
		}
		pass := len(cases) - len(fails)
		totalP += pass
		totalN += len(cases)
		fmt.Printf("%-16s %d/%d passed\n", f+".json", pass, len(cases))
		for _, x := range fails {
			allPass = false
			fmt.Printf("  FAIL %s\n    expected: %s\n    got:      %s\n", x.id, clip(x.expected), clip(x.got))
		}
	}
	fmt.Printf("TOTAL %d/%d\n", totalP, totalN)
	if !allPass {
		os.Exit(1)
	}
}
