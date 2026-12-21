package main

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/rsa"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"net/http"
	"net/url"
	"sync/atomic"
	"time"
)

const (
	maxMTLSCertificateBytes = 64 * 1024
	maxMTLSPrivateKeyBytes  = 32 * 1024
	maxMTLSCertificateChain = 8
)

var (
	errMTLSCredential = errors.New("invalid delivery client certificate configuration")
	errMTLSScope      = errors.New("invalid delivery client certificate scope")
	errMTLSProxy      = errors.New("client certificate delivery requires the filtering HTTP proxy")
	errMTLSRequest    = errors.New("client certificate delivery request failed")
)

// parseDeliveryClientCertificate validates a bounded, ordered PEM chain and one
// unencrypted private key. Return a fixed error, never the parser's diagnostics
// or customer-provided material. The receiver remains responsible for trusting
// the client's issuer and enforcing client authentication.
func parseDeliveryClientCertificate(certificatePEM, keyPEM []byte, now time.Time) (tls.Certificate, error) {
	if len(certificatePEM) == 0 || len(certificatePEM) > maxMTLSCertificateBytes ||
		len(keyPEM) == 0 || len(keyPEM) > maxMTLSPrivateKeyBytes {
		return tls.Certificate{}, errMTLSCredential
	}
	var chain []*x509.Certificate
	remaining := bytes.TrimSpace(certificatePEM)
	for len(remaining) > 0 {
		if len(chain) == maxMTLSCertificateChain || !bytes.HasPrefix(remaining, []byte("-----BEGIN CERTIFICATE-----")) {
			return tls.Certificate{}, errMTLSCredential
		}
		block, rest := pem.Decode(remaining)
		if block == nil || block.Type != "CERTIFICATE" || len(block.Headers) != 0 ||
			bytes.Count(remaining[:len(remaining)-len(rest)], []byte("-----BEGIN ")) != 1 {
			return tls.Certificate{}, errMTLSCredential
		}
		certificate, err := x509.ParseCertificate(block.Bytes)
		if err != nil || now.Before(certificate.NotBefore) || !now.Before(certificate.NotAfter) {
			return tls.Certificate{}, errMTLSCredential
		}
		if len(chain) > 0 && chain[len(chain)-1].CheckSignatureFrom(certificate) != nil {
			return tls.Certificate{}, errMTLSCredential
		}
		chain = append(chain, certificate)
		remaining = bytes.TrimSpace(rest)
	}
	if len(chain) == 0 {
		return tls.Certificate{}, errMTLSCredential
	}
	leaf := chain[0]
	if leaf.IsCA || (leaf.KeyUsage != 0 && leaf.KeyUsage&x509.KeyUsageDigitalSignature == 0) {
		return tls.Certificate{}, errMTLSCredential
	}
	clientAuth := false
	for _, usage := range leaf.ExtKeyUsage {
		clientAuth = clientAuth || usage == x509.ExtKeyUsageClientAuth
	}
	if !clientAuth {
		return tls.Certificate{}, errMTLSCredential
	}
	switch key := leaf.PublicKey.(type) {
	case *rsa.PublicKey:
		if key.N.BitLen() < 2048 {
			return tls.Certificate{}, errMTLSCredential
		}
	case *ecdsa.PublicKey, ed25519.PublicKey:
	default:
		return tls.Certificate{}, errMTLSCredential
	}

	keyBytes := bytes.TrimSpace(keyPEM)
	keyBlock, rest := pem.Decode(keyBytes)
	if !bytes.HasPrefix(keyBytes, []byte("-----BEGIN ")) || keyBlock == nil || len(keyBlock.Headers) != 0 ||
		len(bytes.TrimSpace(rest)) != 0 || bytes.Count(keyBytes, []byte("-----BEGIN ")) != 1 {
		return tls.Certificate{}, errMTLSCredential
	}
	switch keyBlock.Type {
	case "PRIVATE KEY", "RSA PRIVATE KEY", "EC PRIVATE KEY":
	default:
		return tls.Certificate{}, errMTLSCredential
	}
	pair, err := tls.X509KeyPair(certificatePEM, keyPEM)
	if err != nil {
		return tls.Certificate{}, errMTLSCredential
	}
	pair.Leaf = leaf
	return pair, nil
}

// destinationMTLSClient is intentionally a one-attempt transport foundation,
// not an enabled configuration path. A shared worker client must never gain a
// customer certificate: even same-host destinations can belong to different
// tenants. Future activation must obtain this material from the authenticated,
// encrypted destination configuration (not the inbound payload or URL).
type destinationMTLSClient struct {
	scope     destinationScope
	receiver  string
	host      string
	notBefore time.Time
	notAfter  time.Time
	client    *http.Client
	used      atomic.Bool
}

func newDestinationMTLSClient(scope destinationScope, rawURL string, proxy *url.URL,
	certificatePEM, keyPEM []byte, now time.Time) (*destinationMTLSClient, error) {
	if !uuidPattern.MatchString(scope.project) || !uuidPattern.MatchString(scope.destination) ||
		!validReceiverURL(rawURL) {
		return nil, errMTLSScope
	}
	receiver, _ := url.Parse(rawURL)
	// Go can use the same TLS configuration for an HTTPS proxy and the
	// tunneled receiver. Do not send a customer's identity to the proxy.
	// Require the existing filtering HTTP CONNECT proxy, never direct dial.
	if proxy == nil || proxy.Scheme != "http" {
		return nil, errMTLSProxy
	}
	filteringProxy, err := parseDeliveryProxy(proxy.String())
	if err != nil {
		return nil, errMTLSProxy
	}
	pair, err := parseDeliveryClientCertificate(certificatePEM, keyPEM, now)
	if err != nil {
		return nil, err
	}
	client := deliveryReceiverClient(filteringProxy, 1)
	transport := client.Transport.(*http.Transport)
	transport.DisableKeepAlives = true
	transport.TLSClientConfig = &tls.Config{
		MinVersion:   tls.VersionTLS12,
		Certificates: []tls.Certificate{pair},
		// RootCAs defaults to the system trust store; server hostname and
		// certificate verification remain enabled. Never trust the client CA
		// as a server CA, or add customer-controlled verification callbacks.
	}
	return &destinationMTLSClient{
		scope: scope, receiver: receiver.String(), host: receiver.Host,
		notBefore: pair.Leaf.NotBefore, notAfter: pair.Leaf.NotAfter,
		client: client,
	}, nil
}

// do permits one signed delivery to the exact destination scope and URL. No
// fallback to the shared transport and no redirect following. A caller must
// construct a fresh client for each attempt after checking current entitlement,
// configuration generation and revocation.
func (c *destinationMTLSClient) do(scope destinationScope, req *http.Request) (*http.Response, error) {
	if scope != c.scope || req == nil || req.URL == nil || req.URL.String() != c.receiver ||
		(req.Host != "" && req.Host != c.host) || req.Method != http.MethodPost ||
		req.Header.Get("X-Webhook-Destination") != c.scope.destination ||
		req.Header.Get("X-Webhook-Signature") == "" {
		return nil, errMTLSScope
	}
	now := time.Now()
	if now.Before(c.notBefore) || !now.Before(c.notAfter) {
		return nil, errMTLSCredential
	}
	if !c.used.CompareAndSwap(false, true) {
		return nil, errMTLSScope
	}
	response, err := c.client.Do(req)
	if err == nil {
		return response, nil
	}
	// Preserve the existing proxy classifications without exposing URL paths,
	// certificate names, TLS errors, or any customer-provided diagnostics.
	for _, known := range []error{errProxyUnavailable, errProxyTunnel, errProxyPolicy} {
		if errors.Is(err, known) {
			return nil, known
		}
	}
	return nil, errMTLSRequest
}

func (c *destinationMTLSClient) closeIdleConnections() {
	c.client.CloseIdleConnections()
}
