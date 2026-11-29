package main

import (
	"context"
	"errors"
	"time"
)

type authBatchCall struct {
	ctx context.Context
	digest [32]byte
	done chan projectResolutionResult
}

type projectResolutionResult struct {
	project string
	err error
}

// Candidate only: concurrent credential lookups on two independent
// shards share a read-only statement. No completed credential is cached.
// At most the bounded authorization admission slots can enter the queues.
type batchedProjectResolver struct {
	store postgresStore
	queue intakeQueue[byte,*authBatchCall]
}

func newBatchedProjectResolver(store postgresStore) *batchedProjectResolver {
	return &batchedProjectResolver{store:store,queue:intakeQueue[byte,*authBatchCall]{limit:32}}
}

func (b *batchedProjectResolver) resolve(ctx context.Context,digest [32]byte)(string,error) {
	if err:=ctx.Err();err!=nil {return "",err}
	call:=&authBatchCall{ctx:ctx,digest:digest,done:make(chan projectResolutionResult,1)}
	b.queue.add(digest[0]&1,call,b.commit)
	// Retain the admission slot until the bounded database operation finishes.
	r:=<-call.done
	return r.project,r.err
}

func (b *batchedProjectResolver) commit(_ byte,calls []*authBatchCall) {
	active:=make([]*authBatchCall,0,len(calls))
	keys:=make([][]byte,0,len(calls))
	for _,c:=range calls {
		if err:=c.ctx.Err();err!=nil {c.done<-projectResolutionResult{err:err};continue}
		active=append(active,c)
		keys=append(keys,c.digest[:])
	}
	if len(active)==0 {return}
	ctx,cancel:=context.WithTimeout(context.Background(),time.Second)
	defer cancel()
	projects,err:=b.store.resolveAdmissionBatch(ctx,keys)
	for _,c:=range active {
		result:=projectResolutionResult{err:err}
		if c.ctx.Err()!=nil {result.err=c.ctx.Err()} else if err==nil {
			if project,ok:=projects[c.digest];ok {result.project=project} else {result.err=errAuthorization}
		}
		c.done<-result
	}
}

func (s postgresStore) resolveAdmissionBatch(ctx context.Context,keys [][]byte)(map[[32]byte]string,error) {
	rows,err:=s.db.Query(ctx,`
		SELECT k.digest,p.id::text
		FROM hookstride_data.api_keys k
		JOIN hookstride_data.projects p ON p.id=k.project_id
		WHERE k.digest=ANY($1::bytea[]) AND p.active AND k.revoked_at IS NULL
		  AND (k.expires_at IS NULL OR k.expires_at>statement_timestamp())
		  AND (p.config_expires_at IS NULL OR p.config_expires_at>statement_timestamp())`,keys)
	if err!=nil {return nil,err}
	defer rows.Close()
	projects:=make(map[[32]byte]string,len(keys))
	for rows.Next() {
		var raw []byte
		var project string
		if err:=rows.Scan(&raw,&project);err!=nil {return nil,err}
		if len(raw)!=32 {return nil,errors.New("invalid stored credential digest")}
		var digest [32]byte
		copy(digest[:],raw)
		projects[digest]=project
	}
	if err:=rows.Err();err!=nil {return nil,err}
	return projects,nil
}
