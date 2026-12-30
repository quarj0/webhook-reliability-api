package main

import (
	"context"
	"errors"
	"log"
	"net/url"
	"os"
	"strings"
)

func runSyntheticWorker(ctx, startup context.Context, dsn string) {
	target, proxy, err := syntheticDeliveryConfig()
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
		SELECT (
		    SELECT count(*) = 2 FROM pg_attribute
		    WHERE attrelid = to_regclass('hookstride_data.delivery_attempts')
		      AND attname IN ('due_wait_ms', 'failure_type') AND NOT attisdropped
		) AND to_regclass('hookstride_data.destination_delivery') IS NOT NULL
		AND EXISTS (
		    SELECT 1 FROM hookstride_data.destinations d
		    JOIN hookstride_data.projects p ON p.id = d.project_id
		    WHERE d.project_id = $1::uuid AND d.id = $2::uuid AND d.active AND p.active
		)`, target.scope.project, target.scope.destination).Scan(&ready); err != nil || !ready {
		log.Fatal("delivery schema or active synthetic destination is unavailable")
	}

	client := deliveryReceiverClient(proxy, parallelism)
	defer client.CloseIdleConnections()
	log.Print("data-plane synthetic delivery worker started")
	deliveryWorker{store: postgresStore{pool}, target: target, client: client, notify: deliveryNotificationsEnabled()}.run(ctx, parallelism)
}

func syntheticDeliveryConfig() (deliveryTarget, *url.URL, error) {
	target := deliveryTarget{
		scope: destinationScope{
			project:     strings.ToLower(os.Getenv("HOOKSTRIDE_SYNTHETIC_PROJECT_ID")),
			destination: strings.ToLower(os.Getenv("HOOKSTRIDE_SYNTHETIC_DESTINATION_ID")),
		},
		url:    os.Getenv("HOOKSTRIDE_SYNTHETIC_RECEIVER_URL"),
		secret: []byte(os.Getenv("HOOKSTRIDE_SYNTHETIC_SIGNING_SECRET")),
	}
	if !uuidPattern.MatchString(target.scope.project) || !uuidPattern.MatchString(target.scope.destination) {
		return deliveryTarget{}, nil, errors.New("synthetic worker requires a project ID and a destination ID")
	}
	if len(target.secret) == 0 {
		return deliveryTarget{}, nil, errors.New("synthetic worker requires a signing secret")
	}
	if !validReceiverURL(target.url) {
		return deliveryTarget{}, nil, errors.New("synthetic worker requires an HTTPS receiver URL")
	}
	proxy, err := parseDeliveryProxy(os.Getenv("HOOKSTRIDE_SYNTHETIC_EGRESS_PROXY"))
	return target, proxy, err
}

func validReceiverURL(raw string) bool {
	receiver, err := url.Parse(raw)
	return err == nil && receiver.Scheme == "https" && receiver.Hostname() != "" &&
		receiver.User == nil && receiver.Fragment == "" && (receiver.Port() == "" || receiver.Port() == "443")
}

func parseDeliveryProxy(raw string) (*url.URL, error) {
	proxy, err := url.Parse(raw)
	if err != nil || (proxy.Scheme != "https" && proxy.Scheme != "http") || proxy.Hostname() == "" ||
		proxy.User != nil || proxy.Path != "" || proxy.RawQuery != "" || proxy.Fragment != "" || proxy.ForceQuery {
		return nil, errors.New("delivery worker requires an explicit filtering HTTP or HTTPS proxy")
	}
	return proxy, nil
}
