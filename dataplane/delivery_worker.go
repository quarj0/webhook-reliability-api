package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/url"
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
	// Test fixtures may install trust for their synthetic receiver; production uses nil.
	mtlsClientFactory       func(destinationScope, string, *url.URL, []byte, []byte, time.Time, func(context.Context) error) (*destinationMTLSClient, error)
	mtlsProxy               *url.URL
	store                   postgresStore
	target                  deliveryTarget
	client                  *http.Client
	resolveTarget           func(deliveryJob) (deliveryTarget, error)
	notify                  bool
	circuit                 bool
	limitDestination        bool
	adaptiveDestination     bool
	commissioned            bool
	networkIsolationChecked bool
	commissionedReplay      bool
	customRate              bool
	extendedRecovery        bool
	terminalNotices         bool
	observe                 func(deliveryObservation)
	observeHTTP             func(deliveryHTTPObservation)
}

func (w deliveryWorker) run(ctx context.Context, concurrency int) {
	w.runClaims(ctx, concurrency, w.runOne)
}

func (w deliveryWorker) runClaims(ctx context.Context, concurrency int, claim func(context.Context) (bool, error)) {
	var slots sync.WaitGroup
	wake := newDeliveryWakeups()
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
	result.commissionedReplay = w.commissionedReplay
	result.commissioned = w.commissioned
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
	if len(job.autoReplayPolicy) != 0 && w.commissioned && !w.commissionedReplay {
		return deliveryResult{outcome: "failed", failureType: "auto_replay_unavailable"}, nil
	}
	if len(job.autoReplayPolicy) != 0 && w.commissionedReplay {
		checkCtx, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		allowed, err := w.store.commissionedReplayDispatchAllowed(checkCtx, job)
		cancel()
		if err != nil {
			return result, err
		}
		if !allowed {
			return deliveryResult{outcome: "failed", failureType: "auto_replay_policy_changed"}, nil
		}
	}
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
	if job.mtlsRequired != (target.mtls != nil) {
		result.failureType = "destination_config_unavailable"
		result.classify(job.attempt, "", time.Now())
		return result, nil
	}
	if len(job.autoReplayPolicy) != 0 && !bytes.Equal(job.autoReplayPolicy, target.autoReplayPolicy) {
		return deliveryResult{outcome: "failed", failureType: "auto_replay_policy_changed"}, nil
	}
	result.autoReplayPolicy = target.autoReplayPolicy
	if target.payloadContract != nil || len(job.payloadContractSnapshot) != 0 {
		ctxSnapshot, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		frozen, err := w.store.freezeDeliveryContract(ctxSnapshot, job, target)
		cancel()
		if err != nil {
			return result, err
		}
		if frozen.AuthMode != "" && frozen.AuthMode != "signed" && frozen.AuthMode != target.authMode {
			result.failureType = "invalid_payload_contract"
			result.outcome = "failed"
			return result, nil
		}
		target.payloadContract = frozen.Contract
		target.authMode = frozen.AuthMode
	}
	req, err := signedDeliveryRequest(ctx, target, job, time.Now())
	if errors.Is(err, errDeliveryPayloadContract) {
		result.failureType = "invalid_payload_contract"
		result.outcome = "failed"
		return result, nil
	}
	if err != nil {
		return result, err
	}

	// Resolve the exact transport before reserving the workspace start.
	// A slow mTLS credential check must not consume an earlier rolling slot.
	var send func(*http.Request) (*http.Response, error)
	if target.mtls != nil {
		material := target.mtls
		digest := sha256.Sum256(job.config)
		verify := func(check context.Context) error {
			gate, cancel := context.WithTimeout(check, deliveryDBTimeout)
			defer cancel()
			if material.ExpiresAt <= time.Now().Unix() || !w.store.verifyMTLSDeliveryClaim(gate, job, target.scope, digest, material.CertificateFingerprint) {
				return errMTLSScope
			}
			return nil
		}
		if err = verify(ctx); err == nil {
			var client *destinationMTLSClient
			if w.mtlsClientFactory != nil {
				client, err = w.mtlsClientFactory(target.scope, target.url, w.mtlsProxy, []byte(material.CertificatePEM), []byte(material.PrivateKeyPEM), time.Now(), verify)
			} else {
				client, err = newDestinationMTLSClient(target.scope, target.url, w.mtlsProxy, []byte(material.CertificatePEM), []byte(material.PrivateKeyPEM), time.Now(), verify)
			}
			if err == nil {
				defer client.closeIdleConnections()
				send = func(request *http.Request) (*http.Response, error) { return client.do(target.scope, request) }
			}
		}
	} else {
		send = w.client.Do
	}
	if err == nil && send != nil && w.customRate {
		gateCtx, cancelGate := context.WithTimeout(ctx, deliveryDBTimeout)
		allowed, gateErr := w.store.authorizeCustomDispatch(gateCtx, w.target.scope.project, job)
		cancelGate()
		if gateErr != nil {
			return result, gateErr
		}
		if !allowed {
			return deliveryResult{outcome: "deferred", failureType: "workspace_delivery_rate", retryDelay: deliveryPollInterval}, nil
		}
	}
	sentAt := time.Now()
	result.internalPreDispatchUS = sentAt.Sub(started).Microseconds()
	req, trace := startDeliveryHTTPTrace(req, sentAt)
	var response *http.Response
	if err == nil && send != nil {
		response, err = send(req)
	}
	if target.mtls == nil {
		// Advisory observation only after the actual ordinary HTTP dispatch.
		// Neither a deferred job nor a failed preparation is evidence, and
		// mTLS readiness is never inferred from this transport observation.
		if w.commissioned && w.networkIsolationChecked {
			result.securityPolicyVersion = 1
		}
	}
	headersAt := time.Now()
	observation := trace.snapshot(headersAt, err == nil)
	if w.observeHTTP != nil {
		w.observeHTTP(observation)
	}
	result.observedDNSUS, result.observedConnectUS, result.observedTLSUS = observation.DNSUS, observation.ConnectUS, observation.TLSUS
	// A successful response or a completed HTTP write proves dispatch, not receiver verification.
	if response != nil || observation.RequestWrittenUS != nil {
		result.requestSigningProtocol, result.requestHeaderEvidence = deliveryHeaderEvidence(req)
	}
	var retryAfter string
	if err == nil {
		elapsed := headersAt.Sub(sentAt).Microseconds()
		result.receiverResponseUS = &elapsed
		result.status = &response.StatusCode
		result.responseHeaderEvidence = deliveryResponseEvidence(response)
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
		case errors.Is(err, errMTLSScope), errors.Is(err, errMTLSCredential):
			result.failureType = "destination_config_unavailable"
		}
	}
	duration := time.Since(sentAt).Microseconds()
	result.dispatchDurationUS = &duration
	result.receiverRetryAfter = max(0, requestedDelay(retryAfter, headersAt))
	if w.extendedRecovery || (w.commissioned && target.extendedRecovery && w.circuit && w.adaptiveDestination) {
		result.classifyExtended(job.attempt, retryAfter, headersAt, job.createdAt)
	} else {
		result.classify(job.attempt, retryAfter, headersAt)
	}
	if len(job.autoReplayPolicy) != 0 && result.outcome == "retry" {
		result.outcome = "failed"
		result.retryDelay = 0
	}
	return result, nil
}

func (s postgresStore) verifyMTLSDeliveryClaim(ctx context.Context, job deliveryJob, scope destinationScope, digest [32]byte, leafFingerprint string) bool {
	if !job.mtlsRequired || scope.destination != job.destination || !uuidPattern.MatchString(job.mtlsWorkspace) || !uuidPattern.MatchString(job.mtlsGeneration) {
		return false
	}
	// Older projects retain the exact existing verifier. Permanent
	// versioned lineage requires a current source leaf and the new verifier;
	// missing function/privilege can never fall back to legacy authority.
	var versioned, proofAvailable bool
	if err := s.db.QueryRow(ctx, `
		SELECT coalesce(to_jsonb(p)->>'versioned_billing_target_id','')<>''
		    OR coalesce(to_jsonb(p)->>'versioned_delivery_target_id','')<>'',
		       to_regprocedure('hookstride_data.verify_versioned_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea,text)') IS NOT NULL
		FROM hookstride_data.projects p WHERE p.id=$1::uuid
	`, scope.project).Scan(&versioned, &proofAvailable); err != nil {
		return false
	}
	var valid bool
	if versioned {
		if !proofAvailable {
			return false
		}
		err := s.db.QueryRow(ctx,
			"SELECT hookstride_data.verify_versioned_mtls_delivery_claim($1::uuid,$2::uuid,$3::uuid,$4::uuid,$5::uuid,$6::uuid,$7,$8)",
			scope.project, job.mtlsWorkspace, scope.destination, job.mtlsGeneration, job.id, job.lease, digest[:], leafFingerprint,
		).Scan(&valid)
		return err == nil && valid
	}
	err := s.db.QueryRow(ctx,
		"SELECT hookstride_data.verify_mtls_delivery_claim($1::uuid,$2::uuid,$3::uuid,$4::uuid,$5::uuid,$6::uuid,$7)",
		scope.project, job.mtlsWorkspace, scope.destination, job.mtlsGeneration, job.id, job.lease, digest[:],
	).Scan(&valid)
	return err == nil && valid
}
