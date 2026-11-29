package main

import (
	"bufio"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

var receiverHeader = []string{"project", "destination", "run", "sequence", "event_id"}

type receipt struct {
	project, destination, run, id string
	seq                           int64
}

// Validate the original raw signed body before interpreting the envelope.
// This helper is for an owned synthetic receiver only.
func signedReceipt(r *http.Request, project tenant, secret, run string, now time.Time) (receipt, error) {
	invalid := errors.New("invalid synthetic delivery")
	if r.Method != http.MethodPost || r.Header.Get("X-Webhook-Destination") != project.Destination || secret == "" {
		return receipt{}, invalid
	}
	body, err := io.ReadAll(io.LimitReader(r.Body, 8193))
	stamp := r.Header.Get("X-Webhook-Timestamp")
	sec, e := strconv.ParseInt(stamp, 10, 64)
	if err != nil || len(body) > 8192 || e != nil || now.Sub(time.Unix(sec, 0)).Abs() > 5*time.Minute {
		return receipt{}, invalid
	}
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(stamp + "."))
	mac.Write(body)
	if !hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(mac.Sum(nil)))) {
		return receipt{}, invalid
	}
	var envelope struct {
		ID        string
		Type      string
		CreatedAt time.Time `json:"created_at"`
		Data      struct {
			Run      string
			Sequence *int64
		}
	}
	if json.Unmarshal(body, &envelope) != nil || envelope.CreatedAt.IsZero() ||
		!uuid.MatchString(envelope.ID) || envelope.ID != r.Header.Get("X-Webhook-Id") ||
		envelope.Type != "fixture.soak" || r.Header.Get("X-Webhook-Event") != envelope.Type ||
		envelope.Data.Run != run || envelope.Data.Sequence == nil ||
		*envelope.Data.Sequence < 0 || *envelope.Data.Sequence >= project.Count {
		return receipt{}, invalid
	}
	return receipt{project.Project, project.Destination, run, envelope.ID, *envelope.Data.Sequence}, nil
}

func scanReceiverJournal(m manifest, input io.Reader, check func([]receipt) error) error {
	if err := validate(m); err != nil {
		return err
	}
	projects := make(map[string]*auditProject, len(m.Projects))
	for _, p := range m.Projects {
		projects[p.Project] = &auditProject{tenant: p, seen: make([]uint64, (p.Count+63)/64)}
	}
	scanner := bufio.NewScanner(input)
	scanner.Buffer(make([]byte, 1024), 1024)
	if !scanner.Scan() || !slices.Equal(strings.Split(scanner.Text(), "\t"), receiverHeader) {
		return errors.New("invalid receiver journal header")
	}
	batch := make([]receipt, 0, 512)
	var duplicates int64
	for scanner.Scan() {
		fields := strings.Split(scanner.Text(), "\t")
		if len(fields) != 5 {
			return errors.New("invalid receiver record")
		}
		p := projects[fields[0]]
		seq, err := strconv.ParseInt(fields[3], 10, 64)
		if p == nil || fields[1] != p.tenant.Destination || fields[2] != m.Run || !uuid.MatchString(fields[4]) ||
			err != nil || seq < 0 || seq >= p.tenant.Count || fields[3] != strconv.FormatInt(seq, 10) {
			return errors.New("foreign or invalid receiver identity")
		}
		word, bit := seq/64, uint64(1)<<uint(seq%64)
		if p.seen[word]&bit != 0 {
			duplicates++
		} else {
			p.seen[word] |= bit
			p.totals.rows++
		}
		// Check every occurrence, including legitimate at-least-once redelivery.
		batch = append(batch, receipt{fields[0], fields[1], fields[2], fields[4], seq})
		if len(batch) == cap(batch) {
			if err := check(batch); err != nil {
				return err
			}
			batch = batch[:0]
		}
	}
	if scanner.Err() != nil {
		return errors.New("oversized or unreadable receiver record")
	}
	if len(batch) > 0 {
		if err := check(batch); err != nil {
			return err
		}
	}
	for id, p := range projects {
		if p.totals.rows != p.tenant.Count {
			return fmt.Errorf("receiver missing unique events for project %s: %d/%d", id, p.totals.rows, p.tenant.Count)
		}
	}
	fmt.Fprintf(os.Stderr, "receiver redeliveries=%d (at-least-once transport)\n", duplicates)
	return nil
}

func verifyReceiverJournal(ctx context.Context, tx pgx.Tx, m manifest, path string) error {
	f, err := os.Open(path)
	if err != nil {
		return errors.New("cannot open receiver journal")
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 {
		return errors.New("receiver journal must be a private regular file")
	}
	return scanReceiverJournal(m, f, func(batch []receipt) error {
		projects, scopes, keys, ids := make([]string, 0, len(batch)), make([]string, 0, len(batch)), make([]string, 0, len(batch)), make([]string, 0, len(batch))
		for _, r := range batch {
			projects = append(projects, r.project)
			scopes = append(scopes, r.destination)
			keys = append(keys, "soak-"+r.run+"-"+strconv.FormatInt(r.seq, 10))
			ids = append(ids, r.id)
		}
		var mismatches int
		err := tx.QueryRow(ctx, `
  SELECT count(*) FROM unnest($1::text[],$2::text[],$3::text[],$4::text[]) AS x(project,scope,key,id)
  LEFT JOIN hookstride_data.acceptance_receipts r ON r.project_id=x.project::uuid
    AND r.scope=x.scope AND r.idempotency_key=x.key
  WHERE r.result->0->>'id' IS DISTINCT FROM x.id`, projects, scopes, keys, ids).Scan(&mismatches)
		if err != nil {
			return errors.New("receiver identity reconciliation query failed")
		}
		if mismatches != 0 {
			return fmt.Errorf("receiver identity mismatches: %d", mismatches)
		}
		return nil
	})
}
