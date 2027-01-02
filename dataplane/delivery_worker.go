package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"sync"
	"time"
)

const (
	deliveryLease        = 30 * time.Second
	deliveryDBTimeout    = 3 * time.Second
	deliveryHTTPTimeout  = 8 * time.Second
	deliveryPollInterval = 200 * time.Millisecond
	deliveryParallelism  = 4
)

type deliveryWorker struct {
	wakePaced     func(time.Duration)
	store         postgresStore
	target        deliveryTarget
	client        *http.Client
	resolveTarget func(deliveryJob) (deliveryTarget, error)
	notify        bool
	circuit       bool
	limitDestination bool
	adaptiveDestination bool
	commissioned bool
	extendedRecovery bool
	terminalNotices bool
	observe       func(deliveryObservation)
	observeHTTP   func(deliveryHTTPObservation)
}

func (w deliveryWorker) run(ctx context.Context, concurrency int) {
	w.runClaims(ctx, concurrency, w.runOne)
}

func (w deliveryWorker) runClaims(ctx context.Context, concurrency int, claim func(context.Context) (bool, error)) {
	w.runClaimsWithWakeups(ctx, concurrency, claim, newDeliveryWakeups())
}

func (w deliveryWorker) runClaimsWithWakeups(ctx context.Context, concurrency int, claim func(context.Context) (bool, error), wake *deliveryWakeups) {
	var slots sync.WaitGroup
	if w.notify {
		listenerCtx, cancel := context.WithCancel(ctx)
		defer cancel()
		var listener sync.WaitGroup
		listener.Go(func() { listenDeliveryWakeups(listenerCtx, w.store.db, wake) })
		defer func() { cancel(); listener.Wait() }()
	}
	for range concurrency {
		slots.Go(func() {
			for ctx.Err() == nil {
				signal := wake.next() // Capture before claiming to avoid a missed wake-up.
				worked, err := claim(ctx)
				if worked && err == nil {
					continue
				}
				delay := deliveryPollInterval
				if err != nil {
					delay = time.Second
					signal = nil // Notifications must not bypass error backoff.
				}
				timer := time.NewTimer(delay)
				select {
				case <-ctx.Done():
				case <-timer.C:
				case <-signal:
				}
				timer.Stop()
			}
		})
	}
	slots.Wait()
}

func (w deliveryWorker) runOne(ctx context.Context) (bool, error) {
	started := time.Now()
	claimCtx, cancelClaim := context.WithTimeout(ctx, deliveryDBTimeout)
	job, err := w.store.claimDeliveryWithAdaptiveLimits(claimCtx, w.target.scope, deliveryLease, w.circuit, w.limitDestination, w.adaptiveDestination)
	cancelClaim()
	claimElapsed := time.Since(started)
	if err != nil {
		if ctx.Err() == nil {
			slog.Error("delivery claim failed", "project_id", w.target.scope.project)
		}
		return false, err
	}
	if job == nil {
		return false, nil
	}
	if job.reclaimed || job.dueWaitMS > 5000 {
		slog.Info("delivery claimed", "event_id", job.id, "reclaimed", job.reclaimed,
			"due_wait_ms", job.dueWaitMS, "event_age_ms", job.eventAgeMS)
	}

	// Finish an in-flight attempt during graceful shutdown within fixed limits.
	requestCtx, cancelRequest := context.WithTimeout(context.WithoutCancel(ctx), deliveryHTTPTimeout)
	var result deliveryResult
	var permit *circuitPermit
	allowed := true
	if w.limitDestination || w.adaptiveDestination {
		gateCtx, cancelGate := context.WithTimeout(requestCtx, deliveryDBTimeout)
		if w.adaptiveDestination {
			allowed, err = w.store.acquireAdaptivePermit(gateCtx, w.target.scope.project, *job)
		} else if w.commissioned {
			allowed, err = w.store.acquireCoordinatedPermit(gateCtx, w.target.scope.project, *job, false)
		} else {
			allowed, err = w.store.acquireDestinationPermit(gateCtx, w.target.scope.project, *job)
		}
		cancelGate()
	}
	if err == nil && allowed && w.circuit {
		gateCtx, cancelGate := context.WithTimeout(requestCtx, deliveryDBTimeout)
		permit, err = w.store.acquireCircuit(gateCtx, w.target.scope.project, *job)
		cancelGate()
	}
	if err == nil {
		if !allowed {
			result = deliveryResult{outcome: "deferred", failureType: "destination_concurrency", retryDelay: deliveryPollInterval}
		} else if w.circuit && permit == nil {
			result = deliveryResult{outcome: "deferred", failureType: "circuit_open", retryDelay: circuitCooldown}
		} else {
			result, err = w.dispatch(requestCtx, *job, started)
			result.circuit = permit
		}
	}
	result.destinationPermit = w.limitDestination && allowed
	result.adaptivePermit = w.adaptiveDestination && allowed
	result.terminalNotice = w.terminalNotices
	cancelRequest()
	if err != nil {
		slog.Error("delivery request preparation failed", "event_id", job.id)
		return true, err
	}
	resultCtx, cancelResult := context.WithTimeout(context.WithoutCancel(ctx), deliveryDBTimeout)
	defer cancelResult()
	commitStarted := time.Now()
	wrote, err := w.store.finishDelivery(resultCtx, *job, result)
	commitElapsed := time.Since(commitStarted)
	if w.observe != nil && wrote && err == nil {
		w.observe(deliveryObservation{job.attempt, claimElapsed, commitElapsed})
	}
	if claimElapsed > 50*time.Millisecond || commitElapsed > 50*time.Millisecond {
		slog.Info("delivery database timing", "event_id", job.id, "claim_ms", claimElapsed.Milliseconds(), "result_commit_ms", commitElapsed.Milliseconds())
	}
	if err != nil {
		slog.Error("delivery result commit failed", "event_id", job.id, "attempt", job.attempt)
	} else if !wrote {
		slog.Info("delivery result superseded", "event_id", job.id, "attempt", job.attempt)
	} else if result.outcome == "deferred" {
		slog.Warn("delivery deferred", "event_id", job.id, "failure_type", result.failureType)
	}
	return true, err
}

func (w deliveryWorker) dispatch(ctx context.Context, job deliveryJob, started time.Time) (deliveryResult, error) {
	var result deliveryResult
	if len(job.autoReplayPolicy) != 0 && job.autoReplayExpired {
		return deliveryResult{outcome: "failed", failureType: "auto_replay_expired"}, nil
	}
	target := w.target
	if w.resolveTarget != nil {
		var err error
		target, err = w.resolveTarget(job)
		if err != nil {
			result.failureType = "destination_config_unavailable"
			result.classify(job.attempt, "", time.Now())
			return result, nil
		}
	}
	if len(job.autoReplayPolicy) != 0 && !bytes.Equal(job.autoReplayPolicy, target.autoReplayPolicy) {
		return deliveryResult{outcome: "failed", failureType: "auto_replay_policy_changed"}, nil
	}
	result.autoReplayPolicy = target.autoReplayPolicy
	if target.payloadContract != nil || len(job.payloadContractSnapshot) != 0 {
		ctxSnapshot, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		frozen, err := w.store.freezeDeliveryContract(ctxSnapshot, job, target)
		cancel()
		if err != nil { return result, err }
		if frozen.AuthMode != "" && frozen.AuthMode != "signed" && frozen.AuthMode != target.authMode {
			result.failureType = "invalid_payload_contract"
			result.outcome = "failed"
			return result, nil
		}
		target.payloadContract = frozen.Contract
		target.authMode = frozen.AuthMode
	}
	httpCtx, cancelHTTP := context.WithCancel(ctx)
	defer cancelHTTP()
	req, err := signedDeliveryRequest(httpCtx, target, job, time.Now())
	if errors.Is(err, errDeliveryPayloadContract) {
		result.failureType = "invalid_payload_contract"
		result.outcome = "failed"
		return result, nil
	}
	if err != nil {
		return result, err
	}

	if target.dispatchRPS != 0 {
		gate, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		wait, err := w.store.paceDestination(gate, target.scope, job, target.dispatchRPS)
		cancel()
		if err != nil { return result, err }
		if wait == 0 && w.wakePaced != nil {
			w.wakePaced(destinationSpacing(target.dispatchRPS))
		}
		if wait > 0 {
			return deliveryResult{outcome: "deferred", failureType: "destination_rate", retryDelay: wait}, nil
		}
	}
	sentAt := time.Now()
	result.internalPreDispatchUS = sentAt.Sub(started).Microseconds()
	var trace *deliveryHTTPTrace
	if w.observeHTTP != nil {
		req, trace = startDeliveryHTTPTrace(req, sentAt)
	}
	response, err := w.client.Do(req)
	headersAt := time.Now()
	if trace != nil {
		w.observeHTTP(trace.snapshot(headersAt, err == nil))
	}
	var retryAfter string
	if err == nil {
		elapsed := headersAt.Sub(sentAt).Microseconds()
		result.receiverResponseUS = &elapsed
		result.status = &response.StatusCode
		retryAfter = response.Header.Get("Retry-After")
		finishReceiverBody(response, cancelHTTP)
	} else {
		switch {
		case errors.Is(err, errProxyUnavailable):
			result.failureType = "proxy_unavailable"
		case errors.Is(err, errProxyTunnel):
			result.failureType = "proxy_tunnel_unconfirmed"
		case errors.Is(err, errProxyPolicy):
			result.failureType = "network_policy"
		}
	}
	result.receiverRetryAfter = max(0, requestedDelay(retryAfter, headersAt))
	if w.extendedRecovery {
		result.classifyExtended(job.attempt,retryAfter,headersAt,job.createdAt)
	} else {
		result.classify(job.attempt, retryAfter, headersAt)
	}
	if len(job.autoReplayPolicy) != 0 && result.outcome == "retry" {
		result.outcome = "failed"
		result.retryDelay = 0
	}
	return result, nil
}

// Headers determine the outcome. A peer delaying its optional response body
// must not occupy a delivery slot for the full request deadline.
func finishReceiverBody(response *http.Response, cancel context.CancelFunc) {
	defer response.Body.Close()
	if response.Body == http.NoBody || response.ContentLength > 4096 {
		return
	}
	timer := time.AfterFunc(100*time.Millisecond, cancel)
	defer timer.Stop()
	_, _ = io.CopyN(io.Discard, response.Body, 4096)
}
