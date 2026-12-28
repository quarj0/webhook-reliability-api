package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"log"
	"os"
	"time"
)

func runProjectWorker(ctx, startup context.Context, dsn string, production bool) {
	isolated := os.Getenv("HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER") == "1"
	if isolated {
		if err := checkWorkerNetwork(); err != nil {
			log.Fatal(err)
		}
	}
	allowIdle := os.Getenv("HOOKSTRIDE_GO_ALLOW_IDLE_WORKER") == "1"
	pilot := os.Getenv("HOOKSTRIDE_GO_DELIVERY_PROJECT_ID")
	list := os.Getenv("HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS")
	fleet, err := fleetDeliveryMode(os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID"), pilot, list)
	if err != nil {
		log.Fatal(err)
	}
	var projects []string
	if !fleet {
		projects, err = stagingDeliveryProjects(pilot, list, allowIdle)
	}
	if err != nil {
		log.Fatal(err)
	}
	key, err := base64.StdEncoding.Strict().DecodeString(os.Getenv("HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY"))
	if err != nil || len(key) != 32 {
		log.Fatal("set HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY to a base64-encoded 32-byte key")
	}
	proxy, err := parseDeliveryProxy(os.Getenv("HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY"))
	if err != nil {
		log.Fatal(err)
	}
	parallelism, err := configuredDeliveryParallelism()
	if err != nil {
		log.Fatal(err)
	}
	required := os.Getenv("HOOKSTRIDE_GO_REQUIRE_DELIVERY_AUTHORITY")
	generation := os.Getenv("HOOKSTRIDE_GO_DELIVERY_AUTHORITY_EPOCH")
	if fleet {
		// Commissioning pins generation 1. Never discover a replacement
		// generation from mutable project rows.
		required = "1"
		if generation == "" {
			generation = "1"
		}
	}
	epoch, err := deliveryWorkerEpoch(required, generation)
	if err != nil {
		log.Fatal(err)
	}
	if fleet && (epoch == "" || os.Getenv("HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER") != "1") {
		log.Fatal("fleet delivery requires pinned authority and isolated worker networking")
	}
	if production && (!fleet || epoch != "1") {
		log.Fatal("production Go worker requires a pinned fleet and authority epoch")
	}
	pool := openPoolWithEpoch(startup, dsn, int32(parallelism), epoch)
	defer pool.Close()
	targetID := os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID")
	if production && checkProductionFleetBinding(startup, pool, productionWorkerLogin, targetID) != nil {
		log.Fatal("production Go worker database binding is unavailable")
	}
	if !(postgresStore{pool}).projectWorkerReady(startup, projects, allowIdle || fleet) {
		log.Fatal("delivery schema or synced project is unavailable")
	}

	if !fleet && len(projects) == 0 {
		log.Print("Go staging delivery worker idle: no projects selected")
		<-ctx.Done()
		return
	}

	if epoch != "" {
		if err := (postgresStore{pool}).checkDeliveryAuthority(startup, projects, fleet); err != nil {
			log.Fatal(err)
		}
	}

	goReplay := false
	if fleet {
		goReplay, err = commissionedReplayMode(startup, pool, fleet)
		if err == nil {
			err = refreshReplayWorkerReceipt(startup, pool)
		}
		if err != nil {
			if versionedReplayInstalled(startup, pool) {
				goReplay = true
				log.Print("Versioned auto-replay receipt unavailable; funded delivery continues")
			} else {
				goReplay = false
				log.Print("Restricted replay worker unavailable; continuing ordinary delivery")
			}
		}
	}

	customRate, err := (postgresStore{pool}).customDispatchCapability(startup)
	if err != nil || (customRate && epoch == "") {
		log.Fatal("Custom dispatch authority is incomplete")
	}
	client := deliveryReceiverClient(proxy, parallelism)
	defer client.CloseIdleConnections()
	worker := deliveryWorker{
		store:  postgresStore{pool},
		client: client, mtlsProxy: proxy, notify: deliveryNotificationsEnabled(),
		circuit:                 fleet,
		commissioned:            epoch != "",
		networkIsolationChecked: fleet && isolated,
		commissionedReplay:      goReplay,
		adaptiveDestination:     fleet,
		customRate:              customRate,
		terminalNotices:         true,
		observeHTTP:             configuredDeliveryHTTPObserver(),
	}
	if fleet {
		if production {
			closeHealth, err := startProductionWorkerReadiness(ctx, func(check context.Context) error {
				if err := checkProductionFleetBinding(check, pool, productionWorkerLogin, targetID); err != nil {
					return err
				}
				return (postgresStore{pool}).checkDeliveryAuthority(check, nil, true)
			})
			if err != nil {
				log.Fatal("production Go worker readiness listener unavailable")
			}
			defer closeHealth()
		}
		log.Print("Go commissioned fleet worker started")
		runCommissionedFleet(ctx, worker, key, parallelism)
		return
	}

	retentionDone := make(chan struct{})
	go func() {
		defer close(retentionDone)
		runDeliveryRetention(ctx, pool, projects, epoch != "")
	}()
	defer func() { <-retentionDone }()
	log.Printf("Go staging delivery worker started for %d project(s)", len(projects))
	workers := make([]deliveryWorker, len(projects))
	for i, project := range projects {
		resolver, err := newProjectDeliveryResolver(project, key)
		if err != nil {
			log.Fatal("could not initialize the delivery configuration cipher")
		}
		workers[i] = worker
		workers[i].target.scope.project = project
		workers[i].resolveTarget = resolver
	}
	if len(workers) == 1 {
		workers[0].run(ctx, parallelism)
		return
	}

	scheduler := deliverySchedule{workers: workers, ready: make([]bool, len(workers))}
	pollCtx, cancel := context.WithCancel(ctx)
	pollDone := make(chan struct{})
	go func() {
		defer close(pollDone)
		scheduler.poll(pollCtx, projects)
	}()
	worker.runClaims(ctx, parallelism, scheduler.runNext)
	cancel()
	<-pollDone
}

// Empty scope is never a wildcard and is accepted only in staging idle mode.
func stagingDeliveryProjects(pilot, list string, allowIdle bool) ([]string, error) {
	if allowIdle && pilot == "" && list == "" {
		return []string{}, nil
	}
	return managedDeliveryProjects(pilot, list)
}

func newProjectDeliveryResolver(project string, key []byte) (func(deliveryJob) (deliveryTarget, error), error) {
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	aead, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	legacy := func(job deliveryJob) (deliveryTarget, error) {
		unavailable := errors.New("invalid delivery configuration")
		if len(job.config) < aead.NonceSize()+aead.Overhead() {
			return deliveryTarget{}, unavailable
		}
		nonce, ciphertext := job.config[:aead.NonceSize()], job.config[aead.NonceSize():]
		aad := []byte("hookstride:go-destination:v1:" + project + ":" + job.destination)
		raw, err := aead.Open(nil, nonce, ciphertext, aad)
		version := 1
		if err != nil {
			// A distinct AAD version makes older workers fail closed.
			version = 2
			aad = []byte("hookstride:go-destination:v2:" + project + ":" + job.destination)
			raw, err = aead.Open(nil, nonce, ciphertext, aad)
		}
		if err != nil {
			version = 3
			aad = []byte("hookstride:go-destination:v3:" + project + ":" + job.destination)
			raw, err = aead.Open(nil, nonce, ciphertext, aad)
			if err != nil {
				return deliveryTarget{}, unavailable
			}
		}
		var config struct {
			URL              string                   `json:"url"`
			Secret           string                   `json:"secret"`
			SigningProtocol  string                   `json:"signing_protocol"`
			Contract         *deliveryPayloadContract `json:"payload_contract"`
			AuthMode         string                   `json:"auth_mode"`
			Credential       string                   `json:"credential"`
			AutoReplayPolicy string                   `json:"auto_replay_policy"`
			ExtendedRecovery bool                     `json:"extended_recovery"`
		}
		if err := json.Unmarshal(raw, &config); err != nil || !validReceiverURL(config.URL) || config.Secret == "" ||
			(version == 2 && config.Contract == nil) ||
			(version == 1 && config.Contract != nil) ||
			(config.Contract != nil && (!config.Contract.valid() || !validDeliveryAuth(config.AuthMode, config.Credential))) ||
			(config.Contract == nil && (config.AuthMode != "" || config.Credential != "")) ||
			(version != 3 && config.SigningProtocol != "") ||
			(version == 3 && config.SigningProtocol != "standard_webhooks") {
			return deliveryTarget{}, unavailable
		}
		if version == 3 {
			if _, err := decodeStandardDeliverySecret(config.Secret); err != nil {
				return deliveryTarget{}, unavailable
			}
		}
		policy, err := hex.DecodeString(config.AutoReplayPolicy)
		if err != nil || (len(policy) != 0 && len(policy) != 32) {
			return deliveryTarget{}, unavailable
		}
		return deliveryTarget{
			scope: destinationScope{project: project, destination: job.destination},
			url:   config.URL, secret: []byte(config.Secret), signingProtocol: config.SigningProtocol, payloadContract: config.Contract,
			authMode: config.AuthMode, credential: config.Credential, autoReplayPolicy: policy, extendedRecovery: config.ExtendedRecovery,
		}, nil
	}
	return func(job deliveryJob) (deliveryTarget, error) {
		if !job.mtlsRequired {
			return legacy(job)
		}
		scope := destinationScope{project: project, destination: job.destination}
		authority := mtlsProjectionAuthority{workspace: job.mtlsWorkspace, environment: "production", generation: job.mtlsGeneration}
		opened, err := openMTLSProjection(key, scope, authority, job, legacy, time.Now())
		if err != nil {
			return deliveryTarget{}, errMTLSCredential
		}
		target := opened.target
		target.mtls = &opened.material
		return target, nil
	}, nil
}

func (s postgresStore) projectWorkerReady(ctx context.Context, projects []string, allowIdle bool) bool {
	var ready bool
	err := s.db.QueryRow(ctx, `
		SELECT to_regclass('hookstride_data.destination_delivery') IS NOT NULL
		  AND to_regclass('hookstride_data.recovery_notice_sequences') IS NOT NULL
		  AND EXISTS (SELECT 1 FROM information_schema.columns
		    WHERE table_schema = 'hookstride_data' AND table_name = 'delivery_outbox'
		      AND column_name = 'payload_contract_snapshot')
		  AND EXISTS (SELECT 1 FROM information_schema.columns
		    WHERE table_schema = 'hookstride_data' AND table_name = 'events'
		      AND column_name = 'recovery_replay_count')
		  AND EXISTS (
		    -- A delivery-only login does not read recovery notices. Inspect
		    -- the schema without requiring access to another role's data.
		    SELECT 1 FROM pg_catalog.pg_attribute
		    WHERE attrelid = to_regclass('hookstride_data.recovery_notices')
		      AND attname = 'event_id' AND attnum > 0 AND NOT attisdropped
		  )
		  AND EXISTS (
		    SELECT 1 FROM information_schema.columns
		    WHERE table_schema = 'hookstride_data' AND table_name = 'projects'
		      AND column_name = 'config_expires_at'
		  )
		  AND ($2::boolean OR EXISTS (
		    SELECT 1 FROM hookstride_data.projects
		    WHERE id = ANY($1::text[]::uuid[]) AND config_expires_at IS NOT NULL
		  ))`, projects, allowIdle).Scan(&ready)
	return err == nil && ready
}

