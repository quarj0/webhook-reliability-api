package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"time"

	"github.com/jackc/pgx/v5"
)

type braintreeSandboxReceiver struct {
	client     *braintreePrivateClient
	relayToken string
	bindPath   string
	lookup     func(context.Context, braintreeSandboxScope) (inboundSource, bool, error)
	accept     inboundAcceptor
}

func readBraintreeToken(getenv func(string) string, name string) string {
	value, path := getenv(name), getenv(name+"_FILE")
	if path == "" {
		return value
	}
	if value != "" || !filepath.IsAbs(path) {
		return ""
	}
	entry, err := os.Lstat(path)
	if err != nil || !entry.Mode().IsRegular() || entry.Size() > 128 {
		return ""
	}
	file, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Size() > 128 {
		return ""
	}
	raw, err := io.ReadAll(io.LimitReader(file, 129))
	if err != nil || len(raw) > 128 {
		return ""
	}
	return string(bytes.TrimSpace(raw))
}

func configureBraintreeSandboxReceiver(
	getenv func(string) string, staging bool, managed *managedInboundSources, accept inboundAcceptor,
) (*braintreeSandboxReceiver, error) {
	mode := getenv("HOOKSTRIDE_BRAINTREE_PRIVATE_MODE")
	if mode == "" {
		return nil, nil
	}
	if mode != "sandbox-only" || !staging || managed == nil || !managed.commissioned || accept == nil {
		return nil, errSandboxVerificationUnavailable
	}
	token := readBraintreeToken(getenv, "HOOKSTRIDE_BRAINTREE_PRIVATE_TOKEN")
	relayToken := readBraintreeToken(getenv, "HOOKSTRIDE_BRAINTREE_RELAY_TOKEN")
	verifierSocket := getenv("HOOKSTRIDE_BRAINTREE_PRIVATE_SOCKET")
	relaySocket := getenv("HOOKSTRIDE_BRAINTREE_RELAY_SOCKET")
	if !sandboxVerifierToken.MatchString(relayToken) || relayToken == token ||
		!filepath.IsAbs(relaySocket) || filepath.Clean(relaySocket) != relaySocket || relaySocket == verifierSocket {
		return nil, errSandboxVerificationUnavailable
	}
	scope := braintreeSandboxScope{
		workspace:  getenv("HOOKSTRIDE_BRAINTREE_WORKSPACE_ID"),
		project:    getenv("HOOKSTRIDE_BRAINTREE_PROJECT_ID"),
		source:     getenv("HOOKSTRIDE_BRAINTREE_SOURCE_ID"),
		activation: getenv("HOOKSTRIDE_BRAINTREE_ACTIVATION_ID"),
	}
	client, err := newBraintreePrivateClient(verifierSocket, token, scope)
	if err != nil {
		return nil, err
	}
	return &braintreeSandboxReceiver{
		client: client, relayToken: relayToken, bindPath: relaySocket,
		lookup: managed.getBraintreeSandbox, accept: accept,
	}, nil
}

func (a *braintreeSandboxReceiver) listen() (*net.UnixListener, error) {
	parent, err := os.Stat(filepath.Dir(a.bindPath))
	if err != nil || !parent.IsDir() || parent.Mode().Perm()&0o007 != 0 {
		return nil, errSandboxVerificationUnavailable
	}
	listener, err := net.ListenUnix("unix", &net.UnixAddr{Name: a.bindPath, Net: "unix"})
	if err != nil {
		return nil, errSandboxVerificationUnavailable
	}
	if err := os.Chmod(a.bindPath, 0o660); err != nil {
		_ = listener.Close()
		return nil, errSandboxVerificationUnavailable
	}
	return listener, nil
}

func (a *braintreeSandboxReceiver) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /braintree/sandbox/{$}", bounded(make(chan struct{}, 4), a.receive))
	return mux
}

func (a *braintreeSandboxReceiver) serve(ctx context.Context, listener *net.UnixListener) {
	server := &http.Server{
		Handler: a.handler(), ReadHeaderTimeout: time.Second, ReadTimeout: 3 * time.Second,
		WriteTimeout: 7 * time.Second, IdleTimeout: time.Second, MaxHeaderBytes: 4096,
	}
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = server.Shutdown(shutdown)
	}()
	_ = server.Serve(listener)
}

func (a *braintreeSandboxReceiver) receive(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	token := r.Header.Values("Authorization")
	if r.URL.RawQuery != "" || len(token) != 1 ||
		subtle.ConstantTimeCompare([]byte(token[0]), []byte("Bearer "+a.relayToken)) != 1 {
		http.NotFound(w, r)
		return
	}
	media, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || media != "application/x-www-form-urlencoded" ||
		len(r.Header.Values("Content-Type")) != 1 || r.Header.Get("Content-Encoding") != "" {
		writeError(w, http.StatusUnsupportedMediaType, "unsupported content type")
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxPayload))
	if err != nil {
		var size *http.MaxBytesError
		if errors.As(err, &size) {
			writeError(w, http.StatusRequestEntityTooLarge, "payload too large")
		} else {
			writeError(w, http.StatusBadRequest, "invalid request body")
		}
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	scope := a.client.scope
	source, ok, err := a.lookup(ctx, scope)
	if err != nil {
		writeError(w, http.StatusServiceUnavailable, "sandbox source unavailable")
		return
	}
	if !ok || source.braintreeScope() != scope || source.Provider != "braintree" ||
		len(source.snapshot) == 0 || len(source.Routes) == 0 {
		http.NotFound(w, r)
		return
	}
	verified, err := a.client.call(ctx, scope, false, body)
	if err != nil {
		if errors.Is(err, errSandboxVerificationRejected) {
			writeError(w, http.StatusUnauthorized, "webhook signature rejected")
		} else {
			writeError(w, http.StatusServiceUnavailable, "sandbox verification unavailable")
		}
		return
	}
	// This private rehearsal is for the sandbox Control Panel Check only.
	// Enforce the kind returned by the authenticated vendor SDK, not a field
	// from untrusted input or an intermediary.
	if verified.Kind != "check" {
		writeError(w, http.StatusBadRequest, "not a sandbox Check notification")
		return
	}
	msg, err := braintreeSandboxMessage(source, body, verified)
	if err != nil || len(msg.Destinations) != 1 {
		writeError(w, http.StatusBadRequest, "invalid sandbox notification")
		return
	}
	result, err := a.accept.acceptInbound(ctx, source, msg)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func braintreeSandboxMessage(source inboundSource, form []byte, verified braintreeVerifiedNotification) (inboundMessage, error) {
	var msg inboundMessage
	values, err := parseFormData(form)
	if err != nil || len(values) != 2 {
		return msg, errSandboxVerificationRejected
	}
	kind, data, err := parseBraintreePayload(values)
	var payload string
	if err != nil || kind != verified.Kind || json.Unmarshal(data["payload"], &payload) != nil {
		return msg, errSandboxVerificationRejected
	}
	fingerprint := sha256.Sum256([]byte(payload))
	if hex.EncodeToString(fingerprint[:]) != verified.ReceiptKey {
		return msg, errSandboxVerificationRejected
	}
	// XML bytes, not the provider's signature/form field order, identify a retry.
	msg.Key, msg.Type, msg.Fingerprint = verified.ReceiptKey, verified.Kind, fingerprint
	msg.Body, err = json.Marshal(data)
	if err != nil || len(msg.Body) > maxPayload {
		return inboundMessage{}, errSandboxVerificationRejected
	}
	return routeInboundMessage(source, msg, data)
}

type braintreeSandboxSnapshot struct {
	inboundSource
	Workspace  string `json:"braintree_workspace"`
	Activation string `json:"braintree_activation"`
}

func (s *managedInboundSources) getBraintreeSandbox(ctx context.Context, scope braintreeSandboxScope) (inboundSource, bool, error) {
	var src inboundSource
	if s == nil || !s.commissioned || !scope.valid() {
		return src, false, nil
	}
	var snapshot []byte
	err := s.db.QueryRow(ctx, `
		SELECT c.config FROM hookstride_data.inbound_source_configs c
		JOIN hookstride_data.projects p ON p.id = c.project_id
		JOIN hookstride_data.managed_inbound_authority a ON a.project_id = p.id
		JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
		WHERE c.id = $1 AND p.id = $2 AND a.activation_id = $3 AND b.workspace_id = $4
		  AND p.active AND p.environment = 'production' AND a.prepared_allocation_id IS NULL
		  AND c.expires_at > statement_timestamp()
		  AND p.config_expires_at > statement_timestamp()
		  AND a.expires_at > statement_timestamp()`,
		scope.source, scope.project, scope.activation, scope.workspace,
	).Scan(&snapshot)
	if errors.Is(err, pgx.ErrNoRows) {
		return src, false, nil
	}
	if err != nil {
		return src, false, err
	}
	invalid := errSandboxVerificationUnavailable
	nonceSize := s.cipher.NonceSize()
	if len(snapshot) < nonceSize+s.cipher.Overhead() {
		return src, false, invalid
	}
	aad := []byte("hookstride:go-inbound:v1:" + scope.project + ":" + scope.source)
	plain, err := s.cipher.Open(nil, snapshot[:nonceSize], snapshot[nonceSize:], aad)
	if err != nil {
		return src, false, invalid
	}
	var sealed braintreeSandboxSnapshot
	decoder := json.NewDecoder(bytes.NewReader(plain))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&sealed) != nil || decoder.Decode(new(any)) != io.EOF ||
		sealed.Workspace != scope.workspace || sealed.Activation != scope.activation {
		return inboundSource{}, false, invalid
	}
	src = sealed.inboundSource
	if src.ID != scope.source || src.Project != scope.project ||
		src.Provider != "braintree" || src.Secret != "" ||
		len(src.Routes) == 0 || !validInboundTransforms(src) {
		return inboundSource{}, false, invalid
	}
	for _, route := range src.Routes {
		if !routePattern.MatchString(route.Pattern) || !uuidPattern.MatchString(route.Destination) ||
			route.Reference != "" || !route.validConditions() {
			return inboundSource{}, false, invalid
		}
	}
	src.snapshot, src.activation, src.workspace = snapshot, scope.activation, scope.workspace
	return src, true, nil
}

func (s inboundSource) braintreeScope() braintreeSandboxScope {
	return braintreeSandboxScope{workspace: s.workspace, project: s.Project, source: s.ID, activation: s.activation}
}
