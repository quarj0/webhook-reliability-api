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

func deliveryTransportDefaults(parallelism int) *http.Transport {
	return &http.Transport{
		OnProxyConnectResponse: func(_ context.Context, _ *url.URL, _ *http.Request, response *http.Response) error {
			switch response.StatusCode {
			case http.StatusOK:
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
	}
}

func receiverHTTPClient(transport *http.Transport) *http.Client {
	return &http.Client{
		Transport:     transport,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		Timeout:       deliveryHTTPTimeout,
	}
}

func deliveryReceiverClient(proxy *url.URL, parallelism int) *http.Client {
	transport := deliveryTransportDefaults(parallelism)
	// A missing, invalid or changed configuration cannot become direct
	// egress. Every production and synthetic worker uses this mandatory path.
	transport.Proxy = func(*http.Request) (*url.URL, error) { return nil, errProxyUnavailable }
	transport.DialContext = func(context.Context, string, string) (net.Conn, error) {
		return nil, errProxyUnavailable
	}
	if proxy == nil {
		return receiverHTTPClient(transport)
	}
	// Re-parse into a private copy. A caller/environment/redirect cannot
	// change the filtering proxy or cause a destination DNS/direct dial.
	fixed, err := parseDeliveryProxy(proxy.String())
	if err != nil {
		return receiverHTTPClient(transport)
	}
	port := fixed.Port()
	if port == "" {
		if fixed.Scheme == "https" {
			port = "443"
		} else {
			port = "80"
		}
	}
	address := net.JoinHostPort(fixed.Hostname(), port)
	transport.Proxy = func(*http.Request) (*url.URL, error) {
		copy := *fixed
		return &copy, nil
	}
	dialer := &net.Dialer{Timeout: 2 * time.Second}
	transport.DialContext = func(ctx context.Context, network, target string) (net.Conn, error) {
		if target != address {
			return nil, errProxyPolicy
		}
		conn, err := dialer.DialContext(ctx, network, target)
		if err != nil {
			return nil, errProxyUnavailable
		}
		return conn, nil
	}
	return receiverHTTPClient(transport)
}
