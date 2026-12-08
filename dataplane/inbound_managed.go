package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type managedInboundSources struct {
	db      *pgxpool.Pool
	project string
	cipher  cipher.AEAD
}

func configureManagedInbound(db *pgxpool.Pool, project, encodedKey string) (*managedInboundSources, error) {
	if encodedKey == "" {
		return nil, nil
	}
	key, err := base64.StdEncoding.Strict().DecodeString(encodedKey)
	project = strings.ToLower(project)
	if err != nil || len(key) != 32 || !uuidPattern.MatchString(project) {
		return nil, errors.New("managed inbound requires a staging project and a base64-encoded 32-byte key")
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	aead, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	return &managedInboundSources{db: db, project: project, cipher: aead}, nil
}

func (s *managedInboundSources) get(ctx context.Context, id string) (inboundSource, bool, error) {
	var source inboundSource
	var snapshot []byte
	err := s.db.QueryRow(ctx, `
		SELECT c.config FROM hookstride_data.inbound_source_configs c
		JOIN hookstride_data.projects p ON p.id = c.project_id
		WHERE c.id = $1 AND c.project_id = $2 AND p.active
		  AND c.expires_at > statement_timestamp()
		  AND p.config_expires_at > statement_timestamp()`, id, s.project).Scan(&snapshot)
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
	aad := []byte("hookstride:go-inbound:v1:" + s.project + ":" + id)
	plain, err := s.cipher.Open(nil, snapshot[:nonceSize], snapshot[nonceSize:], aad)
	if err != nil || json.Unmarshal(plain, &source) != nil ||
		source.ID != id || source.Project != s.project || !validManagedSourceCredentials(source) {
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
	return source, true, nil
}

func validManagedSourceCredentials(source inboundSource) bool {
	switch source.Provider {
	case "custom":
		return len(source.Secret) >= 16
	case "shopify":
		return len(source.Secret) >= 16 && len(source.Routes) > 0
	case "resend":
		return len(source.Routes) > 0 && decodeSignedWebhookKey(source.Secret) != nil
	default:
		return false
	}
}
