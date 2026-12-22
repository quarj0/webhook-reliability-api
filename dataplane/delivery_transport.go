package main

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/url"
	"time"
)

var (
	errProxyUnavailable = errors.New("delivery proxy unavailable")
	errProxyTunnel      = errors.New("delivery proxy tunnel could not be established")
	errProxyPolicy      = errors.New("delivery blocked by network policy")
)

func syntheticReceiverClient(proxy *url.URL) *http.Client {
	return deliveryReceiverClient(proxy, deliveryParallelism)
}

func deliveryReceiverClient(proxy *url.URL, parallelism int) *http.Client {
	dialer := &net.Dialer{Timeout: 2 * time.Second}
	return &http.Client{
		Transport: &http.Transport{
			// An explicit proxy prevents environment-based bypasses and direct fallback.
			Proxy: func(req *http.Request) (*url.URL, error) {
				requestDeliveryTrace(req.Context()).selectPath(proxy)
				return proxy, nil
			},
			DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
				conn, err := dialer.DialContext(ctx, network, address)
				if err != nil && proxy != nil {
					return nil, errProxyUnavailable
				}
				return conn, err
			},
			OnProxyConnectResponse: func(ctx context.Context, _ *url.URL, _ *http.Request, response *http.Response) error {
				switch response.StatusCode {
				case http.StatusOK:
					requestDeliveryTrace(ctx).establishTunnel()
					return nil
				case http.StatusForbidden:
					return errProxyPolicy
				default:
					return errProxyTunnel
				}
			},
			ForceAttemptHTTP2:      true,
			TLSHandshakeTimeout:    3 * time.Second,
			MaxResponseHeaderBytes: 16 * 1024,
			MaxIdleConns:           max(16, min(128, parallelism*4)),
			MaxIdleConnsPerHost:    parallelism,
			MaxConnsPerHost:        parallelism,
			IdleConnTimeout:        30 * time.Second,
			DisableCompression:     true,
		},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		Timeout:       deliveryHTTPTimeout,
	}
}
