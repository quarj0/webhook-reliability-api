package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type managedInboundSources struct {
	db                    *pgxpool.Pool
	project               string
	cipher                cipher.AEAD
	commissioned          bool
	trustedReferenceReady bool
	commitKey             []byte
	versionedSnapshot     func(context.Context, string, string) (string, string, []byte, error)
	billingRoute          func(context.Context, string, string) (string, error)
}

// Advertise only registered, verified sources. Custom and Shopify have
// separate setup flows and credentials.
var managedNativeSetupProviders = func() []string {
	var providers []string
	for _, spec := range defaultSourceReg.Catalog() {
		if spec.Verified && spec.Slug != "custom" && spec.Slug != "shopify" {
			providers = append(providers, spec.Slug)
		}
	}
	return providers
}()

func (s *managedInboundSources) nativeSetupHeader() string {
	if !s.commissioned {
		return ""
	}
	return strings.Join(managedNativeSetupProviders, ",")
}

func (s *managedInboundSources) acceptsProvider(source inboundSource, project string) bool {
	return source.Project == project && validManagedProvider(source, s.commissioned)
}

func validManagedProvider(source inboundSource, commissioned bool) bool {
	switch source.Provider {
	case "custom":
		return true
	case "shopify":
		return len(source.Routes) > 0
	default:
		if !commissioned || len(source.Routes) == 0 {
			return false
		}
		for _, provider := range managedNativeSetupProviders {
			if source.Provider == provider {
				_, registered := defaultSourceReg.Get(provider)
				return registered
			}
		}
		return false
	}
}

func configureManagedInbound(db *pgxpool.Pool, project, encodedKey string) (*managedInboundSources, error) {
	if encodedKey == "" {
		return nil, nil
	}
	project = strings.ToLower(project)
	if !uuidPattern.MatchString(project) {
		return nil, errors.New("managed inbound requires a staging project and a base64-encoded 32-byte key")
	}
	return newManagedInbound(db, project, encodedKey, false)
}

// Fleet startup must use the authority-checked receiver, never a singleton
// or private file. Empty or prepared authority remains unavailable per source.
func configureRuntimeManagedInbound(db *pgxpool.Pool, project, encodedKey string,
	fleet, publicV2, publicIngress, privateSources bool) (*managedInboundSources, error) {
	if !fleet {
		return configureManagedInbound(db, project, encodedKey)
	}
	if project != "" || !publicV2 || !publicIngress || privateSources {
		return nil, errors.New("fleet ingress requires public v2 and no explicit project or private source file")
	}
	return newCommissionedManagedInbound(db, encodedKey)
}

// An active project is not a grant; commissioned authority is checked on
// each source lookup and again inside the acceptance transaction.
func newCommissionedManagedInbound(db *pgxpool.Pool, encodedKey string) (*managedInboundSources, error) {
	return newManagedInbound(db, "", encodedKey, true)
}

func newManagedInbound(db *pgxpool.Pool, project, encodedKey string, commissioned bool) (*managedInboundSources, error) {
	key, err := base64.StdEncoding.Strict().DecodeString(encodedKey)
	if err != nil || len(key) != 32 {
		return nil, errors.New("managed inbound requires a base64-encoded 32-byte key")
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	aead, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	return &managedInboundSources{db: db, project: project, cipher: aead, commissioned: commissioned, commitKey: key}, nil
}

func (s *managedInboundSources) get(ctx context.Context, id string) (inboundSource, bool, error) {
	return s.getForProject(ctx, id, "")
}

// Private readers must bind the source to their authorized canonical project.
func (s *managedInboundSources) getForProject(ctx context.Context, id, expectedProject string) (inboundSource, bool, error) {
	var source inboundSource
	var snapshot []byte
	project := s.project
	var activation string
	var err error
	if expectedProject != "" && !s.commissioned && expectedProject != project {
		return source, false, nil
	}
	mode := ""
	if s.billingRoute != nil {
		mode, err = s.billingRoute(ctx, id, expectedProject)
		if errors.Is(err, pgx.ErrNoRows) {
			return source, false, nil
		}
		if err != nil {
			return source, false, err
		}
		if mode != billingModeLegacy && mode != billingModeVersioned {
			return source, false, errors.New("billing source route unavailable")
		}
		if mode == billingModeVersioned && s.versionedSnapshot == nil {
			return source, false, errors.New("billing source authority unavailable")
		}
	}
	if s.versionedSnapshot != nil && mode != billingModeLegacy {
		project, activation, snapshot, err = s.versionedSnapshot(ctx, id, expectedProject)
	} else if s.commissioned && (postgresStore{s.db}).productionAPI() {
		err = s.db.QueryRow(ctx, `SELECT project,activation,config FROM hookstride_data.api_inbound_source($1::text::uuid)`, id).Scan(&project, &activation, &snapshot)
		if err == nil && expectedProject != "" && expectedProject != project {
			return source, false, nil
		}
	} else if s.commissioned {
		var scopedProject any
		if expectedProject != "" {
			scopedProject = expectedProject
		}
		err = s.db.QueryRow(ctx, `
			SELECT c.project_id::text, a.activation_id::text, c.config
			FROM hookstride_data.inbound_source_configs c
			JOIN hookstride_data.projects p ON p.id = c.project_id
			JOIN hookstride_data.managed_inbound_authority a ON a.project_id = p.id
			WHERE c.id = $1 AND ($2::uuid IS NULL OR c.project_id = $2)
			  AND p.active AND a.prepared_allocation_id IS NULL
			  AND c.expires_at > statement_timestamp()
			  AND p.config_expires_at > statement_timestamp()
			  AND a.expires_at > statement_timestamp()`, id, scopedProject).Scan(&project, &activation, &snapshot)
	} else {
		err = s.db.QueryRow(ctx, `
		SELECT c.config FROM hookstride_data.inbound_source_configs c
		JOIN hookstride_data.projects p ON p.id = c.project_id
		WHERE c.id = $1 AND c.project_id = $2 AND p.active
		  AND c.expires_at > statement_timestamp()
		  AND p.config_expires_at > statement_timestamp()`, id, project).Scan(&snapshot)
	}
	if errors.Is(err, pgx.ErrNoRows) {
		return source, false, nil
	}
	if err != nil {
		return source, false, err
	}
	invalid := errors.New("invalid managed inbound configuration")
	nonceSize := s.cipher.NonceSize()
	if len(snapshot) < nonceSize+s.cipher.Overhead() {
		return source, false, invalid
	}
	aad := []byte("hookstride:go-inbound:v1:" + project + ":" + id)
	plain, err := s.cipher.Open(nil, snapshot[:nonceSize], snapshot[nonceSize:], aad)
	if err != nil || json.Unmarshal(plain, &source) != nil ||
		source.ID != id || source.Project != project || len(source.Secret) < 16 ||
		!source.validReferenceMode(s.commissioned && (s.trustedReferenceReady ||
			(s.versionedSnapshot != nil && mode != billingModeLegacy))) ||
		!s.acceptsProvider(source, project) {
		return inboundSource{}, false, invalid
	}
	for _, route := range source.Routes {
		if !routePattern.MatchString(route.Pattern) || !uuidPattern.MatchString(route.Destination) || !route.validConditions() {
			return inboundSource{}, false, invalid
		}
	}
	if !validInboundTransforms(source) {
		return inboundSource{}, false, invalid
	}
	source.snapshot = snapshot
	source.activation = activation
	if (postgresStore{s.db}).productionAPI() {
		mac := hmac.New(sha256.New, s.commitKey)
		mac.Write([]byte("hookstride:go-inbound-commit:v1:" + project + ":" + id + ":"))
		mac.Write(snapshot)
		source.commitProof = mac.Sum(nil)
	}
	source.billingRouteMode = mode
	return source, true, nil
}
