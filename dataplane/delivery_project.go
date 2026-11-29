package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"encoding/base64"
	"encoding/json"
	"errors"
	"log"
	"os"
)

func runProjectWorker(ctx, startup context.Context, dsn string) {
	if os.Getenv("HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER") == "1" {
		if err := checkWorkerNetwork(); err != nil {
			log.Fatal(err)
		}
	}
	projects, err := managedDeliveryProjects(
		os.Getenv("HOOKSTRIDE_GO_DELIVERY_PROJECT_ID"),
		os.Getenv("HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS"),
	)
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
	pool := openPool(startup, dsn, int32(parallelism))
	defer pool.Close()
	var ready bool
	if err := pool.QueryRow(startup, `
		SELECT to_regclass('hookstride_data.destination_delivery') IS NOT NULL
		  AND to_regclass('hookstride_data.recovery_notice_sequences') IS NOT NULL
		  AND EXISTS (
		    SELECT 1 FROM information_schema.columns
		    WHERE table_schema = 'hookstride_data' AND table_name = 'recovery_notices'
		      AND column_name = 'event_id'
		  )
		  AND EXISTS (
		    SELECT 1 FROM hookstride_data.projects
		    WHERE id = ANY($1::text[]::uuid[]) AND config_expires_at IS NOT NULL
		  )`, projects).Scan(&ready); err != nil || !ready {
		log.Fatal("delivery schema or synced project is unavailable")
	}

	extendedRecovery:=os.Getenv("HOOKSTRIDE_GO_EXTENDED_RECOVERY") == "1"
	if extendedRecovery && (!circuitBreakerEnabled() || os.Getenv("HOOKSTRIDE_GO_ADAPTIVE_DESTINATION") != "1") {
		log.Fatal("extended recovery requires circuit breaking and adaptive destination concurrency")
	}
	client := deliveryReceiverClient(proxy, parallelism)
	defer client.CloseIdleConnections()
	retentionDone := make(chan struct{})
	go func() {
		defer close(retentionDone)
		runDeliveryRetention(ctx, pool, projects)
	}()
	defer func() { <-retentionDone }()
	log.Printf("Go staging delivery worker started for %d project(s)", len(projects))
	worker := deliveryWorker{
		store: postgresStore{pool},
		client: client, notify: deliveryNotificationsEnabled(),
		circuit: circuitBreakerEnabled(),
		limitDestination: os.Getenv("HOOKSTRIDE_GO_DESTINATION_CONCURRENCY") == "1",
		adaptiveDestination: os.Getenv("HOOKSTRIDE_GO_ADAPTIVE_DESTINATION") == "1",
		extendedRecovery: extendedRecovery,
		terminalNotices: os.Getenv("HOOKSTRIDE_GO_TERMINAL_ALERTS_ENABLED") == "1",
		observeHTTP: configuredDeliveryHTTPObserver(),
	}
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

func newProjectDeliveryResolver(project string, key []byte) (func(deliveryJob) (deliveryTarget, error), error) {
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	aead, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	return func(job deliveryJob) (deliveryTarget, error) {
		unavailable := errors.New("invalid delivery configuration")
		if len(job.config) < aead.NonceSize()+aead.Overhead() {
			return deliveryTarget{}, unavailable
		}
		nonce, ciphertext := job.config[:aead.NonceSize()], job.config[aead.NonceSize():]
		aad := []byte("hookstride:go-destination:v1:" + project + ":" + job.destination)
		raw, err := aead.Open(nil, nonce, ciphertext, aad)
		if err != nil {
			return deliveryTarget{}, unavailable
		}
		var config struct {
			URL    string `json:"url"`
			Secret string `json:"secret"`
		}
		if err := json.Unmarshal(raw, &config); err != nil || !validReceiverURL(config.URL) || config.Secret == "" {
			return deliveryTarget{}, unavailable
		}
		return deliveryTarget{
			scope: destinationScope{project: project, destination: job.destination},
			url:   config.URL, secret: []byte(config.Secret),
		}, nil
	}, nil
}
