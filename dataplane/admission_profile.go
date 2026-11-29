package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func openAdmissionWritePools(ctx context.Context, dsn string, capacity bool) (writer, rate *pgxpool.Pool) {
	const maxConnections = 12
	if !capacity {
		writer = openPool(ctx, dsn, maxConnections)
		return writer, writer
	}

	// Keep deadline-sensitive rate reservations off the durable commit pool.
	return openPool(ctx, dsn, maxConnections-pipelineRateShards), openPool(ctx, dsn, pipelineRateShards)
}

// This explicitly opt-in profile matches the seven-project acceptance fixture.
// It is a candidate for dev measurements, not a production service guarantee.
func newCapacityAdmission(reader,rateStore postgresStore) *projectAdmission {
	resolver:=newBatchedProjectResolver(reader)
	a:=newProjectAdmission(64,224,resolver.resolve)
	a.auth=make(chan struct{},64)
	a.authPerKey=16
	a.authQueue=&fairWriter{capacity:cap(a.auth),perProject:a.authPerKey,maxWaiting:64,maxWaitingPerProject:16}
	a.authWait=250*time.Millisecond
	a.writerWait=2*time.Second
	a.fair=&fairWriter{capacity:64,maxWaiting:160}
	a.rateRetryAfter="1"
	a.rateBeforeWriter=true
	a.rateWait=250*time.Millisecond
	a.rate=newPipelineProjectRate(rateStore,10*time.Millisecond,100).take
	return a
}

func configuredProjectAdmission(reader,rateStore postgresStore, getenv func(string)string)(*projectAdmission,error) {
	shared:=getenv("HOOKSTRIDE_GO_SHARED_ADMISSION")=="1"
	local:=getenv("HOOKSTRIDE_GO_PROJECT_ADMISSION")=="1"
	token:=getenv("HOOKSTRIDE_GO_TOKEN_BUCKET")=="1"
	grouped:=getenv("HOOKSTRIDE_GO_GROUPED_RATE")=="1"
	switch getenv("HOOKSTRIDE_GO_ADMISSION_PROFILE") {
	case "capacity-candidate":
		if !shared || !token || !grouped {
			return nil,errors.New("capacity admission profile requires shared admission, token bucket and grouped rate")
		}
		return newCapacityAdmission(reader,rateStore),nil
	case "", "default":
	default:
		return nil,errors.New("unknown Go admission profile")
	}
	if !local && !shared {return nil,nil}
	a:=newProjectAdmission(4,32,reader.resolveAdmissionProject)
	if !shared {return a,nil}
	a.fair=&fairWriter{capacity:12,maxWaiting:32}
	a.enableBoundedLocalWait()
	if token {
		a.rateRetryAfter="1"
		if grouped {a.rate=newGroupedProjectRate(rateStore,100*time.Millisecond,60).take} else {
			a.rate=func(ctx context.Context,project string)(bool,error){return rateStore.takeProjectToken(ctx,project,100*time.Millisecond,60)}
		}
	} else {
		a.rate=func(ctx context.Context,project string)(bool,error){return rateStore.takeProjectRequest(ctx,project,600)}
	}
	return a,nil
}
