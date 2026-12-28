package main

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"
)

func runDestinationProbeServer() {
	proxy, err := parseDeliveryProxy(os.Getenv("HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY"))
	if err != nil {
		log.Fatal(err)
	}
	project := strings.ToLower(os.Getenv("HOOKSTRIDE_GO_DELIVERY_PROJECT_ID"))
	token := os.Getenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN")
	serviceToken := os.Getenv("HOOKSTRIDE_GO_DESTINATION_PROBE_SERVICE_TOKEN")
	client, err := destinationProbeClient(proxy)
	if err != nil {
		log.Fatal(err)
	}
	server := http.Server{
		Addr: ":8088", Handler: destinationProbeRoutes(project, token, serviceToken, client),
		ReadHeaderTimeout: 2 * time.Second, ReadTimeout: 3 * time.Second,
		WriteTimeout: 6 * time.Second, IdleTimeout: 15 * time.Second, MaxHeaderBytes: 8 * 1024,
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	stopped := make(chan error, 1)
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		if err := server.Shutdown(shutdown); err != nil {
			_ = server.Close()
			stopped <- err
			return
		}
		stopped <- nil
	}()
	log.Print("Go destination probe shutdown handler installed")
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal("Go destination probe server failed")
	}
	stop()
	if err := <-stopped; err != nil {
		log.Fatal("Go destination probe did not drain within shutdown deadline")
	}
}

// The probe accepts customer-controlled HTTPS destinations. In addition to
// the filtering proxy policy, constrain every transport dial to the configured
// proxy itself so a transport configuration mistake cannot enable direct egress.
func destinationProbeClient(proxy *url.URL) (*http.Client, error) {
	if proxy == nil {
		return nil, errProxyUnavailable
	}
	// Validate the trusted proxy configuration again and retain our own
	// parsed copy so modifying a caller-owned URL cannot change the transport.
	configured, err := parseDeliveryProxy(proxy.String())
	if err != nil {
		return nil, errProxyUnavailable
	}
	proxy = configured
	port := proxy.Port()
	if port == "" {
		switch proxy.Scheme {
		case "http":
			port = "80"
		case "https":
			port = "443"
		default:
			return nil, errProxyUnavailable
		}
	}
	if proxy.Hostname() == "" || (proxy.Scheme != "http" && proxy.Scheme != "https") {
		return nil, errProxyUnavailable
	}
	address := net.JoinHostPort(proxy.Hostname(), port)
	client := syntheticReceiverClient(proxy)
	transport := client.Transport.(*http.Transport)
	dial := transport.DialContext
	transport.DialContext = func(ctx context.Context, network, target string) (net.Conn, error) {
		if target != address {
			return nil, errProxyPolicy
		}
		return dial(ctx, network, target)
	}
	client.Timeout = 3 * time.Second
	return client, nil
}

func destinationProbeRoutes(project, token, serviceToken string, client *http.Client) http.Handler {
	ready := uuidPattern.MatchString(project) && strings.HasPrefix(token, "whdr_") &&
		len(token) == len("whdr_")+64
	digest := sha256.Sum256([]byte(token + "\x00" + project))
	mux := http.NewServeMux()
	slots := make(chan struct{}, 4)
	pilot := bounded(slots,
		func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("X-Hookstride-Data-Plane", "go")
			if !ready {
				writeError(w, http.StatusServiceUnavailable, "destination check is unavailable")
				return
			}
			key, ok := dashboardHistoryKeyDigest(r)
			if !ok || subtle.ConstantTimeCompare(key[:], digest[:]) != 1 {
				writeError(w, http.StatusUnauthorized, "invalid project credential")
				return
			}
			probeDestination(w, r, client)
		})
	mux.HandleFunc("POST /api/v1/destination-probes/{$}", pilot)
	mux.HandleFunc("POST "+privateDestinationToolsV2Base+"reachability/{$}", privateDestinationToolsV2(pilot))
	if validDestinationProbeServiceToken(serviceToken) {
		expected := sha256.Sum256([]byte(serviceToken))
		delegated := bounded(slots,
			func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("X-Hookstride-Data-Plane", "go")
				auth := r.Header.Values("Authorization")
				scope := r.Header.Values("X-Hookstride-Project")
				if len(auth) != 1 || len(scope) != 1 || scope[0] != strings.ToLower(scope[0]) {
					writeError(w, http.StatusUnauthorized, "invalid probe service credential")
					return
				}
				scheme, token, ok := strings.Cut(auth[0], " ")
				given := sha256.Sum256([]byte(token))
				if !ok || !strings.EqualFold(scheme, "Bearer") ||
					!uuidPattern.MatchString(scope[0]) ||
					subtle.ConstantTimeCompare(given[:], expected[:]) != 1 {
					writeError(w, http.StatusUnauthorized, "invalid probe service credential")
					return
				}
				probeDestination(w, r, client)
			})
		mux.HandleFunc("POST /api/v1/destination-probes/delegated/{$}", delegated)
		mux.HandleFunc("POST "+privateDestinationToolsV2Base+"reachability/delegated/{$}", privateDestinationToolsV2(delegated))
	}
	return mux
}

// Health is local-only and tests the delegated authorization route, not a
// customer URL. Missing/invalid service-token configuration must fail readiness.
func checkDestinationProbeHealth() error {
	client := &http.Client{
		Transport: &http.Transport{Proxy: nil},
		Timeout:   3 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
	defer client.CloseIdleConnections()
	return checkDelegatedProbeRoute(client, "http://127.0.0.1:8088")
}

func checkDelegatedProbeRoute(client *http.Client, origin string) error {
	request, err := http.NewRequest(http.MethodPost, origin+privateDestinationToolsV2Base+"reachability/delegated/", nil)
	if err != nil {
		return errors.New("invalid local probe health request")
	}
	response, err := client.Do(request)
	if err != nil {
		return errors.New("local delegated probe route unavailable")
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusUnauthorized ||
		response.Header.Get("X-Hookstride-Data-Plane") != "go" || response.Header.Get(privateDestinationToolsV2Marker) != "1" {
		return errors.New("local delegated probe route not ready")
	}
	return nil
}

func validDestinationProbeServiceToken(token string) bool {
	const prefix = "whprobe_"
	if !strings.HasPrefix(token, prefix) || len(token) != len(prefix)+64 {
		return false
	}
	raw := token[len(prefix):]
	if raw != strings.ToLower(raw) {
		return false
	}
	_, err := hex.DecodeString(raw)
	return err == nil
}

// Mirror the filtering proxy's special-use literal exclusions locally. The
// proxy remains the authority for resolved DNS addresses at connection time;
// do not resolve customer hostnames here and then dial a potentially rebound one.
var probeBlockedPrefixes = []netip.Prefix{
	netip.MustParsePrefix("0.0.0.0/8"), netip.MustParsePrefix("10.0.0.0/8"),
	netip.MustParsePrefix("100.64.0.0/10"), netip.MustParsePrefix("127.0.0.0/8"),
	netip.MustParsePrefix("169.254.0.0/16"), netip.MustParsePrefix("172.16.0.0/12"),
	netip.MustParsePrefix("192.0.0.0/24"), netip.MustParsePrefix("192.0.2.0/24"),
	netip.MustParsePrefix("192.88.99.0/24"), netip.MustParsePrefix("192.168.0.0/16"),
	netip.MustParsePrefix("198.18.0.0/15"), netip.MustParsePrefix("198.51.100.0/24"),
	netip.MustParsePrefix("203.0.113.0/24"), netip.MustParsePrefix("224.0.0.0/4"),
	netip.MustParsePrefix("240.0.0.0/4"), netip.MustParsePrefix("64:ff9b::/96"),
	netip.MustParsePrefix("100::/64"), netip.MustParsePrefix("2001:db8::/32"),
	netip.MustParsePrefix("fc00::/7"), netip.MustParsePrefix("fe80::/10"),
	netip.MustParsePrefix("ff00::/8"),
}

func publicProbeAddress(addr netip.Addr) bool {
	addr = addr.Unmap()
	if !addr.IsGlobalUnicast() || addr.IsPrivate() {
		return false
	}
	for _, prefix := range probeBlockedPrefixes {
		if prefix.Contains(addr) {
			return false
		}
	}
	return true
}

// Probe targets are customer-controlled by design. Reject nonpublic literals
// and local names here; the mandatory filtering proxy enforces policy on
// resolved addresses at CONNECT time, including DNS rebinding, without redirects.
func validProbeReceiverURL(raw string) bool {
	if !validReceiverURL(raw) {
		return false
	}
	target, err := url.Parse(raw)
	if err != nil {
		return false
	}
	host := strings.TrimSuffix(strings.ToLower(target.Hostname()), ".")
	if host == "" || strings.Contains(host, "%") {
		return false
	}
	if addr, err := netip.ParseAddr(host); err == nil {
		return publicProbeAddress(addr)
	}
	for _, suffix := range []string{"localhost", "local", "internal", "home.arpa", "test", "invalid"} {
		if host == suffix || strings.HasSuffix(host, "."+suffix) {
			return false
		}
	}
	return strings.Contains(host, ".")
}

func probeDestination(w http.ResponseWriter, r *http.Request, client *http.Client) {
	var input struct {
		URL string `json:"url"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096))
	var trailing json.RawMessage
	if decoder.Decode(&input) != nil || decoder.Decode(&trailing) != io.EOF ||
		len(input.URL) > 500 || !validProbeReceiverURL(input.URL) {
		writeError(w, http.StatusBadRequest, "enter an HTTPS destination URL on port 443")
		return
	}
	head, err := http.NewRequestWithContext(r.Context(), http.MethodHead, input.URL, nil)
	if err != nil {
		writeError(w, http.StatusBadRequest, "invalid destination URL")
		return
	}
	head.Header.Set("User-Agent", "Hookstride-Destination-Check")
	response, err := client.Do(head)
	if err != nil {
		if errors.Is(err, errProxyUnavailable) || errors.Is(err, errProxyTunnel) {
			writeError(w, http.StatusServiceUnavailable, "destination check is temporarily unavailable")
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"reachable": false})
		return
	}
	defer response.Body.Close()
	code := response.StatusCode
	// A receiver can be POST-only or require delivery authentication.
	reachable := (code >= 200 && code < 300) || code == 401 || code == 403 || code == 405
	writeJSON(w, http.StatusOK, map[string]any{"reachable": reachable, "status": code})
}
