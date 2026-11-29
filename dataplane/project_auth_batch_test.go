package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"testing"
)

func TestProjectAdmissionBatchedResolverIsolation(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	a:=seedTenant(t,ctx,pool,10)
	b:=seedTenant(t,ctx,pool,10)
	keyA,keyB:=sha256.Sum256([]byte(a.key)),sha256.Sum256([]byte(b.key))
	bad:=sha256.Sum256([]byte("whrk_unknown"))
	resolver:=newBatchedProjectResolver(postgresStore{pool})
	cancelled,cancel:=context.WithCancel(ctx)
	cancel()
	calls:=[]*authBatchCall{
		{ctx:ctx,digest:keyA,done:make(chan projectResolutionResult,1)},
		{ctx:ctx,digest:keyB,done:make(chan projectResolutionResult,1)},
		{ctx:ctx,digest:bad,done:make(chan projectResolutionResult,1)},
		{ctx:ctx,digest:keyA,done:make(chan projectResolutionResult,1)},
		{ctx:cancelled,digest:keyB,done:make(chan projectResolutionResult,1)},
	}
	resolver.commit(0,calls)
	for i,want:=range []string{a.project,b.project,"",a.project,""} {
		result:=<-calls[i].done
		if result.project!=want {t.Fatalf("lookup %d mapped to wrong project: %v",i,result.err)}
		switch i {
		case 2:if !errors.Is(result.err,errAuthorization){t.Fatal("unknown credential accepted")}
		case 4:if !errors.Is(result.err,context.Canceled){t.Fatal("cancelled credential accepted")}
		default:if result.err!=nil{t.Fatal(result.err)}
		}
	}
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.api_keys SET revoked_at=clock_timestamp() WHERE digest=$1",keyA[:]);err!=nil {t.Fatal(err)}
	if project,err:=resolver.resolve(ctx,keyA);project!="" || !errors.Is(err,errAuthorization) {t.Fatal("revoked credential reused from cache")}
	if project,err:=resolver.resolve(ctx,keyB);err!=nil || project!=b.project {t.Fatalf("unrelated credential blocked: %v",err)}
}
