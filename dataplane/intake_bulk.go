package main

import (
	"context"
	_ "embed"
	"errors"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// Each statement authenticates and locks one routing configuration, reserves
// receipts, writes the events and outbox, and charges the project once.
// A short result (e.g. quota, duplicate receipt, or inactive configuration)
// rolls back the entire group before the existing per-request path adjudicates it.
//
//go:embed outbound_bulk.sql
var outboundBulkSQL string

//go:embed inbound_bulk.sql
var inboundBulkSQL string

//go:embed intake_bulk_tail.sql
var bulkTailSQL string

var outboundBulkStatement = outboundBulkSQL + bulkTailSQL
var inboundBulkStatement = inboundBulkSQL + bulkTailSQL

var errRetrySeparately = errors.New("intake group needs individual adjudication")

type bulkResult struct {
	id        string
	createdAt time.Time
}

func (s postgresStore) bulkIntake(ctx context.Context, statement string, count int, args ...any) ([]bulkResult, error) {
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, statement, args...)
	if err != nil {
		return nil, err
	}
	result, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (bulkResult, error) {
		var record bulkResult
		err := row.Scan(&record.id, &record.createdAt)
		return record, err
	})
	if err != nil {
		var pgErr *pgconn.PgError
		if quotaFailure(err) || (errors.As(err, &pgErr) && strings.HasPrefix(pgErr.Code, "22")) {
			return nil, errRetrySeparately
		}
		return nil, err
	}
	if len(result) != count {
		return nil, errRetrySeparately
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}


// Use exactly the existing grouped SQL, but enforce its all-or-nothing
// cardinality inside the database. An incomplete group raises an exception
// before the implicit transaction can commit. No result is acknowledged until
// the complete query has been consumed and PostgreSQL confirms completion.
var outboundBulkFunctionSQL = `CREATE OR REPLACE FUNCTION hookstride_data.accept_outbound_group(
    bytea, uuid, text[], bytea[], text[], text[]
) RETURNS TABLE (accepted_event text, accepted_at timestamptz)
LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    accepted_count integer;
BEGIN
    IF cardinality($3) IS NULL OR cardinality($3) NOT BETWEEN 2 AND 16
       OR cardinality($4) IS DISTINCT FROM cardinality($3)
       OR cardinality($5) IS DISTINCT FROM cardinality($3)
       OR cardinality($6) IS DISTINCT FROM cardinality($3) THEN
        RAISE EXCEPTION 'invalid intake group';
    END IF;
    RETURN QUERY
` + outboundBulkStatement + `;
    GET DIAGNOSTICS accepted_count = ROW_COUNT;
    IF accepted_count <> cardinality($3) THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB01', MESSAGE = 'intake group needs individual adjudication';
    END IF;
END;
$function$;
`

func (s postgresStore) atomicOutboundGroup(ctx context.Context,count int,args ...any)([]bulkResult,error) {
	rows,err:=s.db.Query(ctx,"SELECT * FROM hookstride_data.accept_outbound_group($1,$2,$3,$4,$5,$6)",args...)
	if err!=nil {return nil,err}
	records,err:=pgx.CollectRows(rows,func(row pgx.CollectableRow)(bulkResult,error){
		var record bulkResult
		err:=row.Scan(&record.id,&record.createdAt)
		return record,err
	})
	if err!=nil {
		var pgErr *pgconn.PgError
		if quotaFailure(err) || (errors.As(err,&pgErr) && (pgErr.Code=="HSB01" || strings.HasPrefix(pgErr.Code,"22"))) {return nil,errRetrySeparately}
		return nil,err
	}
	// An unexpected result shape is not proof of rollback. Never fall
	// back to individual writes after a potentially successful commit.
	if len(records)!=count {return nil,errors.New("unconfirmed outbound group result")}
	return records,nil
}
