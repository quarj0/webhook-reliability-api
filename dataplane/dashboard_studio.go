package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	dashboardStudioContract      = "hookstride.dashboard-studio.v1"
	dashboardStudioPrefix        = "/internal/v2/dashboard/studio/"
	dashboardStudioSignature     = "X-Hookstride-Studio-Signature"
	dashboardStudioKeyID         = "X-Hookstride-Studio-Key-Id"
	dashboardStudioReceiptPrefix = "test-studio:"
	dashboardQuickReceiptPrefix  = "destination-test:"
	dashboardQuickEventType      = "webhook.test"
	dashboardQuickPayload        = `{"source":"destination_setup"}`
)

var studioKeyIDPattern = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,39}$`)
var studioTypePattern = regexp.MustCompile(`^[ -~]{1,160}$`)

type dashboardStudioScope struct {
	Project     string `json:"project"`
	Workspace   string `json:"workspace"`
	Destination string `json:"destination"`
	Handoff     string `json:"handoff"`
	Generation  int64  `json:"generation"`
	Expires     int64  `json:"expires_at"`
}

type dashboardStudioCommand struct {
	dashboardStudioScope
	Contract      string `json:"contract"`
	Action        string `json:"action"`
	Issued        int64  `json:"issued_at"`
	RequestID     string `json:"request_id,omitempty"`
	EventType     string `json:"event_type,omitempty"`
	PayloadJSON   string `json:"payload_json,omitempty"`
	PayloadDigest string `json:"payload_sha256,omitempty"`
}

// Some dotenv transports strip the JSON quotes from a single ID/key pair.
// Keep the same explicit ID and canonical public key checks for every format.
var studioCompactKey = regexp.MustCompile(`^([a-z0-9][a-z0-9-]{0,39})[[:space:]]*:[[:space:]]*([A-Za-z0-9_-]{43})$`)

func studioVerificationKeys(raw string) (map[string]ed25519.PublicKey, error) {
	if len(raw) == 0 || len(raw) > 1024 {
		return nil, errors.New("private Studio verification requires a current key set")
	}
	raw = strings.TrimSpace(raw)
	if len(raw) >= 2 && raw[0] == '\'' && raw[len(raw)-1] == '\'' {
		raw = strings.TrimSpace(raw[1 : len(raw)-1])
	}
	var wrapped string
	if strings.HasPrefix(raw, `"`) && json.Unmarshal([]byte(raw), &wrapped) == nil {
		raw = strings.TrimSpace(wrapped)
	}
	// A literal backslash before each JSON quote can survive env-file expansion.
	if strings.HasPrefix(raw, `{\"`) {
		raw = strings.ReplaceAll(raw, `\"`, `"`)
	}
	var entries map[string]string
	if err := json.Unmarshal([]byte(raw), &entries); err != nil {
		if strings.HasPrefix(raw, "{") && strings.HasSuffix(raw, "}") {
			raw = strings.TrimSpace(raw[1 : len(raw)-1])
		}
		pair := studioCompactKey.FindStringSubmatch(raw)
		if pair == nil {
			return nil, errors.New("expected Studio verification map or id:public-key")
		}
		entries = map[string]string{pair[1]: pair[2]}
	}
	if len(entries) == 0 || len(entries) > 4 {
		return nil, errors.New("expected one to four Studio verification keys")
	}
	keys := make(map[string]ed25519.PublicKey, len(entries))
	for id, encoded := range entries {
		key, err := base64.RawURLEncoding.Strict().DecodeString(encoded)
		if !studioKeyIDPattern.MatchString(id) || err != nil || len(key) != ed25519.PublicKeySize ||
			base64.RawURLEncoding.EncodeToString(key) != encoded {
			return nil, errors.New("invalid private Studio verification key")
		}
		keys[id] = ed25519.PublicKey(key)
	}
	return keys, nil
}

func readDashboardStudioCommand(w http.ResponseWriter, r *http.Request, keys map[string]ed25519.PublicKey, action string, now time.Time) (dashboardStudioCommand, bool) {
	var command dashboardStudioCommand
	ids, signatures := r.Header.Values(dashboardStudioKeyID), r.Header.Values(dashboardStudioSignature)
	if len(ids) != 1 || len(signatures) != 1 || len(keys[ids[0]]) != ed25519.PublicKeySize || len(signatures[0]) != 86 {
		writeStoreError(w, errAuthorization)
		return command, false
	}
	signature, err := base64.RawURLEncoding.Strict().DecodeString(signatures[0])
	if err != nil || len(signature) != ed25519.SignatureSize || base64.RawURLEncoding.EncodeToString(signature) != signatures[0] {
		writeStoreError(w, errAuthorization)
		return command, false
	}
	// The Django command includes an exact JSON string whose escapes can be
	// larger than the original webhook bytes. Both forms are separately bounded.
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 6*maxPayload+4096))
	if err != nil {
		writeError(w, http.StatusRequestEntityTooLarge, "invalid private Studio command size")
		return command, false
	}
	if !ed25519.Verify(keys[ids[0]], body, signature) {
		writeStoreError(w, errAuthorization)
		return command, false
	}
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.DisallowUnknownFields()
	if err := decodeOne(decoder, &command); err != nil || command.Contract != dashboardStudioContract ||
		command.Action != action || command.Issued < now.Unix()-30 || command.Issued > now.Unix()+3 ||
		command.Expires <= now.Unix() || command.Expires <= command.Issued || command.Expires > command.Issued+30 {
		writeStoreError(w, errAuthorization)
		return command, false
	}
	for _, id := range []string{command.Workspace, command.Project, command.Destination, command.Handoff} {
		if !uuidPattern.MatchString(id) || id != strings.ToLower(id) {
			writeStoreError(w, errAuthorization)
			return command, false
		}
	}
	if action == "capability" {
		if command.Generation != 0 || command.RequestID != "" || command.EventType != "" || command.PayloadJSON != "" || command.PayloadDigest != "" {
			writeStoreError(w, errAuthorization)
			return command, false
		}
		return command, true
	}
	if action == "quick" && (command.EventType != dashboardQuickEventType || command.PayloadJSON != dashboardQuickPayload) {
		writeStoreError(w, errAuthorization)
		return command, false
	}
	digest := sha256.Sum256([]byte(command.PayloadJSON))
	if command.Generation < 1 || !uuidPattern.MatchString(command.RequestID) || command.RequestID != strings.ToLower(command.RequestID) ||
		!studioTypePattern.MatchString(command.EventType) || strings.TrimSpace(command.EventType) == "" ||
		len(command.PayloadJSON) > maxPayload || !json.Valid([]byte(command.PayloadJSON)) ||
		hex.EncodeToString(digest[:]) != command.PayloadDigest {
		writeStoreError(w, errAuthorization)
		return command, false
	}
	return command, true
}

// The fleet's existing configuration publisher and grant authority establish
// every conjunct. A signed Django message alone never authorizes admission.
const dashboardStudioScopeSQL = `
	SELECT p.id::text,p.monthly_limit,p.config_generation
	FROM hookstride_data.projects p
	JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
	JOIN hookstride_data.workspace_intake_grants g ON
	  (g.workspace_id,g.allocation_id,g.allocation_epoch)=(b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
	JOIN hookstride_data.workspace_intake_grant_projects gp ON
	  (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
	JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(p.id,$3::uuid)
	WHERE p.id=$1::uuid AND b.workspace_id=$2::uuid
	  AND p.delivery_authority_handoff_epoch=$4::uuid
	  AND p.active AND p.environment='production' AND d.active AND d.transport='http'
	  AND p.delivery_authority_epoch>0 AND p.delivery_authority_login IS NOT NULL
	  AND p.config_generation>0 AND ($5::bigint=0 OR p.config_generation=$5::bigint)
	  AND p.config_expires_at>clock_timestamp() AND g.expires_at>clock_timestamp() AND g.sealed_at IS NULL
	  AND to_timestamp($6::bigint)>clock_timestamp()
`

func (scope dashboardStudioScope) args() []any {
	return []any{scope.Project, scope.Workspace, scope.Destination, scope.Handoff, scope.Generation, scope.Expires}
}

func (s postgresStore) resolveDashboardStudio(ctx context.Context, scope dashboardStudioScope) (int64, error) {
	var generation int64
	var project string
	var limit *int64
	err := s.db.QueryRow(ctx, dashboardStudioScopeSQL, scope.args()...).Scan(&project, &limit, &generation)
	if errors.Is(err, pgx.ErrNoRows) || (err == nil && project != scope.Project) {
		return 0, errAuthorization
	}
	return generation, err
}

func lockedDashboardStudioScope(ctx context.Context, tx pgx.Tx, scope dashboardStudioScope) (string, *int64, error) {
	var project string
	var limit *int64
	var generation int64
	args := scope.args()
	// Consistent with the fleet replay publisher locks. Leave the allocation
	// counter unlocked until the ordinary atomic charge; it rechecks authority.
	err := tx.QueryRow(ctx, dashboardStudioScopeSQL+" FOR SHARE OF p,b,gp,d", args...).Scan(&project, &limit, &generation)
	if err == nil {
		err = tx.QueryRow(ctx, dashboardStudioScopeSQL, args...).Scan(&project, &limit, &generation)
	}
	if errors.Is(err, pgx.ErrNoRows) || (err == nil && (project != scope.Project || generation != scope.Generation)) {
		err = errAuthorization
	}
	return project, limit, err
}

func (a api) dashboardStudioRoutes(keys map[string]ed25519.PublicKey, resolve func(context.Context, dashboardStudioScope) (int64, error)) http.Handler {
	mux := http.NewServeMux()
	handler := func(action string) http.HandlerFunc {
		return func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Cache-Control", "no-store")
			w.Header().Set("X-Hookstride-Data-Plane", "go")
			command, ok := readDashboardStudioCommand(w, r, keys, action, time.Now())
			if !ok {
				return
			}
			scope := command.dashboardStudioScope
			lifetime, cancelLifetime := context.WithDeadline(r.Context(), time.Unix(scope.Expires, 0))
			defer cancelLifetime()
			r = r.WithContext(lifetime)
			digest := sha256.Sum256([]byte(dashboardStudioContract + ":" + scope.Project))
			releaseAuth, stage := a.admission.acquireAuthContext(r.Context(), digest)
			if releaseAuth == nil {
				a.admission.reject(w, http.StatusServiceUnavailable, stage)
				return
			}
			ctx, cancel := context.WithTimeout(r.Context(), time.Second)
			generation, err := resolve(ctx, scope)
			cancel()
			releaseAuth()
			if err != nil || generation < 1 {
				if err == nil {
					err = errAuthorization
				}
				writeStoreError(w, err)
				return
			}
			result := map[string]any{
				"contract": dashboardStudioContract, "project": scope.Project, "workspace": scope.Workspace,
				"destination": scope.Destination, "handoff": scope.Handoff, "generation": generation,
			}
			if action == "capability" {
				writeJSON(w, http.StatusOK, result)
				return
			}
			release := a.admission.enter(w, r, scope.Project)
			if release == nil {
				return
			}
			defer release()
			// Preserve receipt compatibility with the previous keyed dashboard
			// Studio: a retry across the UI upgrade must not charge again.
			item := delivery{Endpoint: scope.Destination, Type: command.EventType, Payload: json.RawMessage(command.PayloadJSON)}
			prefix := dashboardStudioReceiptPrefix
			if action == "quick" {
				prefix = dashboardQuickReceiptPrefix
			}
			accepted, status := a.commitIntake(w, r, digest, acceptance{
				Scope: scope.Destination, Key: prefix + command.RequestID,
				Deliveries: []delivery{item}, DashboardStudio: &scope,
			})
			if status == 0 {
				return
			}
			if len(accepted) != 1 || (status != http.StatusOK && status != http.StatusCreated) {
				writeError(w, http.StatusServiceUnavailable, "private Studio acceptance could not be confirmed")
				return
			}
			result["id"], result["request_id"], result["event_type"] = accepted[0].ID, command.RequestID, accepted[0].Type
			writeJSON(w, status, result)
		}
	}
	mux.HandleFunc("POST "+dashboardStudioPrefix+"capability/{$}", bounded(make(chan struct{}, 2), handler("capability")))
	mux.HandleFunc("POST "+dashboardStudioPrefix+"dispatch/{$}", intakeTiming(bounded(make(chan struct{}, 4), handler("dispatch"))))
	mux.HandleFunc("POST "+dashboardStudioPrefix+"quick/{$}", intakeTiming(bounded(make(chan struct{}, 4), handler("quick"))))
	return mux
}
