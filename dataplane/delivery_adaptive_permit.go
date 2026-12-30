package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// All workers for the destination must use the same permit mode. Adaptive
// workers lock a separate row rather than contending with intake's FOR SHARE.
func (s postgresStore) acquireAdaptivePermit(ctx context.Context, project string, job deliveryJob) (bool,error) {
	return s.acquireCoordinatedPermit(ctx, project, job, true)
}

// Commissioned workers have read-only destination configuration. Serialize
// both modes on the dispatch row, without taking a configuration write lock.
func (s postgresStore) acquireCoordinatedPermit(ctx context.Context, project string, job deliveryJob, adaptive bool) (bool, error) {
	tx,err:=s.db.Begin(ctx)
	if err!=nil {return false,err}
	defer tx.Rollback(ctx)
	if _,err=tx.Exec(ctx,`
		INSERT INTO hookstride_data.destination_dispatch_limits(project_id,destination_id)
		SELECT project_id,id FROM hookstride_data.destinations
		WHERE project_id=$1::uuid AND id=$2::uuid AND active
		ON CONFLICT DO NOTHING`,project,job.destination);err!=nil {return false,err}
	var capacity int
	var generation int64
	var blocked bool
	err=tx.QueryRow(ctx,`
		SELECT l.concurrency,l.generation,COALESCE(l.blocked_until>clock_timestamp(),false)
		FROM hookstride_data.destination_dispatch_limits l
		JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(l.project_id,l.destination_id)
		WHERE l.project_id=$1::uuid AND l.destination_id=$2::uuid AND d.active
		FOR UPDATE OF l`,project,job.destination).Scan(&capacity,&generation,&blocked)
	if !adaptive {
		capacity = destinationConcurrency
		blocked = false
	}
	if errors.Is(err,pgx.ErrNoRows) || (err==nil && blocked) {return false,nil}
	if err!=nil {return false,err}
	if _,err=tx.Exec(ctx,`
		DELETE FROM hookstride_data.destination_permits
		WHERE project_id=$1::uuid AND destination_id=$2::uuid AND expires_at<=clock_timestamp()`,project,job.destination);err!=nil {return false,err}
	var token string
	err=tx.QueryRow(ctx,`
		INSERT INTO hookstride_data.destination_permits(project_id,destination_id,lease_token,expires_at,generation)
		SELECT $1::uuid,$2::uuid,o.lease_token,o.available_at,$7
		FROM hookstride_data.delivery_outbox o
		WHERE o.event_id=$3::uuid AND o.lease_token=$4::uuid
		  AND o.scope_project=$1::uuid AND o.scope_destination=$2::uuid
		  AND o.available_at>clock_timestamp()+$5::interval
		  AND (SELECT count(*) FROM hookstride_data.destination_permits
		       WHERE project_id=$1::uuid AND destination_id=$2::uuid)<$6
		ON CONFLICT DO NOTHING RETURNING lease_token::text`,
		project,job.destination,job.id,job.lease,deliveryHTTPTimeout+deliveryDBTimeout+time.Second,capacity,generation).Scan(&token)
	if errors.Is(err,pgx.ErrNoRows){return false,nil}
	if err!=nil{return false,err}
	return true,tx.Commit(ctx)
}

// Lock order matches acquisition: state before permit. Only the current job
// owner reaches this function, and old-generation successes cannot ramp up
// capacity after receiver backpressure has lowered it.
func releaseAdaptivePermit(ctx context.Context,tx pgx.Tx,job deliveryJob,result deliveryResult) error {
	var project,destination string
	err:=tx.QueryRow(ctx,`
		SELECT l.project_id::text,l.destination_id::text
		FROM hookstride_data.destination_dispatch_limits l
		JOIN hookstride_data.destination_permits p USING(project_id,destination_id)
		WHERE p.lease_token=$1::uuid FOR UPDATE OF l`,job.lease).Scan(&project,&destination)
	if errors.Is(err,pgx.ErrNoRows){return nil}
	if err!=nil{return err}
	var generation int64
	err=tx.QueryRow(ctx,`
		DELETE FROM hookstride_data.destination_permits WHERE lease_token=$1::uuid
		RETURNING generation`,job.lease).Scan(&generation)
	if errors.Is(err,pgx.ErrNoRows){return nil}
	if err!=nil{return err}
	if result.outcome=="deferred" || result.status==nil {return nil}
	if *result.status==429 || *result.status==503 {
		delay:=max(time.Second,result.receiverRetryAfter)
		_,err=tx.Exec(ctx,`
			UPDATE hookstride_data.destination_dispatch_limits
			SET concurrency=GREATEST(1,concurrency/2),successes=0,generation=generation+1,
			    blocked_until=GREATEST(blocked_until,clock_timestamp()+$3::interval)
			WHERE project_id=$1::uuid AND destination_id=$2::uuid`,project,destination,delay)
		return err
	}
	if result.outcome!="delivered" || result.receiverResponseUS==nil || *result.receiverResponseUS>500000 {return nil}
	_,err=tx.Exec(ctx,`
		UPDATE hookstride_data.destination_dispatch_limits
		SET concurrency=LEAST(8,concurrency+CASE WHEN successes=15 THEN 1 ELSE 0 END),
		    successes=CASE WHEN successes=15 THEN 0 ELSE successes+1 END
		WHERE project_id=$1::uuid AND destination_id=$2::uuid AND generation=$3
		  AND (blocked_until IS NULL OR blocked_until<=clock_timestamp())`,project,destination,generation)
	return err
}
