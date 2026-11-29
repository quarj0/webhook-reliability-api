package main

import (
	"context"
	"errors"
	"hash/fnv"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"
)

type pipelineRateCall struct {
	project string
	ctx context.Context
	done chan rateResult
}

// Candidate-only bounded cross-project batching. No local token cache:
// every grant is recorded by the existing shared PostgreSQL limiter.
// Four shards allow unrelated projects to progress independently.
// Bound database concurrency independently of tenant count.
const pipelineRateShards = 4

type pipelineProjectRate struct {
	store postgresStore
	spacing time.Duration
	burst int
	queue intakeQueue[uint32,*pipelineRateCall]
}

func newPipelineProjectRate(store postgresStore, spacing time.Duration, burst int) *pipelineProjectRate {
	return &pipelineProjectRate{store:store,spacing:spacing,burst:burst,queue:intakeQueue[uint32,*pipelineRateCall]{limit:32}}
}

func (g *pipelineProjectRate) take(ctx context.Context, project string)(bool,error) {
	if err:=ctx.Err();err!=nil {return false,err}
	// A refill retry has a short deadline. Do not queue it behind an
	// unrelated one-second reservation. Execute the same authoritative
	// one-token SQL under its remaining context while holding admission.
	if deadline,ok:=ctx.Deadline();ok && time.Until(deadline)<=250*time.Millisecond {
		return reserveSingleGroupedToken(ctx,g.store,project,g.spacing,g.burst)
	}
	h:=fnv.New32a()
	_,_=h.Write([]byte(project))
	c:=&pipelineRateCall{project:project,ctx:ctx,done:make(chan rateResult,1)}
	g.queue.add(h.Sum32()%pipelineRateShards,c,g.commit)
	// Keep the admission slot until the queued transaction has finished.
	r:=<-c.done
	return r.allowed,r.err
}

func (g *pipelineProjectRate) commit(_ uint32,calls []*pipelineRateCall) {
	byProject:=make(map[string][]*pipelineRateCall)
	projects:=make([]string,0,len(calls))
	for _,c:=range calls {
		if err:=c.ctx.Err();err!=nil {c.done<-rateResult{err:err};continue}
		if _,ok:=byProject[c.project];!ok {projects=append(projects,c.project)}
		byProject[c.project]=append(byProject[c.project],c)
	}
	if len(projects)==0 {return}
	// Deterministic ordering avoids cycles between batches taking the
	// same project bucket locks. Do not return any grant before Close
	// confirms completion of the implicit PostgreSQL transaction.
	slices.Sort(projects)
	batch:=&pgx.Batch{}
	for _,project:=range projects {
		batch.Queue("SELECT hookstride_data.take_project_tokens($1::uuid,$2::interval,$3,$4)",project,g.spacing,g.burst,len(byProject[project]))
	}
	ctx,cancel:=context.WithTimeout(context.Background(),time.Second)
	defer cancel()
	results:=g.store.db.SendBatch(ctx,batch)
	grants:=make(map[string]int,len(projects))
	var failure error
	for _,project:=range projects {
		var granted int
		if err:=results.QueryRow().Scan(&granted);err!=nil {failure=err;break}
		if granted<0 || granted>len(byProject[project]) {failure=errors.New("invalid shared rate grant");break}
		grants[project]=granted
	}
	if err:=results.Close();err!=nil && failure==nil {failure=err}
	// Any database or commit error is ambiguous: fail closed for every
	// caller, including those whose individual query returned a grant.
	for _,project:=range projects {
		for i,c:=range byProject[project] {
			if err:=c.ctx.Err();err!=nil {c.done<-rateResult{err:err};continue}
			c.done<-rateResult{allowed:failure==nil && i<grants[project],err:failure}
		}
	}
}
