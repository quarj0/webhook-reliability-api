package main

import (
	"context"
	"errors"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func main() {
	const usage = "usage: hookstride-data-plane {serve|serve-public-ingress|serve-mtls-ingress|serve-mtls-issuer|serve-probes|init-schema|deliver-synthetic|deliver-project|staging-serve|staging-serve-public-ingress|staging-deliver-project|check-health|check-probe-health|check-worker-network}"
	if len(os.Args) != 2 {
		log.Fatal(usage)
	}
	originalCommand := os.Args[1]
	if originalCommand == "serve-mtls-issuer" {
		runManagedMTLSIssuer()
		return
	}
	command, err := stagingRuntimeCommand(originalCommand)
	if err != nil {
		log.Fatal("could not clear retired staging project selectors")
	}
	os.Args[1] = command
	switch os.Args[1] {
	case "serve-probes":
		runDestinationProbeServer()
		return
	case "check-health":
		if err := checkHealth(); err != nil {
			log.Fatal("Go data plane health check failed")
		}
		return
	case "check-probe-health":
		if err := checkDestinationProbeHealth(); err != nil {
			log.Fatal("Go destination probe health check failed")
		}
		return
	case "check-worker-network":
		if err := checkWorkerNetwork(); err != nil {
			log.Fatal(err)
		}
		return
	case "serve", "serve-public-ingress", "serve-mtls-ingress", "init-schema", "deliver-synthetic", "deliver-project":
	default:
		log.Fatal(usage)
	}
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_DATABASE_URL")
	if dsn == "" {
		log.Fatal("HOOKSTRIDE_DATA_PLANE_DATABASE_URL is required")
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	startup, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()

	if os.Args[1] == "serve-mtls-ingress" {
		runInboundMTLSIngress(ctx, startup, dsn)
		return
	}

	if os.Args[1] == "deliver-synthetic" {
		runSyntheticWorker(ctx, startup, dsn)
		return
	}
	if os.Args[1] == "deliver-project" {
		runProjectWorker(ctx, startup, dsn)
		return
	}

	writer := openPool(startup, dsn, 12)
	defer writer.Close()
	if os.Args[1] == "init-schema" {
		if err := initializeSchema(startup, writer); err != nil {
			log.Fatal("could not initialize the data-plane schema")
		}
		return
	}

	var schemaReady bool
	err = writer.QueryRow(startup, `
		SELECT to_regclass('hookstride_data.events') IS NOT NULL
		AND to_regclass('hookstride_data.delivery_attempts') IS NOT NULL
		AND to_regclass('hookstride_data.delivery_history_revisions') IS NOT NULL
		AND to_regclass('hookstride_data.history_keys') IS NOT NULL
		AND EXISTS (
			SELECT 1 FROM information_schema.columns
			WHERE table_schema = 'hookstride_data' AND table_name = 'recovery_notices'
				AND column_name = 'event_id'
		)
		AND EXISTS (
			SELECT 1 FROM information_schema.columns
			WHERE table_schema = 'hookstride_data' AND table_name = 'recovery_notices'
				AND column_name = 'terminal_http_status'
		)
		AND to_regclass('hookstride_data.recovery_notice_sequences') IS NOT NULL
		AND to_regprocedure('hookstride_data.accept_single_event(bytea,text,text,bytea,text,jsonb)') IS NOT NULL
		AND EXISTS (
			SELECT 1 FROM information_schema.columns
			WHERE table_schema = 'hookstride_data' AND table_name = 'projects'
				AND column_name = 'config_expires_at'
		)
		AND (
			SELECT count(*) = 2 FROM information_schema.columns
			WHERE table_schema = 'hookstride_data' AND table_name = 'events'
				AND column_name IN ('replayed_from', 'idempotency_key')
		)`).Scan(&schemaReady)
	if err != nil || !schemaReady {
		log.Fatal("data-plane schema is unavailable")
	}
	admissionEnabled := originalCommand == "staging-serve-public-ingress" || os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID") != "" ||
		os.Getenv("HOOKSTRIDE_GO_SHARED_ADMISSION") == "1"
	historyMax, authMax, err := admissionReaderBudget(os.Getenv("HOOKSTRIDE_GO_AUTH_POOL_MAX_CONNS"), admissionEnabled)
	if err != nil {
		log.Fatal(err)
	}
	reader := openPool(startup, dsn, historyMax)
	defer reader.Close()
	// Keep webhook lookups off history connections whenever the split is enabled.
	ingressReader := reader
	if authMax > 0 {
		ingressReader = openPool(startup, dsn, authMax)
		defer ingressReader.Close()
	}
	metrics := openPool(startup, dsn, 2)
	defer metrics.Close()
	// A long exact analytics aggregation never consumes a Basic metrics slot.
	analytics := openPool(startup, dsn, 1)
	defer analytics.Close()

	port := os.Getenv("HOOKSTRIDE_DATA_PLANE_PORT")
	if port == "" {
		port = "8088"
	}
	listen := os.Getenv("HOOKSTRIDE_DATA_PLANE_LISTEN_ADDR")
	if listen == "" {
		listen = "127.0.0.1:" + port
	}
	sources, err := inboundConfig(os.Getenv("HOOKSTRIDE_GO_INBOUND_CONFIG_FILE"), os.Getenv("HOOKSTRIDE_GO_DELIVERY_PROJECT_ID"))
	if err != nil {
		log.Fatal(err)
	}
	pilot := os.Getenv("HOOKSTRIDE_GO_DELIVERY_PROJECT_ID")
	workerProjects := os.Getenv("HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS")
	fleet, err := fleetDeliveryMode(os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID"), pilot, workerProjects)
	if err != nil {
		log.Fatal(err)
	}
	// V2 is the normal public data-plane API. Tenant authorization and
	// database ownership, not a deployment feature flag, gate execution.
	const publicV2 = true
	managedKey := os.Getenv("HOOKSTRIDE_GO_INBOUND_CONFIG_KEY")
	idleSelection := !fleet && os.Getenv("HOOKSTRIDE_GO_ALLOW_IDLE_WORKER") == "1" &&
		pilot == "" && workerProjects == ""
	if idleSelection {
		managedKey = ""
	}
	managedSources, err := configureRuntimeManagedInbound(ingressReader, pilot, managedKey,
		fleet, publicV2, os.Args[1] == "serve-public-ingress", len(sources) > 0)
	if err != nil {
		log.Fatal(err)
	}
	if managedSources != nil && managedSources.commissioned {
		var trustedReady bool
		err = writer.QueryRow(startup, `
			SELECT COALESCE(has_table_privilege(
			    to_regclass('hookstride_data.inbound_reference_bindings')::oid,'SELECT'
			),false)
		`).Scan(&trustedReady)
		managedSources.trustedReferenceReady = err == nil && trustedReady
	}
	if managedSources != nil && len(sources) > 0 {
		log.Fatal("choose either managed inbound configuration or the private pilot file")
	}
	intake := newGroupedIntake(postgresStore{writer})
	var writes ingressStore = intake
	var inbound inboundAcceptor = intake
	var billingRuntime *commissionedBillingRuntime
	var billingSchema bool
	err = writer.QueryRow(startup, `
		SELECT to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL`).Scan(&billingSchema)
	if err != nil {
		log.Fatal("billing schema identity unavailable")
	}
	billingConfig := billingRuntimeConfig{
		routerDSN: os.Getenv("HOOKSTRIDE_BILLING_ROUTER_DATABASE_URL"),
		outboundDSN: os.Getenv("HOOKSTRIDE_BILLING_OUTBOUND_DATABASE_URL"),
		inboundDSN: os.Getenv("HOOKSTRIDE_BILLING_INBOUND_DATABASE_URL"),
		privateListenerDSN: os.Getenv("HOOKSTRIDE_BILLING_PRIVATE_LISTENER_DATABASE_URL"),
		privateWriterDSN: os.Getenv("HOOKSTRIDE_BILLING_PRIVATE_WRITER_DATABASE_URL"),
		target: os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID"),
		manifest: os.Getenv("HOOKSTRIDE_BILLING_RUNTIME_MANIFEST"),
	}
	if billingSchema || billingConfig.routerDSN != "" || billingConfig.outboundDSN != "" ||
		billingConfig.inboundDSN != "" || billingConfig.manifest != "" ||
		billingConfig.privateListenerDSN!="" || billingConfig.privateWriterDSN!="" {
		if !billingSchema || !fleet || idleSelection || len(sources) != 0 ||
			os.Args[1] != "serve-public-ingress" || managedSources == nil || !managedSources.commissioned {
			log.Fatal("versioned billing requires commissioned fleet source authority")
		}
		billingRuntime, err = openCommissionedBillingRuntime(startup, writer, billingConfig)
		if err != nil {
			log.Fatal("versioned billing role commissioning unavailable")
		}
		defer billingRuntime.Close()
		intake = newGroupedIntake(postgresStore{billingRuntime.legacy})
		router := postgresBillingRouteClassifier{db: billingRuntime.router}
		if err := configureMixedBillingManagedSource(managedSources, billingRuntime.inbound, router); err != nil {
			log.Fatal("versioned managed source authority unavailable")
		}
		mixed := mixedBillingIntake{
			ingressStore:     intake,
			legacyInbound:    intake,
			versioned:        eventPlanOutboundStore{postgresStore{db: billingRuntime.outbound}},
			versionedInbound: eventPlanInboundStore{db: billingRuntime.inbound},
			router:           router,
		}
		writes, inbound = mixed, mixed
		go billingRuntime.maintain(ctx)
		var normalHoldWorker bool
		holdErr := billingRuntime.legacy.QueryRow(startup, `
			SELECT to_regprocedure('hookstride_data.versioned_hold_worker_normal_contract()') IS NOT NULL`).Scan(&normalHoldWorker)
		if holdErr != nil {
			log.Print("Versioned hold worker capability unavailable; existing funded delivery continues")
		} else if normalHoldWorker {
			go runCommissionedVersionedHolds(ctx, billingRuntime.legacy,
				os.Getenv("HOOKSTRIDE_BILLING_HOLD_WORKER_DATABASE_URL"),
				billingConfig.target, billingConfig.manifest)
		}
	}
	var admission *projectAdmission
	if admissionEnabled {
		admission = newRuntimeAdmission(postgresStore{ingressReader}, os.Getenv("HOOKSTRIDE_GO_BOUNDED_AUTH_WAIT") == "1")
		if os.Getenv("HOOKSTRIDE_GO_SHARED_ADMISSION") == "1" {
			admission.fair = &fairWriter{capacity: 12, maxWaiting: 32}
			admission.enableBoundedLocalWait()
			if os.Getenv("HOOKSTRIDE_GO_TOKEN_BUCKET") == "1" {
				admission.rateRetryAfter = "1"
			}
			admission.rate = func(ctx context.Context, project string) (bool, error) {
				if os.Getenv("HOOKSTRIDE_GO_TOKEN_BUCKET") == "1" {
					return (postgresStore{writer}).takeProjectToken(ctx, project, 100*time.Millisecond, 60)
				}
				return (postgresStore{writer}).takeProjectRequest(ctx, project, 600)
			}
			if os.Getenv("HOOKSTRIDE_GO_TOKEN_BUCKET") == "1" && os.Getenv("HOOKSTRIDE_GO_GROUPED_RATE") == "1" {
				admission.rate = newGroupedProjectRate(postgresStore{writer}, 100*time.Millisecond, 60).take
			}
		}
	}
	var previewAuthorization func(context.Context, [32]byte, string) error
	if !idleSelection {
		previewAuthorization = (postgresStore{ingressReader}).authorizeDeliveryPreview
	}
	var dashboardReplayAuthorization func(context.Context, [32]byte, dashboardReplayScope, bool) (string, error)
	if fleet && publicV2 && admission != nil {
		dashboardReplayAuthorization = (postgresStore{ingressReader}).resolveDashboardReplayProject
	}
	var polling *pollingLeaseEndpoint
	if originalCommand == "staging-serve-public-ingress" && fleet && !idleSelection {
		runtime := &managedPollingStore{target: os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID")}
		polling = &pollingLeaseEndpoint{store: runtime, check: runtime.ready}
		go runtime.run(ctx, "/run/polling/runtime.url")
	}
	var previews *previewHub
	if originalCommand == "staging-serve-public-ingress" && fleet && !idleSelection {
		previews = &previewHub{}
		go previews.sweep(ctx)
	}
	srv := http.Server{
		Addr: listen,
		Handler: api{previews: previews, sources: sources, managedSources: managedSources, inbound: inbound,
			publicManagedIngress:     os.Args[1] == "serve-public-ingress",
			previewAuthorization:     previewAuthorization,
			scopedKeyCapability:      (postgresStore{ingressReader}).scopedEventKeyCapability,
			scopedProjectCapability:  (postgresStore{ingressReader}).scopedProjectKeyCapability,
			scopedResourceCapability: (postgresStore{ingressReader}).scopedResourceKeyCapability,
			publicProjectAPI:         !idleSelection && fleet,
			publicV2API:              publicV2,
			pollingLease:             polling,
			writes:                   writes, reads: postgresStore{reader}, metrics: newCachedDeliveryMetrics(postgresStore{metrics}),
			admission:                      admission,
			inboundVolumeReader:            postgresStore{metrics},
			sourceStateReader:              postgresStore{metrics},
			destinationHealthReader:        postgresStore{metrics},
			destinationObservabilityReader: postgresStore{metrics},
			throughputReader:               postgresStore{metrics},
			analyticsReader:                postgresStore{analytics},
			recoveryNoticeReader:           postgresStore{metrics},
			dashboardReplayAuthorization:   dashboardReplayAuthorization,
			ready: func(ctx context.Context) error {
				if billingRuntime != nil {
					if err := billingRuntime.ready(); err != nil { return err }
				}
				if err := writer.Ping(ctx); err != nil {
					return err
				}
				return reader.Ping(ctx)
			},
		}.routes(),
		ReadHeaderTimeout: 3 * time.Second,
		ReadTimeout:       8 * time.Second,
		WriteTimeout:      10 * time.Second,
		IdleTimeout:       30 * time.Second,
		MaxHeaderBytes:    16 * 1024,
	}
	// A dedicated unpublished listener uses the SAME admission counters and
	// durable intake writer as public v2 without mounting any management
	// command on the public mux. Missing keys never affect ordinary delivery.
	var studio *http.Server
	if fleet && admission != nil {
		const studioAddr = "0.0.0.0:8092"
		_, publicPort, publicErr := net.SplitHostPort(listen)
		if publicErr != nil || publicPort == "8092" {
			log.Print("private Studio listener requires a distinct port 8092")
		} else if listener, listenErr := net.Listen("tcp", studioAddr); listenErr != nil {
			log.Print("private Studio listener unavailable")
		} else {
			log.Print("private Studio listener ready on port 8092")
			privateAPI:=api{admission:admission,writes:intake}
			var privateStore *privateControlStore
			if billingRuntime!=nil { privateStore=billingRuntime.private }
			privateMux:=privateControlMux(privateAPI,
				privateAPI.managedStudioRoutes(postgresStore{ingressReader}),privateStore)
			studio = &http.Server{
				Handler:           privateMux,
				ReadHeaderTimeout: 2 * time.Second, ReadTimeout: 5 * time.Second,
				WriteTimeout: 7 * time.Second, IdleTimeout: 15 * time.Second, MaxHeaderBytes: 4 * 1024,
			}
			go func() {
				if err := studio.Serve(listener); err != nil && !errors.Is(err, http.ErrServerClosed) {
					log.Print("private Studio listener stopped")
				}
			}()
		}
	}
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		var listeners sync.WaitGroup
		if studio != nil {
			listeners.Go(func() { _ = studio.Shutdown(shutdown) })
		}
		listeners.Go(func() { _ = srv.Shutdown(shutdown) })
		listeners.Wait()
	}()
	log.Print("Go data-plane prototype starting")
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal("data-plane HTTP server failed")
	}
	<-stopped
}

func openPool(ctx context.Context, dsn string, max int32) *pgxpool.Pool {
	return openPoolWithEpoch(ctx, dsn, max, "")
}

func openPoolWithEpoch(ctx context.Context, dsn string, max int32, epoch string) *pgxpool.Pool {
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil {
		log.Fatal("invalid data-plane database configuration")
	}
	return newRuntimePool(ctx, cfg, max, epoch)
}

func newRuntimePool(ctx context.Context, cfg *pgxpool.Config, max int32, epoch string) *pgxpool.Pool {
	cfg.MaxConns = max
	if epoch != "" {
		// Every replacement connection belongs to the same deployment generation.
		cfg.ConnConfig.RuntimeParams["hookstride.delivery_epoch"] = epoch
	}
	// A successful commit must wait for local PostgreSQL WAL flush.
	cfg.ConnConfig.RuntimeParams["synchronous_commit"] = "on"
	if deliveryNotificationsEnabled() {
		cfg.ConnConfig.RuntimeParams["hookstride.delivery_wakeup"] = "on"
	}
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		log.Fatal("could not create the data-plane database pool")
	}
	return pool
}
