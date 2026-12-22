// Command adapter connects the Go implementation to the conformance runner.
//
// Run it from the repository root with:
//
//	python3 conformance/run.py -- go run ./go/cmd/adapter
//
// or build it first (cd go && go build -o /tmp/pricebook-adapter ./cmd/adapter) and give
// the binary. It reads one JSON request per line and writes one JSON reply per line, as
// conformance/README.md defines.
package main

import (
	"bufio"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"os"

	pb "github.com/Sharathvc23/pricebook.md/go"
)

type reply map[string]any

func str(v *pb.Value, name string) string {
	if x := v.Get(name); x != nil && x.K == pb.KStr {
		return x.S
	}
	return ""
}

func optStr(v *pb.Value, name string) *string {
	if x := v.Get(name); x != nil && x.K == pb.KStr {
		return &x.S
	}
	return nil
}

func unb64(v *pb.Value, name string) []byte {
	b, err := base64.StdEncoding.DecodeString(str(v, name))
	if err != nil {
		panic(fmt.Sprintf("%s is not base64", name))
	}
	return b
}

func refused(r *pb.Refusal) reply { return reply{"ok": false, "reason": r.Reason, "detail": r.Detail} }

func handle(req *pb.Value) reply {
	switch str(req, "op") {
	case "hello":
		return reply{"name": "pricebook.md/go", "spec": "pricebook.md/0.2"}
	case "parse":
		in := unb64(req, "bytes_b64")
		parse := pb.Parse
		if str(req, "limit") == "receipt" {
			parse = pb.ParseReceipt
		}
		v, r := parse(in)
		if r != nil {
			return refused(r)
		}
		return reply{"ok": true, "canonical_b64": base64.StdEncoding.EncodeToString(pb.Canonical(v)), "digest": pb.Digest(v)}
	case "validate":
		body, r := pb.ValidateBody(req.Get("pricebook"))
		if r != nil {
			return refused(r)
		}
		return reply{"ok": true, "pricebook_digest": body.Digest}
	case "verify":
		var res *pb.Verified
		var r *pb.Refusal
		if req.Get("keys_b64") != nil {
			res, r = pb.Verify(unb64(req, "file_b64"), unb64(req, "keys_b64"), optStr(req, "origin"), optStr(req, "book"), optStr(req, "pin"))
		} else {
			res, r = pb.VerifyParsed(unb64(req, "file_b64"), req.Get("keys"), optStr(req, "origin"), optStr(req, "book"), optStr(req, "pin"))
		}
		if r != nil {
			return refused(r)
		}
		return reply{"ok": true, "pricebook_digest": res.Digest, "key_id": res.KeyID}
	case "pin":
		pin, r := pb.ParsePin(unb64(req, "markdown_b64"))
		if r != nil {
			return refused(r)
		}
		return reply{"ok": true, "url": pin.URL, "digest": pin.Digest}
	case "succession":
		body, r := pb.ValidateBody(req.Get("candidate"))
		if r != nil {
			return refused(r)
		}
		var known *pb.Known
		if k := req.Get("known"); k != nil && k.K == pb.KObj {
			known = &pb.Known{Serial: k.Get("serial").I, Digest: str(k, "digest")}
		}
		res, r := pb.Succeed(known, body)
		if r != nil {
			return refused(r)
		}
		return reply{"ok": true, "result": res}
	case "evaluate":
		rec, r := pb.Evaluate(req.Get("pricebook"), req.Get("request"))
		if r != nil {
			return refused(r)
		}
		return reply{"ok": true, "receipt_b64": base64.StdEncoding.EncodeToString(pb.Canonical(rec))}
	}
	return reply{"unsupported": true}
}

func main() {
	in := bufio.NewReader(os.Stdin) // a Reader, not a Scanner: a line can be megabytes long
	out := bufio.NewWriter(os.Stdout)
	enc := json.NewEncoder(out)
	for {
		line, err := in.ReadBytes('\n')
		if len(line) > 0 {
			req, r := pb.ParseLenient(line)
			if r != nil {
				fmt.Fprintln(os.Stderr, "adapter: request is not JSON:", r)
				os.Exit(2)
			}
			if err := enc.Encode(handle(req)); err != nil {
				fmt.Fprintln(os.Stderr, "adapter:", err)
				os.Exit(2)
			}
			out.Flush()
		}
		if err == io.EOF {
			return
		}
		if err != nil {
			fmt.Fprintln(os.Stderr, "adapter:", err)
			os.Exit(2)
		}
	}
}
