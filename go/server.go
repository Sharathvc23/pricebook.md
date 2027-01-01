// Seller-side receipt acceptance, archive lookup, replay protection and usage tracking
// (SPEC sections 9.3, 9.6, 11 "Accepting seller" and 12).

package pricebook

import (
	"fmt"
	"math/big"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"
)

type archiveEntry struct {
	bytes []byte
	book  string
	body  *Body
}

// Archive holds a seller's current and archived signed pricebook files by
// pricebook_digest alongside the live key set. Calling SetKeys immediately
// applies min_serial withdrawals or key removals to subsequent acceptances.
type Archive struct {
	Origin  string
	mu      sync.RWMutex
	keys    []byte
	entries map[string]archiveEntry
}

// NewArchive creates a seller archive for origin with keys and optional signed files.
func NewArchive(origin string, keys []byte, files ...[]byte) (*Archive, error) {
	if !validOrigin(origin) {
		return nil, fmt.Errorf("%q is not a valid seller origin", origin)
	}
	a := &Archive{
		Origin:  origin,
		entries: map[string]archiveEntry{},
	}
	if err := a.SetKeys(keys); err != nil {
		return nil, err
	}
	for _, f := range files {
		if _, err := a.AddFile(f); err != nil {
			return nil, err
		}
	}
	return a, nil
}

// LoadArchiveDir loads keys and books from a pricebook build site directory and
// an optional archive directory holding older signed pricebooks.
func LoadArchiveDir(origin, siteDir, archiveDir string) (*Archive, error) {
	keysPath := filepath.Join(siteDir, ".well-known", "pricebook-keys.json")
	keys, err := os.ReadFile(keysPath)
	if err != nil {
		return nil, fmt.Errorf("cannot read %s: %w", keysPath, err)
	}
	a, err := NewArchive(origin, keys)
	if err != nil {
		return nil, err
	}
	defaultPath := filepath.Join(siteDir, ".well-known", "pricebook.json")
	if data, err := os.ReadFile(defaultPath); err == nil {
		if _, err := a.AddFile(data); err != nil {
			return nil, err
		}
	} else if !os.IsNotExist(err) {
		return nil, err
	}
	for _, dir := range []string{filepath.Join(siteDir, ".well-known", "pricebook"), archiveDir} {
		if dir == "" {
			continue
		}
		entries, err := os.ReadDir(dir)
		if err != nil {
			if os.IsNotExist(err) {
				continue
			}
			return nil, err
		}
		for _, ent := range entries {
			if ent.IsDir() || !strings.HasSuffix(ent.Name(), ".json") {
				continue
			}
			data, err := os.ReadFile(filepath.Join(dir, ent.Name()))
			if err != nil {
				return nil, err
			}
			if _, err := a.AddFile(data); err != nil {
				return nil, err
			}
		}
	}
	return a, nil
}

// SetKeys validates and replaces the active JWK Set bytes.
func (a *Archive) SetKeys(keys []byte) error {
	if _, ref := ParseKeySetBytes(keys); ref != nil {
		return ref
	}
	cp := append([]byte(nil), keys...)
	a.mu.Lock()
	a.keys = cp
	a.mu.Unlock()
	return nil
}

// CurrentKeys returns a copy of the active JWK Set bytes.
func (a *Archive) CurrentKeys() []byte {
	a.mu.RLock()
	defer a.mu.RUnlock()
	return append([]byte(nil), a.keys...)
}

// AddFile verifies a signed pricebook file against the archive's origin and
// current keys, indexes it by pricebook_digest, and returns that digest.
func (a *Archive) AddFile(data []byte) (string, error) {
	cp := append([]byte(nil), data...)
	origin := a.Origin
	verified, ref := Verify(cp, a.CurrentKeys(), &origin, nil, nil)
	if ref != nil {
		return "", ref
	}
	a.mu.Lock()
	a.entries[verified.Digest] = archiveEntry{
		bytes: cp,
		book:  verified.Body.Book,
		body:  verified.Body,
	}
	a.mu.Unlock()
	return verified.Digest, nil
}

// Digests returns all pricebook digests currently indexed in the archive.
func (a *Archive) Digests() []string {
	a.mu.RLock()
	defer a.mu.RUnlock()
	out := make([]string, 0, len(a.entries))
	for d := range a.entries {
		out = append(out, d)
	}
	sort.Strings(out)
	return out
}

func (a *Archive) get(pricebookDigest string) (archiveEntry, bool) {
	a.mu.RLock()
	defer a.mu.RUnlock()
	e, ok := a.entries[pricebookDigest]
	return e, ok
}

// AcceptanceRecord is persisted when a seller accepts a receipt.
type AcceptanceRecord struct {
	ReceiptDigest string
	BuyerID       string
	Period        string
	AcceptedAt    string
	Billable      map[string]string
}

// Store is the persistence and concurrency contract for Acceptor (SPEC 9.6, 12).
type Store interface {
	RunForBuyer(buyerID string, fn func() error) error
	HasAccepted(receiptDigest string) (bool, error)
	GetUsage(buyerID, period string, items []string) (map[string]string, error)
	// RecordAcceptance atomically records rec if rec.ReceiptDigest has not been accepted yet
	// and increments usage. Returns (true, nil) when newly recorded or (false, nil) on duplicate.
	RecordAcceptance(rec AcceptanceRecord) (bool, error)
}

// MemoryStore is a concurrency-safe in-memory Store for tests and single-process servers.
type MemoryStore struct {
	mu         sync.Mutex
	buyerLocks map[string]*sync.Mutex
	accepted   map[string]AcceptanceRecord
	usage      map[string]map[string]*big.Int // key: buyerID + "\x00" + period
}

// NewMemoryStore creates an empty MemoryStore.
func NewMemoryStore() *MemoryStore {
	return &MemoryStore{
		buyerLocks: map[string]*sync.Mutex{},
		accepted:   map[string]AcceptanceRecord{},
		usage:      map[string]map[string]*big.Int{},
	}
}

func (s *MemoryStore) lockFor(buyerID string) *sync.Mutex {
	key := buyerID
	if key == "" {
		key = "__global__"
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	l, ok := s.buyerLocks[key]
	if !ok {
		l = &sync.Mutex{}
		s.buyerLocks[key] = l
	}
	return l
}

func (s *MemoryStore) RunForBuyer(buyerID string, fn func() error) error {
	l := s.lockFor(buyerID)
	l.Lock()
	defer l.Unlock()
	return fn()
}

func (s *MemoryStore) HasAccepted(receiptDigest string) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	_, ok := s.accepted[receiptDigest]
	return ok, nil
}

// AcceptedRecord returns the stored AcceptanceRecord for receiptDigest, if any.
func (s *MemoryStore) AcceptedRecord(receiptDigest string) (AcceptanceRecord, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	rec, ok := s.accepted[receiptDigest]
	return rec, ok
}

func (s *MemoryStore) GetUsage(buyerID, period string, items []string) (map[string]string, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	bucket := s.usage[buyerID+"\x00"+period]
	out := map[string]string{}
	if len(items) == 0 {
		for item, n := range bucket {
			out[item] = n.String()
		}
		return out, nil
	}
	for _, item := range items {
		if n, ok := bucket[item]; ok {
			out[item] = n.String()
		} else {
			out[item] = "0"
		}
	}
	return out, nil
}

func (s *MemoryStore) RecordAcceptance(rec AcceptanceRecord) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, exists := s.accepted[rec.ReceiptDigest]; exists {
		return false, nil
	}
	billCopy := make(map[string]string, len(rec.Billable))
	for k, v := range rec.Billable {
		billCopy[k] = v
	}
	rec.Billable = billCopy
	s.accepted[rec.ReceiptDigest] = rec
	if rec.BuyerID != "" && rec.Period != "" && len(rec.Billable) > 0 {
		key := rec.BuyerID + "\x00" + rec.Period
		bucket := s.usage[key]
		if bucket == nil {
			bucket = map[string]*big.Int{}
			s.usage[key] = bucket
		}
		for item, qtyStr := range rec.Billable {
			n, _ := new(big.Int).SetString(qtyStr, 10)
			if cur, ok := bucket[item]; ok {
				cur.Add(cur, n)
			} else {
				bucket[item] = n
			}
		}
	}
	return true, nil
}

// AcceptorOptions configures a seller Acceptor.
type AcceptorOptions struct {
	VerifyEntitlement EntitlementVerifier
	ClockAllowance    time.Duration
	DefaultPeriod     func(time.Time) string
}

// AcceptOptions configures one Acceptor.Accept call.
type AcceptOptions struct {
	BuyerID           string
	Period            string
	Now               time.Time
	VerifyEntitlement EntitlementVerifier
}

// AcceptResult is the outcome of a seller receipt acceptance attempt.
type AcceptResult struct {
	Accepted        bool         `json:"accepted"`
	FailedStep      int          `json:"failed_step,omitempty"`
	Reason          string       `json:"reason,omitempty"`
	Problem         string       `json:"problem,omitempty"`
	ReceiptDigest   string       `json:"receipt_digest,omitempty"`
	PricebookDigest string       `json:"pricebook_digest,omitempty"`
	RequestDigest   string       `json:"request_digest,omitempty"`
	AcceptedAt      string       `json:"accepted_at,omitempty"`
	Book            string       `json:"book,omitempty"`
	Serial          int64        `json:"serial,omitempty"`
	Asset           *Value       `json:"-"`
	Mode            string       `json:"mode,omitempty"`
	Total           string       `json:"total,omitempty"`
	BuyerID         string       `json:"buyer_id,omitempty"`
	Period          string       `json:"period,omitempty"`
	Receipt         *Value       `json:"-"`
	Check           *CheckResult `json:"check,omitempty"`
}

// Acceptor verifies and accepts buyer receipts for one seller origin (SPEC 9.3, 9.6, 11, 12).
type Acceptor struct {
	Archive           *Archive
	Store             Store
	VerifyEntitlement EntitlementVerifier
	ClockAllowance    time.Duration
	DefaultPeriod     func(time.Time) string
}

// NewAcceptor creates a seller Acceptor; if store is nil a MemoryStore is used.
func NewAcceptor(archive *Archive, store Store, opts AcceptorOptions) *Acceptor {
	if store == nil {
		store = NewMemoryStore()
	}
	allowance := opts.ClockAllowance
	if allowance <= 0 {
		allowance = DefaultClockAllowance
	}
	periodFn := opts.DefaultPeriod
	if periodFn == nil {
		periodFn = func(t time.Time) string { return t.UTC().Format("2006-01") }
	}
	return &Acceptor{
		Archive:           archive,
		Store:             store,
		VerifyEntitlement: opts.VerifyEntitlement,
		ClockAllowance:    allowance,
		DefaultPeriod:     periodFn,
	}
}

// PriorUsage returns a buyer's recorded billable usage for period (SPEC 9.6).
func (a *Acceptor) PriorUsage(buyerID, period string, items []string, now time.Time) (map[string]string, error) {
	if period == "" {
		if now.IsZero() {
			now = time.Now().UTC()
		}
		period = a.DefaultPeriod(now.UTC())
	}
	return a.Store.GetUsage(buyerID, period, items)
}

// AcceptDigest verifies and accepts a receipt identified by its sha256:... digest.
func (a *Acceptor) AcceptDigest(reqBytes []byte, claimedDigest string, opts AcceptOptions) (*AcceptResult, error) {
	return a.Accept(reqBytes, []byte(claimedDigest), opts)
}

// Accept verifies and accepts a buyer receipt (canonical/JSON bytes or sha256 digest).
func (a *Acceptor) Accept(reqBytes, claimedReceipt []byte, opts AcceptOptions) (*AcceptResult, error) {
	now := opts.Now
	if now.IsZero() {
		now = time.Now().UTC()
	} else {
		now = now.UTC()
	}
	period := opts.Period
	if period == "" {
		period = a.DefaultPeriod(now)
	}
	entChecker := opts.VerifyEntitlement
	if entChecker == nil {
		entChecker = a.VerifyEntitlement
	}

	reqV, ref := Parse(reqBytes)
	if ref != nil {
		return &AcceptResult{Accepted: false, FailedStep: 2, Reason: ref.Reason, Problem: ref.Detail}, nil
	}
	req, ref := ValidateRequest(reqV)
	if ref != nil {
		return &AcceptResult{Accepted: false, FailedStep: 2, Reason: ref.Reason, Problem: ref.Detail}, nil
	}

	entry, ok := a.Archive.get(req.PricebookDigest)
	if !ok {
		return &AcceptResult{
			Accepted:   false,
			FailedStep: 1,
			Reason:     "unknown_pricebook",
			Problem:    fmt.Sprintf("pricebook %s is not in this seller's archive", req.PricebookDigest),
		}, nil
	}

	needsUsage := false
	if entry.body.Usage {
		for _, ln := range req.Lines {
			if it, exists := entry.body.ItemByID[ln.Item]; exists && it.Model == "graduated" {
				needsUsage = true
				break
			}
		}
	}
	if needsUsage && opts.BuyerID == "" {
		return &AcceptResult{
			Accepted:   false,
			FailedStep: 6,
			Reason:     "buyer_required",
			Problem:    "this receipt has a graduated line under the usage profile and requires BuyerID (SPEC.md 9.6)",
		}, nil
	}

	var result *AcceptResult
	err := a.Store.RunForBuyer(opts.BuyerID, func() error {
		origin := a.Archive.Origin
		book := entry.book
		var lookupErr error
		var priorLookup PriorLookup
		if needsUsage {
			priorLookup = func(items []string) map[string]string {
				u, err := a.Store.GetUsage(opts.BuyerID, period, items)
				if err != nil {
					lookupErr = err
					return nil
				}
				return u
			}
		}

		checked, err := CheckReceipt(entry.bytes, a.Archive.CurrentKeys(), reqBytes, claimedReceipt, CheckOptions{
			Origin:            &origin,
			Book:              &book,
			Now:               now,
			ClockAllowance:    a.ClockAllowance,
			PriorLookup:       priorLookup,
			VerifyEntitlement: entChecker,
		})
		if lookupErr != nil {
			return lookupErr
		}
		if err != nil {
			return err
		}

		if checked.Result == "failed" && checked.FailedStep == 1 {
			result = &AcceptResult{
				Accepted:   false,
				FailedStep: 1,
				Reason:     checked.Reason,
				Problem:    "pricebook failed verification: " + checked.Reason,
				Check:      checked,
			}
			return nil
		}
		if checked.Outcome != "quoted" {
			result = &AcceptResult{
				Accepted:   false,
				FailedStep: 3,
				Reason:     "receipt_rejected",
				Problem:    "only a quoted receipt can be accepted (evaluator returned rejected: " + checked.Reason + ")",
				Check:      checked,
			}
			return nil
		}
		if !checked.Recomputes {
			result = &AcceptResult{
				Accepted:   false,
				FailedStep: 3,
				Reason:     "step_3_failed",
				Problem:    checked.Problem,
				Check:      checked,
			}
			return nil
		}

		already, err := a.Store.HasAccepted(checked.ReceiptDigest)
		if err != nil {
			return err
		}
		if already {
			result = &AcceptResult{
				Accepted:      false,
				Reason:        "already_accepted",
				Problem:       "this receipt has already been accepted (SPEC.md 12)",
				ReceiptDigest: checked.ReceiptDigest,
				Check:         checked,
			}
			return nil
		}

		if checked.Result == "incomplete" {
			result = &AcceptResult{
				Accepted:   false,
				FailedStep: 5,
				Reason:     "entitlement_unverified",
				Problem:    "request claims an entitlement, but no VerifyEntitlement callback was provided (SPEC.md 9.3 step 5)",
				Check:      checked,
			}
			return nil
		}
		if checked.Result != "holds" {
			result = &AcceptResult{
				Accepted:   false,
				FailedStep: checked.FailedStep,
				Reason:     fmt.Sprintf("step_%d_failed", checked.FailedStep),
				Problem:    checked.Problem,
				Check:      checked,
			}
			return nil
		}

		billable := map[string]string{}
		if checked.Mode == "final" && opts.BuyerID != "" {
			sums := map[string]*big.Int{}
			for _, ln := range checked.Receipt.Get("lines").A {
				bq := ln.Get("billable_quantity")
				if bq == nil {
					continue
				}
				item := ln.Get("item").S
				n, _ := new(big.Int).SetString(bq.S, 10)
				if cur, exists := sums[item]; exists {
					cur.Add(cur, n)
				} else {
					sums[item] = n
				}
			}
			for item, n := range sums {
				billable[item] = n.String()
			}
		}

		acceptedAt := now.Format("2006-01-02T15:04:05Z")
		recPeriod := ""
		if opts.BuyerID != "" {
			recPeriod = period
		}
		recordedNew, err := a.Store.RecordAcceptance(AcceptanceRecord{
			ReceiptDigest: checked.ReceiptDigest,
			BuyerID:       opts.BuyerID,
			Period:        recPeriod,
			AcceptedAt:    acceptedAt,
			Billable:      billable,
		})
		if err != nil {
			return err
		}
		if !recordedNew {
			result = &AcceptResult{
				Accepted:      false,
				Reason:        "already_accepted",
				Problem:       "this receipt has already been accepted (SPEC.md 12)",
				ReceiptDigest: checked.ReceiptDigest,
				Check:         checked,
			}
			return nil
		}

		result = &AcceptResult{
			Accepted:        true,
			ReceiptDigest:   checked.ReceiptDigest,
			PricebookDigest: checked.PricebookDigest,
			RequestDigest:   checked.RequestDigest,
			AcceptedAt:      acceptedAt,
			Book:            entry.book,
			Serial:          checked.Serial,
			Asset:           checked.Asset,
			Mode:            checked.Mode,
			Total:           checked.Total,
			BuyerID:         opts.BuyerID,
			Period:          recPeriod,
			Receipt:         checked.Receipt,
			Check:           checked,
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return result, nil
}
