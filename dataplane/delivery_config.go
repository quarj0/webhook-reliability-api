package main

import (
	"context"
	"errors"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"
)

func runSyntheticWorker(ctx, startup context.Context, dsn string) {
	target, proxy, err := syntheticDeliveryConfig()
	if err != nil {
		log.Fatal(err)
	}
	pool := openPool(startup, dsn, deliveryParallelism)
	defer pool.Close()
	var ready bool
	if err := pool.QueryRow(startup, `
		SELECT to_regclass('hookstride_data.delivery_attempts') IS NOT NULL
		AND EXISTS (
		    SELECT 1 FROM hookstride_data.destinations d
		    JOIN hookstride_data.projects p ON p.id = d.project_id
		    WHERE d.project_id = $1::uuid AND d.id = $2::uuid AND d.active AND p.active
		)`, target.scope.project, target.scope.destination).Scan(&ready); err != nil || !ready {
		log.Fatal("delivery schema or active synthetic destination is unavailable")
	}

	client := syntheticReceiverClient(proxy)
	defer client.CloseIdleConnections()
	log.Print("data-plane synthetic delivery worker started")
	deliveryWorker{postgresStore{pool}, target, client}.run(ctx, deliveryParallelism)
}

func syntheticReceiverClient(proxy *url.URL) *http.Client {
	return &http.Client{
		Transport: &http.Transport{
			// Use only the explicitly configured egress proxy. Do not use the
			// environment's NO_PROXY settings or a direct fallback.
			Proxy:                  http.ProxyURL(proxy),
			DialContext:            (&net.Dialer{Timeout: 2 * time.Second}).DialContext,
			ForceAttemptHTTP2:      true,
			TLSHandshakeTimeout:    3 * time.Second,
			MaxResponseHeaderBytes: 16 * 1024,
			MaxIdleConnsPerHost:    deliveryParallelism,
			MaxConnsPerHost:        deliveryParallelism,
			IdleConnTimeout:        30 * time.Second,
			DisableCompression:     true,
		},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		Timeout:       deliveryHTTPTimeout,
	}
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
	receiver, err := url.Parse(target.url)
	if err != nil || receiver.Scheme != "https" || receiver.Hostname() == "" ||
		receiver.User != nil || receiver.Fragment != "" || (receiver.Port() != "" && receiver.Port() != "443") {
		return deliveryTarget{}, nil, errors.New("synthetic worker requires an HTTPS receiver URL")
	}
	proxy, err := url.Parse(os.Getenv("HOOKSTRIDE_SYNTHETIC_EGRESS_PROXY"))
	if err != nil || (proxy.Scheme != "https" && proxy.Scheme != "http") || proxy.Hostname() == "" ||
		proxy.User != nil || proxy.Path != "" || proxy.RawQuery != "" || proxy.Fragment != "" || proxy.ForceQuery {
		return deliveryTarget{}, nil, errors.New("synthetic worker requires an explicit filtering HTTP or HTTPS proxy")
	}
	return target, proxy, nil
}
