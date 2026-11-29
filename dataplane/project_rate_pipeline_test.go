package main

import (
	"context"
	"sort"
	"testing"
	"time"
)

func TestProjectTokenBucketPipelineIsolationAndAtomicFailure(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	a:=seedTenant(t,ctx,pool,20)
	b:=seedTenant(t,ctx,pool,20)
	c:=seedTenant(t,ctx,pool,20)
	store:=postgresStore{pool}
	g:=newPipelineProjectRate(store,time.Minute,4)
	// Drive a mixed batch deterministically, including cancellation.
	cancelled,cancel:=context.WithCancel(ctx)
	cancel()
	calls:=make([]*pipelineRateCall,0,12)
	for range 5 {
		for _,p:=range []string{a.project,b.project} {
			calls=append(calls,&pipelineRateCall{project:p,ctx:ctx,done:make(chan rateResult,1)})
		}
	}
	calls=append(calls,&pipelineRateCall{project:c.project,ctx:cancelled,done:make(chan rateResult,1)})
	g.commit(0,calls)
	counts:=map[string]int{}
	for _,call:=range calls {
		r:=<-call.done
		if call.ctx.Err()!=nil {if r.err==nil||r.allowed {t.Fatal("cancelled call granted")};continue}
		if r.err!=nil {t.Fatal(r.err)}
		if r.allowed {counts[call.project]++}
	}
	if counts[a.project]!=4 || counts[b.project]!=4 {t.Fatalf("mixed grants: %v",counts)}
	for _,project:=range []string{a.project,b.project} {
		if ok,err:=store.takeProjectToken(ctx,project,time.Minute,4);err!=nil || ok {t.Fatalf("shared limit bypass: %v",err)}
	}
	// A bad UUID sorts after a valid project and fails the batch after
	// its first statement. No partial grants can escape and the first
	// reservation must roll back on a definitive statement failure.
	bad:=[]*pipelineRateCall{
		{project:c.project,ctx:ctx,done:make(chan rateResult,1)},
		{project:"zz-invalid",ctx:ctx,done:make(chan rateResult,1)},
	}
	sort.Slice(bad,func(i,j int)bool{return bad[i].project<bad[j].project})
	g.commit(0,bad)
	for _,call:=range bad {r:=<-call.done;if r.err==nil || r.allowed {t.Fatal("failed batch leaked grant")}}
	for range 4 {
		if ok,err:=g.take(ctx,c.project);err!=nil || !ok {t.Fatalf("rollback or cancellation spent token: %v",err)}
	}
	if ok,err:=g.take(ctx,c.project);err!=nil || ok {t.Fatalf("bucket exceeded: %v",err)}
}
