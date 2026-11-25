package main

import (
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
	store         postgresStore
	target        deliveryTarget
	client        *http.Client
	resolveTarget func(deliveryJob) (deliveryTarget, error)
}

func (w deliveryWorker) run(ctx context.Context, concurrency int) {
	var slots sync.WaitGroup
	for range concurrency {
		slots.Go(func() {
			for ctx.Err() == nil {
				worked, err := w.runOne(ctx)
				if worked && err == nil {
					continue
				}
				delay := deliveryPollInterval
				if err != nil {
					delay = time.Second
				}
				timer := time.NewTimer(delay)
				select {
				case <-ctx.Done():
				case <-timer.C:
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
	job, err := w.store.claimDelivery(claimCtx, w.target.scope, deliveryLease)
	cancelClaim()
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
	result, err := w.dispatch(requestCtx, *job, started)
	cancelRequest()
	if err != nil {
		slog.Error("delivery request preparation failed", "event_id", job.id)
		return true, err
	}
	resultCtx, cancelResult := context.WithTimeout(context.WithoutCancel(ctx), deliveryDBTimeout)
	defer cancelResult()
	wrote, err := w.store.finishDelivery(resultCtx, *job, result)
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
	req, err := signedDeliveryRequest(ctx, target, job, time.Now())
	if err != nil {
		return result, err
	}

	sentAt := time.Now()
	result.internalPreDispatchUS = sentAt.Sub(started).Microseconds()
	response, err := w.client.Do(req)
	headersAt := time.Now()
	var retryAfter string
	if err == nil {
		elapsed := headersAt.Sub(sentAt).Microseconds()
		result.receiverResponseUS = &elapsed
		result.status = &response.StatusCode
		retryAfter = response.Header.Get("Retry-After")
		// Reuse connections for small responses without retaining receiver data.
		_, _ = io.CopyN(io.Discard, response.Body, 4096)
		_ = response.Body.Close()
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
	result.classify(job.attempt, retryAfter, headersAt)
	return result, nil
}
