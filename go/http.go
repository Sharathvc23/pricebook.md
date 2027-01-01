// Zero-dependency net/http handlers for serving pricebooks and accepting receipts.

package pricebook

import (
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

// MaxAcceptBodyBytes bounds the HTTP body size read by AcceptHandler.
const MaxAcceptBodyBytes = MaxBytes + MaxReceiptBytes + 65536

// HTTPHandlerOptions configures AcceptHandler, UsageHandler and SellerMux.
type HTTPHandlerOptions struct {
	AcceptPath                string // defaults to "/orders"
	UsagePath                 string // defaults to "/usage"
	BuyerFromRequest          func(*http.Request) string
	AllowUnauthenticatedBuyer bool   // false by default: untrusted buyer_id in body/query is ignored
	CORSOrigin                string // optional CORS origin for API routes; static files always allow "*"
	VerifyEntitlement         EntitlementVerifier
	Now                       func() time.Time
}

func setStaticCORS(w http.ResponseWriter) {
	w.Header().Set("Access-Control-Allow-Origin", "*")
	w.Header().Set("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
}

func setAPICORS(w http.ResponseWriter, origin string) {
	if origin == "" {
		return
	}
	w.Header().Set("Access-Control-Allow-Origin", origin)
	w.Header().Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
	w.Header().Set("Access-Control-Allow-Headers", "Content-Type, Authorization")
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	b, _ := json.Marshal(payload)
	b = append(b, '\n')
	w.Header().Set("Content-Length", strconv.Itoa(len(b)))
	w.WriteHeader(status)
	_, _ = w.Write(b)
}

func resolveStatic(path string) (relative, contentType string, ok bool) {
	switch path {
	case "/.well-known/pricebook.json":
		return filepath.Join(".well-known", "pricebook.json"), "application/json", true
	case "/.well-known/pricebook-keys.json":
		return filepath.Join(".well-known", "pricebook-keys.json"), "application/json", true
	case "/PRICEBOOK.md":
		return "PRICEBOOK.md", "text/markdown; charset=utf-8", true
	}
	const prefix = "/.well-known/pricebook/"
	if strings.HasPrefix(path, prefix) && strings.HasSuffix(path, ".json") {
		book := path[len(prefix) : len(path)-len(".json")]
		if !strings.Contains(book, "/") && reBook.MatchString(book) && book != DefaultBook {
			return filepath.Join(".well-known", "pricebook", book+".json"), "application/json", true
		}
	}
	return "", "", false
}

// StaticHandler serves /.well-known/pricebook.json, /.well-known/pricebook/<book>.json,
// /.well-known/pricebook-keys.json and /PRICEBOOK.md from siteDir as exact raw bytes
// with Access-Control-Allow-Origin: * and Cache-Control: no-transform.
func StaticHandler(siteDir string) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rel, contentType, ok := resolveStatic(r.URL.Path)
		if !ok {
			setStaticCORS(w)
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "not_found"})
			return
		}
		if r.Method == http.MethodOptions {
			setStaticCORS(w)
			w.WriteHeader(http.StatusNoContent)
			return
		}
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			setStaticCORS(w)
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "method_not_allowed"})
			return
		}
		data, err := os.ReadFile(filepath.Join(siteDir, rel))
		if err != nil {
			setStaticCORS(w)
			if os.IsNotExist(err) {
				writeJSON(w, http.StatusNotFound, map[string]string{"error": "not_found"})
				return
			}
			writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "read_failed"})
			return
		}
		setStaticCORS(w)
		w.Header().Set("Content-Type", contentType)
		w.Header().Set("Content-Length", strconv.Itoa(len(data)))
		w.Header().Set("Cache-Control", "no-transform")
		w.WriteHeader(http.StatusOK)
		if r.Method != http.MethodHead {
			_, _ = w.Write(data)
		}
	})
}

// AcceptHandler handles POST requests carrying {"request", "receipt_digest" | "receipt", ...}.
// Parses the outer JSON envelope under the strict JSON profile (rejecting duplicate keys,
// floats and oversized payloads).
func AcceptHandler(acceptor *Acceptor, opts HTTPHandlerOptions) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		setAPICORS(w, opts.CORSOrigin)
		if r.Method == http.MethodOptions && opts.CORSOrigin != "" {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		if r.Method != http.MethodPost {
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "method_not_allowed"})
			return
		}
		if r.ContentLength > MaxAcceptBodyBytes {
			writeJSON(w, http.StatusRequestEntityTooLarge, map[string]any{"accepted": false, "reason": "too_large", "problem": "request body exceeds maximum size"})
			return
		}
		body, err := io.ReadAll(io.LimitReader(r.Body, MaxAcceptBodyBytes+1))
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"accepted": false, "reason": "bad_request", "problem": "failed to read body"})
			return
		}
		if len(body) > MaxAcceptBodyBytes {
			writeJSON(w, http.StatusRequestEntityTooLarge, map[string]any{"accepted": false, "reason": "too_large", "problem": "request body exceeds maximum size"})
			return
		}
		envV, ref := parse(body, true, MaxAcceptBodyBytes)
		if ref != nil {
			status := http.StatusBadRequest
			if ref.Reason == "too_large" {
				status = http.StatusRequestEntityTooLarge
			}
			writeJSON(w, status, map[string]any{"accepted": false, "reason": ref.Reason, "problem": ref.Detail})
			return
		}
		if envV.K != KObj {
			writeJSON(w, http.StatusBadRequest, map[string]any{"accepted": false, "reason": "bad_request", "problem": "acceptance payload must be a JSON object"})
			return
		}
		reqV := envV.Get("request")
		if reqV == nil || reqV.K != KObj {
			writeJSON(w, http.StatusBadRequest, map[string]any{"accepted": false, "reason": "bad_request", "problem": "acceptance payload must include a request object"})
			return
		}
		var claimed []byte
		if digV := envV.Get("receipt_digest"); digV != nil && digV.K == KStr {
			claimed = []byte(digV.S)
		} else if recV := envV.Get("receipt"); recV != nil && recV.K == KObj {
			claimed = Canonical(recV)
		} else {
			writeJSON(w, http.StatusBadRequest, map[string]any{"accepted": false, "reason": "bad_request", "problem": "acceptance payload must include receipt_digest or receipt"})
			return
		}

		var bodyBuyerID string
		if bV := envV.Get("buyer_id"); bV != nil {
			if bV.K == KStr {
				bodyBuyerID = bV.S
			} else if bV.K != KNull {
				writeJSON(w, http.StatusBadRequest, map[string]any{"accepted": false, "reason": "bad_request", "problem": "buyer_id must be a string"})
				return
			}
		}
		var period string
		if pV := envV.Get("period"); pV != nil {
			if pV.K == KStr {
				period = pV.S
			} else if pV.K != KNull {
				writeJSON(w, http.StatusBadRequest, map[string]any{"accepted": false, "reason": "bad_request", "problem": "period must be a string"})
				return
			}
		}

		var buyerID string
		if opts.BuyerFromRequest != nil {
			buyerID = opts.BuyerFromRequest(r)
		} else if opts.AllowUnauthenticatedBuyer {
			buyerID = bodyBuyerID
		}
		var now time.Time
		if opts.Now != nil {
			now = opts.Now()
		}
		res, err := acceptor.Accept(Canonical(reqV), claimed, AcceptOptions{
			BuyerID:           buyerID,
			Period:            period,
			Now:               now,
			VerifyEntitlement: opts.VerifyEntitlement,
		})
		if err != nil {
			writeJSON(w, http.StatusInternalServerError, map[string]any{"accepted": false, "reason": "internal_error", "problem": err.Error()})
			return
		}
		status := http.StatusUnprocessableEntity
		if res.Accepted {
			status = http.StatusOK
		} else if res.Reason == "already_accepted" {
			status = http.StatusConflict
		} else if res.FailedStep == 2 {
			status = http.StatusBadRequest
		}
		// Omit verbose nested Check from HTTP wire response; top-level fields carry verdict & reason.
		wire := *res
		wire.Check = nil
		writeJSON(w, status, wire)
	})
}

// UsageHandler handles GET prior-usage queries (SPEC 9.6).
// Fails closed with 401 Unauthorized unless BuyerFromRequest returns a non-empty buyer ID
// (or AllowUnauthenticatedBuyer is explicitly enabled for local testing).
func UsageHandler(acceptor *Acceptor, opts HTTPHandlerOptions) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		setAPICORS(w, opts.CORSOrigin)
		if r.Method == http.MethodOptions && opts.CORSOrigin != "" {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		if r.Method != http.MethodGet {
			writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "method_not_allowed"})
			return
		}
		q := r.URL.Query()
		var buyerID string
		if opts.BuyerFromRequest != nil {
			buyerID = opts.BuyerFromRequest(r)
		} else if opts.AllowUnauthenticatedBuyer {
			buyerID = q.Get("buyer_id")
		}
		if buyerID == "" {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "unauthorized"})
			return
		}
		var now time.Time
		if opts.Now != nil {
			now = opts.Now()
		}
		usage, err := acceptor.PriorUsage(buyerID, q.Get("period"), q["item"], now)
		if err != nil {
			writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"buyer_id": buyerID, "usage": usage})
	})
}

// SellerMux returns an *http.ServeMux serving static pricebook files, receipt acceptance
// (default "/orders") and prior-usage lookup (default "/usage").
func SellerMux(siteDir string, acceptor *Acceptor, opts HTTPHandlerOptions) *http.ServeMux {
	acceptPath := opts.AcceptPath
	if acceptPath == "" {
		acceptPath = "/orders"
	}
	usagePath := opts.UsagePath
	if usagePath == "" {
		usagePath = "/usage"
	}
	mux := http.NewServeMux()
	static := StaticHandler(siteDir)
	mux.Handle("/.well-known/", static)
	mux.Handle("/PRICEBOOK.md", static)
	mux.Handle(acceptPath, AcceptHandler(acceptor, opts))
	mux.Handle(usagePath, UsageHandler(acceptor, opts))
	return mux
}
