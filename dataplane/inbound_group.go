package main

import (
	"context"
	"errors"
	"time"
)

type managedRoute struct {
	project, source, snapshot, destination string
}

type inboundCall struct {
	ctx     context.Context
	source  inboundSource
	message inboundMessage
	done    chan inboundReply
}

type inboundReply struct {
	result inboundResult
	err    error
}

func (g *groupedIntake) acceptInbound(ctx context.Context, source inboundSource, msg inboundMessage) (inboundResult, error) {
	if source.snapshot == nil || source.activation != "" || len(msg.Destinations) != 1 {
		return g.postgresStore.acceptInbound(ctx, source, msg)
	}
	route := managedRoute{source.Project, source.ID, string(source.snapshot), msg.Destinations[0]}
	call := &inboundCall{ctx, source, msg, make(chan inboundReply, 1)}
	g.incoming.add(route, call, g.commitInbound)
	reply := <-call.done
	return reply.result, reply.err
}

func (g *groupedIntake) acceptInboundBatch(ctx context.Context, source inboundSource, messages []inboundMessage) ([]inboundResult, error) {
	return g.postgresStore.acceptInboundBatch(ctx, source, messages)
}

func (g *groupedIntake) commitInbound(route managedRoute, calls []*inboundCall) {
	active := calls[:0]
	var keys, types, bodies, providers, schemes []string
	var fingerprints [][]byte
	for _, c := range calls {
		if err := c.ctx.Err(); err != nil {
			c.done <- inboundReply{err: err}
			continue
		}
		active = append(active, c)
		keys = append(keys, c.message.Key)
		types = append(types, c.message.Type)
		bodies = append(bodies, string(c.message.payloadFor(route.destination)))
		fingerprints = append(fingerprints, c.message.Fingerprint[:])
		providers = append(providers, c.message.verifiedProvider)
		schemes = append(schemes, c.message.verificationScheme)
	}
	if len(active) == 0 {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	records, err := g.bulkIntake(ctx, inboundBulkStatement, len(active),
		route.project, route.source, []byte(route.snapshot), route.destination, keys, fingerprints, types, bodies, providers, schemes)
	for i, c := range active {
		if errors.Is(err, errRetrySeparately) {
			result, perRequestErr := g.postgresStore.acceptInbound(c.ctx, c.source, c.message)
			c.done <- inboundReply{result, perRequestErr}
		} else if err != nil {
			c.done <- inboundReply{err: err}
		} else {
			c.done <- inboundReply{result: inboundResult{ID: records[i].id, Type: c.message.Type, Routed: 1}}
		}
	}
}
