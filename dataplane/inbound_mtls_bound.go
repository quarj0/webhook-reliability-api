package main

import (
	"context"
	"crypto/sha256"
	_ "embed"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

//go:embed inbound_mtls_bound.sql
var inboundMTLSBoundSchema string

type boundMTLSIdentity struct {
	external, internal, certificate             [32]byte
	workspace, project, environment, generation string
}
type boundMTLSContextKey struct{}

func boundMTLSFromContext(ctx context.Context) (boundMTLSIdentity, bool) {
	identity, ok := ctx.Value(boundMTLSContextKey{}).(boundMTLSIdentity)
	return identity, ok
}

func inboundMTLSExternalDigest(r *http.Request) ([32]byte, bool) {
	scheme, token, ok := strings.Cut(r.Header.Get("Authorization"), " ")
	if !ok || len(r.Header.Values("Authorization")) != 1 || !strings.EqualFold(scheme, "Bearer") ||
		!strings.HasPrefix(token, "whmtls_") || len(token) != len("whmtls_")+64 {
		return [32]byte{}, false
	}
	for _, c := range token[len("whmtls_"):] {
		if !(c >= '0' && c <= '9' || c >= 'a' && c <= 'f') {
			return [32]byte{}, false
		}
	}
	return sha256.Sum256([]byte(token)), true
}

type boundMTLSDB interface {
	QueryRow(context.Context, string, ...any) pgx.Row
}

const boundMTLSKeyQuery = `
 SELECT b.internal_digest,b.workspace_id::text,b.project_id::text,b.environment,b.generation::text
 FROM hookstride_data.inbound_mtls_keys b
 JOIN hookstride_data.projects p ON p.id=b.project_id AND p.environment=b.environment
 JOIN hookstride_data.workspace_intake_projects w ON w.project_id=b.project_id AND w.workspace_id=b.workspace_id
 JOIN hookstride_data.api_keys k ON k.digest=b.internal_digest AND k.project_id=b.project_id
 WHERE b.external_digest=$1 AND b.certificate_fingerprint=$2
   AND b.revoked_at IS NULL AND b.expires_at>statement_timestamp()
   AND b.environment='production' AND p.active AND k.revoked_at IS NULL
   AND k.expires_at>statement_timestamp()
   AND b.expires_at<=k.expires_at
   AND b.expires_at<=statement_timestamp()+interval '5 minutes'
   AND p.config_expires_at>statement_timestamp()
   AND (k.scopes IS NULL OR k.scopes=ARRAY['events:write']::text[])
`

func lookupBoundMTLSKey(ctx context.Context, db boundMTLSDB, external, cert [32]byte, expected *boundMTLSIdentity) (boundMTLSIdentity, error) {
	identity := boundMTLSIdentity{external: external, certificate: cert}
	args := []any{external[:], cert[:]}
	query := boundMTLSKeyQuery
	if expected != nil {
		query += " AND b.internal_digest=$3 AND b.workspace_id=$4::uuid AND b.project_id=$5::uuid AND b.environment=$6 AND b.generation=$7::uuid FOR SHARE OF b,p,w,k"
		args = append(args, expected.internal[:], expected.workspace, expected.project, expected.environment, expected.generation)
	}
	var internal []byte
	err := db.QueryRow(ctx, query, args...).Scan(&internal, &identity.workspace, &identity.project, &identity.environment, &identity.generation)
	if errors.Is(err, pgx.ErrNoRows) {
		return boundMTLSIdentity{}, errAuthorization
	}
	if err != nil {
		return boundMTLSIdentity{}, err
	}
	if len(internal) != 32 {
		return boundMTLSIdentity{}, errAuthorization
	}
	copy(identity.internal[:], internal)
	if expected != nil && identity != *expected {
		return boundMTLSIdentity{}, errAuthorization
	}
	return identity, nil
}

func verifyBoundMTLSMutation(ctx context.Context, tx pgx.Tx, key [32]byte) error {
	identity, ok := boundMTLSFromContext(ctx)
	if !ok {
		return nil
	}
	if identity.internal != key {
		return errAuthorization
	}
	_, err := lookupBoundMTLSKey(ctx, tx, identity.external, identity.certificate, &identity)
	return err
}

func (s postgresStore) boundMTLSLookup(ctx context.Context, cert, external [32]byte) (boundMTLSIdentity, error) {
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	return lookupBoundMTLSKey(ctx, s.db, external, cert, nil)
}
