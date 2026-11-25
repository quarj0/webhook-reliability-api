package main

import (
	"context"
	"io"
	"log"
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
	store  postgresStore
	target deliveryTarget
	client *http.Client
}

func (w deliveryWorker) run(ctx context.Context, concurrency int) {
	var slots sync.WaitGroup
	for range concurrency {
		slots.Go(func() {
			for ctx.Err() == nil {
				worked, err := w.runOne(ctx)
				if err != nil && ctx.Err() == nil {
					log.Print("data-plane worker could not process a delivery")
				}
				if worked && err == nil {
					continue
				}
				timer := time.NewTimer(deliveryPollInterval)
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
	if err != nil || job == nil {
		return false, err
	}

	// Finish an in-flight attempt during graceful shutdown within fixed limits.
	requestCtx, cancelRequest := context.WithTimeout(context.WithoutCancel(ctx), deliveryHTTPTimeout)
	result, err := w.dispatch(requestCtx, *job, started)
	cancelRequest()
	if err != nil {
		return true, err
	}
	resultCtx, cancelResult := context.WithTimeout(context.WithoutCancel(ctx), deliveryDBTimeout)
	defer cancelResult()
	_, err = w.store.finishDelivery(resultCtx, *job, result)
	return true, err
}

func (w deliveryWorker) dispatch(ctx context.Context, job deliveryJob, started time.Time) (deliveryResult, error) {
	var result deliveryResult
	req, err := signedDeliveryRequest(ctx, w.target, job, time.Now())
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
	}
	result.classify(job.attempt, retryAfter, headersAt)
	return result, nil
}
