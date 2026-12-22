// Command fuzzcheck is the Go half of tools/fuzz_diff.py. It reads the cases
// the Python side wrote, does the same work with this implementation, and
// reports every difference.
package main

import (
	"bufio"
	"bytes"
	"encoding/base64"
	"fmt"
	"io"
	"os"

	pb "github.com/Sharathvc23/pricebook.md/go"
)

// reading holds the reasons of SPEC section 3.1. Which one is reported for a
// document with several of those defects is left open by the specification.
var reading = map[string]bool{
	"too_large": true, "invalid_utf8": true, "malformed_json": true, "duplicate_key": true,
	"non_integer_number": true, "integer_out_of_range": true, "invalid_string": true,
	"non_ascii_key": true, "too_deep": true,
}

func str(v *pb.Value, name string) string {
	x := v.Get(name)
	if x == nil || x.K != pb.KStr {
		return ""
	}
	return x.S
}

func raw(v *pb.Value, name string) []byte {
	b, err := base64.StdEncoding.DecodeString(str(v, name))
	if err != nil {
		panic(err)
	}
	return b
}

// outcome is "ok <canonical>" or "no <reason>".
func outcome(v *pb.Value, r *pb.Refusal) string {
	if r != nil {
		return "no " + r.Reason
	}
	return "ok " + string(pb.Canonical(v))
}

func run(record *pb.Value) (want, got string, readingOnly bool) {
	exp := record.Get("expect")
	kind := str(record, "kind")
	if kind == "verify" {
		origin := str(record, "origin")
		res, r := pb.VerifyParsed(raw(record, "file_b64"), record.Get("keys"), &origin, nil, nil)
		if r != nil {
			got = "failed " + r.Reason
		} else {
			got = "verified " + res.Digest + " " + res.KeyID
		}
		if str(exp, "result") == "verified" {
			want = "verified " + str(exp, "pricebook_digest") + " " + str(exp, "key_id")
		} else {
			want = "failed " + str(exp, "reason")
		}
		return want, got, r != nil && reading[r.Reason] && reading[str(exp, "reason")]
	}
	if ok := exp.Get("ok"); ok != nil && ok.B {
		want = "ok " + str(exp, "canonical")
	} else {
		want = "no " + str(exp, "reason")
	}
	switch kind {
	case "evaluate":
		got = outcome(pb.Evaluate(record.Get("pricebook"), record.Get("request")))
	case "schema":
		body, r := pb.ValidateBody(record.Get("pricebook"))
		if r != nil {
			got = "no " + r.Reason
		} else {
			got = "ok " + string(pb.Canonical(pb.Str(body.Digest)))
		}
	case "parse":
		v, r := pb.Parse(raw(record, "input_b64"))
		got = outcome(v, r)
		readingOnly = r != nil && want != "" && want[:2] == "no"
	default:
		got = "unknown kind " + kind
	}
	return want, got, readingOnly
}

func main() {
	file, err := os.Open(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	defer file.Close()
	reader := bufio.NewReaderSize(file, 1<<20)
	counts := map[string]int{}
	total, differences, reasonOnly, shown := 0, 0, 0, 0
	for {
		line, err := reader.ReadBytes('\n')
		if len(bytes.TrimSpace(line)) > 0 {
			record, refusal := pb.ParseLenient(line)
			if refusal != nil {
				fmt.Fprintln(os.Stderr, "case", total, "is not readable:", refusal)
				os.Exit(2)
			}
			counts[str(record, "kind")]++
			var want, got string
			var readingOnly bool
			func() {
				defer func() {
					if x := recover(); x != nil {
						got = fmt.Sprint("CRASH ", x)
					}
				}()
				want, got, readingOnly = run(record)
			}()
			switch {
			case want == got:
			case readingOnly:
				reasonOnly++
			default:
				differences++
				if shown < 5 {
					shown++
					fmt.Printf("case %d (%s)\n  python: %.600s\n  go:     %.600s\n", total, str(record, "kind"), want, got)
				}
			}
			total++
		}
		if err == io.EOF {
			break
		}
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(2)
		}
	}
	fmt.Printf("go side: %d cases %v; differences %d; documents refused by both for different section 3.1 reasons (allowed) %d\n", total, counts, differences, reasonOnly)
	if differences != 0 {
		os.Exit(1)
	}
}
