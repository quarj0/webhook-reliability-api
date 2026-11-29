package main

import (
	"context"
	"errors"
	"time"
)

// This explicitly opt-in profile matches the seven-project acceptance fixture.
// It is a candidate for dev measurements, not a production service guarantee.
func newCapacityAdmission(reader,writer postgresStore) *projectAdmission {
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
	a.rate=newPipelineProjectRate(writer,10*time.Millisecond,100).take
	return a
}

func configuredProjectAdmission(reader,writer postgresStore, getenv func(string)string)(*projectAdmission,error) {
	shared:=getenv("HOOKSTRIDE_GO_SHARED_ADMISSION")=="1"
	local:=getenv("HOOKSTRIDE_GO_PROJECT_ADMISSION")=="1"
	token:=getenv("HOOKSTRIDE_GO_TOKEN_BUCKET")=="1"
	grouped:=getenv("HOOKSTRIDE_GO_GROUPED_RATE")=="1"
	switch getenv("HOOKSTRIDE_GO_ADMISSION_PROFILE") {
	case "capacity-candidate":
		if !shared || !token || !grouped {
			return nil,errors.New("capacity admission profile requires shared admission, token bucket and grouped rate")
		}
		return newCapacityAdmission(reader,writer),nil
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
		if grouped {a.rate=newGroupedProjectRate(writer,100*time.Millisecond,60).take} else {
			a.rate=func(ctx context.Context,project string)(bool,error){return writer.takeProjectToken(ctx,project,100*time.Millisecond,60)}
		}
	} else {
		a.rate=func(ctx context.Context,project string)(bool,error){return writer.takeProjectRequest(ctx,project,600)}
	}
	return a,nil
}
