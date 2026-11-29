package main

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

type journalRow struct{ project, destination, key, id, kind string }
type auditCount struct{ rows, durable int64 }
type auditProject struct {
	tenant tenant
	seen   []uint64
	totals auditCount
}

var journalHeader = []string{"project", "destination", "idempotency_key", "status", "outcome", "event_id", "scheduled_us", "http_us"}

// Scan uses at most one bit per planned offer and a 512-row batch. It
// rejects repeated/missing keys even when aggregate counts look correct.
func scanJournal(m manifest, input io.Reader, reconcile func([]journalRow) error) (map[string]*auditProject, error) {
	if err := validate(m); err != nil {
		return nil, err
	}
	projects := make(map[string]*auditProject, len(m.Projects))
	for _, p := range m.Projects {
		projects[p.Project] = &auditProject{tenant: p, seen: make([]uint64, (p.Count+63)/64)}
	}
	// Generated journal fields never need quoting or embedded newlines.
	// Bound physical records before parsing so corrupt input cannot cause
	// a CSV parser to buffer the rest of a multi-gigabyte journal.
	r := bufio.NewScanner(input)
	r.Buffer(make([]byte, 1024), 1024)
	if !r.Scan() || !slices.Equal(strings.Split(r.Text(), "\t"), journalHeader) {
		return nil, errors.New("invalid journal header")
	}
	prefix := "soak-" + m.Run + "-"
	batch := make([]journalRow, 0, 512)
	strict := true
	for r.Scan() {
		row := strings.Split(r.Text(), "\t")
		if len(row) != len(journalHeader) || strings.Contains(r.Text(), "\"") {
			return nil, errors.New("invalid journal record")
		}
		p := projects[row[0]]
		if p == nil || row[1] != p.tenant.Destination || !strings.HasPrefix(row[2], prefix) {
			return nil, errors.New("foreign journal scope or run")
		}
		seq, e := strconv.ParseInt(strings.TrimPrefix(row[2], prefix), 10, 64)
		if e != nil || seq < 0 || seq >= p.tenant.Count || row[2] != prefix+strconv.FormatInt(seq, 10) {
			return nil, errors.New("invalid journal sequence")
		}
		word, bit := seq/64, uint64(1)<<uint(seq%64)
		if p.seen[word]&bit != 0 {
			return nil, errors.New("duplicate journal sequence")
		}
		p.seen[word] |= bit
		p.totals.rows++
		status, e := strconv.Atoi(row[3])
		if e != nil {
			return nil, errors.New("invalid journal status")
		}
		for _, raw := range row[6:8] {
			v, e := strconv.ParseInt(raw, 10, 64)
			if e != nil || v < 0 {
				return nil, errors.New("invalid journal timing")
			}
		}
		switch row[4] {
		case "accepted":
			if status != 201 || !uuid.MatchString(row[5]) {
				return nil, errors.New("invalid acceptance identity")
			}
			p.totals.durable++
		case "generator_missed":
			if status != 0 || row[5] != "" {
				return nil, errors.New("invalid missed outcome")
			}
			strict = false
		case "rejected":
			if (status != 429 && status != 503) || row[5] != "" {
				return nil, errors.New("invalid rejected outcome")
			}
			strict = false
		case "transport_error", "invalid_ack", "unexpected_http", "invalid_response":
			if row[5] != "" {
				return nil, errors.New("invalid uncertain identity")
			}
			strict = false
		default:
			return nil, errors.New("unknown journal outcome")
		}
		batch = append(batch, journalRow{row[0], row[1], row[2], row[5], row[4]})
		if len(batch) == cap(batch) {
			if err := reconcile(batch); err != nil {
				return nil, err
			}
			batch = batch[:0]
		}
	}
	if r.Err() != nil {
		return nil, errors.New("oversized or unreadable journal record")
	}
	if len(batch) > 0 {
		if err := reconcile(batch); err != nil {
			return nil, err
		}
	}
	for _, p := range projects {
		if p.totals.rows != p.tenant.Count {
			strict = false
		}
	}
	if !strict {
		return projects, errors.New("journal is not a complete strict first-pass acceptance run; do not retry uncertain requests blindly")
	}
	return projects, nil
}

func verifyJournal(input, journal, receiverJournal string) error {
	m, err := readManifest(input)
	if err != nil {
		return err
	}
	f, err := os.Open(journal)
	if err != nil {
		return errors.New("cannot open outcome journal")
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 {
		return errors.New("journal must be a private regular file")
	}
	rawDSN := os.Getenv("HOOKSTRIDE_SOAK_DATABASE_URL")
	if rawDSN == "" {
		return errors.New("explicit synthetic database URL required")
	}
	cfg, err := pgx.ParseConfig(rawDSN)
	if err != nil || !syntheticDatabase(cfg.Database) || !loopback(cfg.Host) {
		return errors.New("explicit loopback synthetic database required")
	}
	for _, fallback := range cfg.Fallbacks {
		if !loopback(fallback.Host) {
			return errors.New("non-loopback database fallback refused")
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 24*time.Hour)
	defer cancel()
	conn, err := pgx.ConnectConfig(ctx, cfg)
	if err != nil {
		return errors.New("cannot connect to synthetic database")
	}
	defer conn.Close(context.Background())
	tx, err := conn.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if err != nil {
		return errors.New("cannot open read-only snapshot")
	}
	defer tx.Rollback(context.Background())
	var database string
	if err := tx.QueryRow(ctx, "SELECT current_database()").Scan(&database); err != nil || database != cfg.Database || !syntheticDatabase(database) {
		return errors.New("wrong database")
	}
	reconcile := func(batch []journalRow) error {
		projects, scopes, keys, ids, kinds := make([]string, 0, len(batch)), make([]string, 0, len(batch)), make([]string, 0, len(batch)), make([]string, 0, len(batch)), make([]string, 0, len(batch))
		for _, r := range batch {
			projects = append(projects, r.project)
			scopes = append(scopes, r.destination)
			keys = append(keys, r.key)
			ids = append(ids, r.id)
			kinds = append(kinds, r.kind)
		}
		// Project, destination, idempotency key and event ID all match. The
		// Intake-only requires untouched pending work; delivery mode requires
		// a durable successful final attempt and no remaining queue job.
		const query = `
  WITH offered AS (
   SELECT * FROM unnest($1::text[],$2::text[],$3::text[],$4::text[],$5::text[]) AS x(project,scope,key,expected,kind)
  ), checked AS (
   SELECT x.*, r.idempotency_key IS NOT NULL AS has_receipt,
      COALESCE(jsonb_array_length(r.result)=1
       AND e.id IS NOT NULL AND e.project_id=x.project::uuid
       AND e.destination_id=x.scope::uuid AND e.idempotency_key=x.key
       AND e.event_type='fixture.soak'
       AND (CASE WHEN $6::boolean THEN
         e.status='delivered' AND q.event_id IS NULL
         AND EXISTS (SELECT 1 FROM hookstride_data.delivery_attempts a
           WHERE a.event_id=e.id AND a.outcome='delivered' AND a.http_status BETWEEN 200 AND 299
           AND NOT EXISTS (SELECT 1 FROM hookstride_data.delivery_attempts later
             WHERE later.event_id=a.event_id AND later.attempt_number>a.attempt_number))
         ELSE e.status='pending' AND q.event_id IS NOT NULL
           AND q.scope_project=e.project_id AND q.scope_destination=e.destination_id END),false) AS valid,
      r.result->0->>'id' AS actual
   FROM offered x
   LEFT JOIN hookstride_data.acceptance_receipts r
     ON r.project_id=x.project::uuid AND r.scope=x.scope AND r.idempotency_key=x.key
   LEFT JOIN hookstride_data.events e ON e.id=(r.result->0->>'id')::uuid
   LEFT JOIN hookstride_data.delivery_outbox q ON q.event_id=e.id
  )
  SELECT count(*) FILTER (WHERE
   (kind='accepted' AND (NOT valid OR actual IS DISTINCT FROM expected))
   OR (kind IN ('rejected','generator_missed') AND has_receipt)
   OR (kind NOT IN ('accepted','rejected','generator_missed') AND has_receipt AND NOT valid)),
   count(*) FILTER (WHERE kind NOT IN ('accepted','rejected','generator_missed') AND has_receipt AND valid)
  FROM checked`
		var mismatches, uncertain int
		if err := tx.QueryRow(ctx, query, projects, scopes, keys, ids, kinds, receiverJournal != "").Scan(&mismatches, &uncertain); err != nil {
			return errors.New("database identity reconciliation query failed")
		}
		if uncertain > 0 {
			fmt.Fprintf(os.Stderr, "batch uncertain-but-durable=%d\n", uncertain)
		}
		if mismatches != 0 {
			return fmt.Errorf("batch contains %d durable identity mismatches", mismatches)
		}
		return nil
	}
	projects, err := scanJournal(m, f, reconcile)
	if err != nil {
		return err
	}
	for _, p := range projects {
		var usage, receipts, events, outbox, attempts int64
		err := tx.QueryRow(ctx, `SELECT
   COALESCE((SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),0),
   (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid),
   (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
   (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
   (SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$1::uuid)`, p.tenant.Project).Scan(&usage, &receipts, &events, &outbox, &attempts)
		want := p.tenant.Count
		validDelivery := outbox == want && attempts == 0
		if receiverJournal != "" {
			validDelivery = outbox == 0 && attempts >= want
		}
		if err != nil || usage != want || receipts != want || events != want || !validDelivery {
			return fmt.Errorf("project %s: exact intake reconciliation failed (usage=%d receipts=%d events=%d outbox=%d attempts=%d expected=%d)", p.tenant.Project, usage, receipts, events, outbox, attempts, want)
		}
		fmt.Fprintf(os.Stderr, "project=%s verified=%d\n", p.tenant.Project, want)
	}
	if receiverJournal != "" {
		if err := verifyReceiverJournal(ctx, tx, m, receiverJournal); err != nil {
			return err
		}
	}
	if err := tx.Commit(ctx); err != nil {
		return errors.New("read-only snapshot completion failed")
	}
	return nil
}
func loopback(host string) bool { ip := net.ParseIP(host); return ip != nil && ip.IsLoopback() }

func syntheticDatabase(name string) bool {
	return name == "hookstride_soak_test" || name == "hookstride_data_plane_test"
}
