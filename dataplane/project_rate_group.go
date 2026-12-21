package main

import (
	"context"
	"time"
)

type rateCall struct {
	ctx context.Context
	done chan rateResult
}

type rateResult struct {
	allowed bool
	err error
}

type groupedProjectRate struct {
	store postgresStore
	spacing time.Duration
	burst int
	queue intakeQueue[string,*rateCall]
}

func newGroupedProjectRate(store postgresStore, spacing time.Duration, burst int) *groupedProjectRate {
	return &groupedProjectRate{store:store,spacing:spacing,burst:burst,queue:intakeQueue[string,*rateCall]{limit:32}}
}

func (g *groupedProjectRate) take(ctx context.Context, project string) (bool,error) {
	if err:=ctx.Err();err!=nil {return false,err}
	c:=&rateCall{ctx:ctx,done:make(chan rateResult,1)}
	g.queue.add(project,c,g.commit)
	// Wait for the bounded database call before releasing HTTP admission.
	// This keeps pending rate requests bounded by admitted HTTP work.
	r:=<-c.done
	return r.allowed,r.err
}

func (g *groupedProjectRate) commit(project string, calls []*rateCall) {
	active:=calls[:0]
	for _,c:=range calls {
		if err:=c.ctx.Err();err!=nil {c.done<-rateResult{err:err};continue}
		active=append(active,c)
	}
	if len(active)==0 {return}
	ctx,cancel:=context.WithTimeout(context.Background(),time.Second)
	defer cancel()
	var granted int
	err:=g.store.db.QueryRow(ctx,`SELECT hookstride_data.take_project_tokens($1::uuid,$2::interval,$3,$4)`,project,g.spacing,g.burst,len(active)).Scan(&granted)
	for i,c:=range active {
		// Cancellation after reservation can consume a rate token but never
		// creates an event or debits the customer's purchased allowance.
		if err==nil && c.ctx.Err()!=nil {c.done<-rateResult{err:c.ctx.Err()};continue}
		c.done<-rateResult{allowed:err==nil&&i<granted,err:err}
	}
}
