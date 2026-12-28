package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Only constructed by the isolated review fixture. Ordinary managed ingress
// does not select this adapter until the exact publisher/runtime commission.
type eventPlanInboundStore struct {
	db *pgxpool.Pool
}

func newEventPlanManagedInbound(db *pgxpool.Pool, encodedKey string) (*managedInboundSources, error) {
	managed, err := newCommissionedManagedInbound(db, encodedKey)
	if err != nil {
		return nil, err
	}
	managed.versionedSnapshot = func(ctx context.Context, source, project string) (string, string, []byte, error) {
		var expectedProject any
		if project != "" {
			expectedProject = project
		}
		var scopedProject, activation string
		var encrypted []byte
		err := db.QueryRow(ctx, `
		    SELECT project_id,activation_id,config
		    FROM hookstride_data.event_plan_inbound_snapshot($1::uuid,$2::uuid)`,
			source, expectedProject).Scan(&scopedProject, &activation, &encrypted)
		if err == nil && (!uuidPattern.MatchString(scopedProject) || !uuidPattern.MatchString(activation)) {
			return "", "", nil, errors.New("versioned source authority unavailable")
		}
		return scopedProject, activation, encrypted, err
	}
	return managed, nil
}

type versionedInboundQueryer interface {
	QueryRow(context.Context,string,...any) pgx.Row
}

func (s eventPlanInboundStore) acceptInbound(ctx context.Context, source inboundSource, msg inboundMessage) (inboundResult,error) {
	if isInboundBatchProvider(source.Provider) {
		return inboundResult{}, errors.New("versioned batch requires atomic admission")
	}
	return s.acceptMeasured(ctx,s.db,source,msg,false)
}

func (s eventPlanInboundStore) acceptInboundBatch(ctx context.Context,source inboundSource,messages []inboundMessage) ([]inboundResult,error) {
	if !versionedBatchProvider(source.Provider) || len(messages)==0 || len(messages)>inboundBatchLimit(source.Provider) {
		return nil,errors.New("versioned batch authority unavailable")
	}
	total:=0
	for _, msg:=range messages {
		total+=len(msg.Body)
		if total>maxPayload { return nil,errors.New("versioned batch exceeds payload bound") }
	}
	tx,err:=s.db.BeginTx(ctx,pgx.TxOptions{})
	if err!=nil { return nil,err }
	defer tx.Rollback(ctx)
	results:=make([]inboundResult,0,len(messages))
	for _, msg:=range messages {
		result,err:=s.acceptMeasured(ctx,tx,source,msg,true)
		if err!=nil { return nil,err }
		results=append(results,result)
	}
	if err:=tx.Commit(ctx); err!=nil { return nil,err }
	return results,nil
}

func (s eventPlanInboundStore) acceptMeasured(ctx context.Context,db versionedInboundQueryer,source inboundSource,msg inboundMessage,batch bool) (inboundResult,error) {
	// The commissioned shapes are fully body-bound managed JSON with
	// basic and paid typed routing. Do not silently bill partial/form/multipart
	// receipts or reference/transformed routes.
	if (!batch && !versionedManagedProvider(source.Provider)) || (batch && !versionedBatchProvider(source.Provider)) || (source.ReferenceRouting && (batch || !source.validReferenceMode(true))) || len(source.Transforms) != 0 ||
		len(msg.Transformed) != 0 || !uuidPattern.MatchString(source.ID) ||
		!uuidPattern.MatchString(source.Project) || !uuidPattern.MatchString(source.activation) ||
		len(source.snapshot) == 0 || len(msg.Destinations) > maxFanout {
		return inboundResult{}, errors.New("versioned inbound authority unavailable")
	}
	for _, route := range source.Routes {
		if route.Reference != "" || len(route.Conditions) != 0 || !route.validConditions() {
			return inboundResult{}, errors.New("versioned inbound route unavailable")
		}
	}
	_, eligible := msg.rawPayloadSize.proposedPayloadUnits()
	if !eligible || msg.rawPayloadSize.bytes != len(msg.Body) ||
		(!batch && (msg.rawPayloadSize.origin!=rawInboundJSON || msg.Fingerprint!=sha256.Sum256(msg.Body))) ||
		(batch && msg.rawPayloadSize.origin!=rawInboundBatchRecord) {
		return inboundResult{}, errors.New("versioned inbound body evidence unavailable")
	}
	snapshotDigest := sha256.Sum256(source.snapshot)
	destinations := append([]string{}, msg.Destinations...)
	var data []byte
	err := db.QueryRow(ctx, `
	    SELECT result FROM hookstride_data.event_plan_accept_inbound(
	        $1::uuid,$2::uuid,$3::uuid,$4::bytea,$5::text,$6::text,$7::text,$8::text[])`,
		source.ID, source.Project, source.activation, snapshotDigest[:],
		string(msg.Body), msg.Key, msg.Type, destinations).Scan(&data)
	if err != nil {
		var pgErr *pgconn.PgError
		if errors.As(err, &pgErr) {
			switch pgErr.Code {
			case "HS409":
				return inboundResult{}, errConflict
			case "HS429":
				return inboundResult{}, errQuota
			case "HS430":
				return inboundResult{}, errCreditHoldFull
			}
		}
		return inboundResult{}, err
	}
	var result inboundResult
	if err := json.Unmarshal(data, &result); err != nil {
		return inboundResult{}, err
	}
	switch result.Status {
	case "", heldCreditStatus, "released", "expired_for_credits":
	default:
		return inboundResult{}, errors.New("invalid versioned inbound receipt status")
	}
	if !uuidPattern.MatchString(result.ID) || result.Type != msg.Type ||
		result.Routed < 0 || result.Routed > maxFanout ||
		(!result.Duplicate && (((!source.ReferenceRouting && result.Routed != len(destinations)) ||
			(source.ReferenceRouting && result.Routed > 1)) ||
			(result.Status != "" && result.Status != heldCreditStatus))) ||
		(result.Status != "" && (result.CreditHoldExpiresAt == nil || result.CreditHoldExpiresAt.IsZero())) {
		return inboundResult{}, errors.New("invalid versioned inbound receipt")
	}
	return result, nil
}

// Billing follows the actual verified registry and raw body provenance.
// SQL independently validates the same eligible single JSON roster.
// Other schemes have no silent paid or legacy fallback.
func versionedManagedProvider(provider string) bool {
	spec, ok := defaultSourceReg.Get(provider)
	return ok && spec.Slug == provider && spec.Verified && !isInboundBatchProvider(provider) &&
		inboundRawPayloadOrigin(provider, "application/json", false) == rawInboundJSON
}

func versionedBatchProvider(provider string) bool {
	spec,ok:=defaultSourceReg.Get(provider)
	return ok && spec.Slug==provider && spec.Verified &&
		(provider=="gocardless" || provider=="hubspot") &&
		inboundRawPayloadOrigin(provider,"application/json",true)==rawInboundBatchRecord
}

var _ inboundAcceptor = eventPlanInboundStore{}
var _ inboundBatchAcceptor = eventPlanInboundStore{}
