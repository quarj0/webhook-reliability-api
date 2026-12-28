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

//go:embed inbound_mtls_publish.sql
var inboundMTLSPublishSchema string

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
 SELECT internal_digest,workspace_id,project_id,environment,generation
 FROM hookstride_data.lookup_inbound_mtls_binding($1,$2,false)
`
const boundMTLSLockedKeyQuery = `
 SELECT internal_digest,workspace_id,project_id,environment,generation
 FROM hookstride_data.lookup_inbound_mtls_binding($1,$2,true,$3,$4::uuid,$5::uuid,$6,$7::uuid)
`

func lookupBoundMTLSKey(ctx context.Context, db boundMTLSDB, external, cert [32]byte, expected *boundMTLSIdentity) (boundMTLSIdentity, error) {
	identity := boundMTLSIdentity{external: external, certificate: cert}
	args := []any{external[:], cert[:]}
	query := boundMTLSKeyQuery
	if expected != nil {
		query = boundMTLSLockedKeyQuery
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
