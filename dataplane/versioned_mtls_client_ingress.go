package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

// The original client token and leaf are validated by net/http TLS first.
// The independent listener role issues a ten-second opaque handoff proof;
// a writer cannot mint that receipt or use an ordinary project key.
type versionedMTLSOutboundStore struct{ eventPlanOutboundStore }

func validVersionedMTLSIdentity(identity boundMTLSIdentity) bool {
	return identity.environment == "production" &&
		uuidPattern.MatchString(identity.workspace) && uuidPattern.MatchString(identity.project) &&
		uuidPattern.MatchString(identity.generation) && identity.proof != [32]byte{} &&
		identity.internal != [32]byte{} && identity.external != [32]byte{} &&
		identity.certificate != [32]byte{} && identity.internal != identity.external
}

func (s versionedMTLSOutboundStore) accept(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	identity, ok := boundMTLSFromContext(ctx)
	if !ok || !validVersionedMTLSIdentity(identity) || key != identity.internal {
		return nil, false, errAuthorization
	}
	return s.acceptRestricted(ctx, key, input, &identity)
}

type versionedMTLSListenerStore struct{ db *pgxpool.Pool }

func (s versionedMTLSListenerStore) lookup(ctx context.Context, cert, external [32]byte) (boundMTLSIdentity, error) {
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	identity := boundMTLSIdentity{external: external, certificate: cert}
	var internal, proof []byte
	err := s.db.QueryRow(ctx, `
		SELECT internal_digest,workspace_id,project_id,environment,generation,proof
		FROM hookstride_data.lookup_versioned_mtls_binding($1::bytea,$2::bytea)`,
		external[:], cert[:]).Scan(&internal, &identity.workspace, &identity.project,
		&identity.environment, &identity.generation, &proof)
	if errors.Is(err, pgx.ErrNoRows) {
		return boundMTLSIdentity{}, errAuthorization
	}
	if err != nil {
		return boundMTLSIdentity{}, err
	}
	if len(internal) != 32 || len(proof) != 32 {
		return boundMTLSIdentity{}, errAuthorization
	}
	copy(identity.internal[:], internal)
	copy(identity.proof[:], proof)
	if !validVersionedMTLSIdentity(identity) {
		return boundMTLSIdentity{}, errAuthorization
	}
	return identity, nil
}

func (s versionedMTLSOutboundStore) requestToken(ctx context.Context, project string) (bool, error) {
	identity, ok := boundMTLSFromContext(ctx)
	if !ok || !validVersionedMTLSIdentity(identity) || project != identity.project {
		return false, errAuthorization
	}
	var allowed bool
	err := s.db.QueryRow(ctx, `
		SELECT hookstride_data.versioned_mtls_request_token(
		    $1::bytea,$2::bytea,$3::bytea,$4::bytea,$5::uuid,$6::uuid,$7::text,$8::uuid)`,
		identity.proof[:], identity.external[:], identity.certificate[:], identity.internal[:],
		identity.workspace, identity.project, identity.environment, identity.generation).Scan(&allowed)
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) && pgErr.Code == "HS401" {
		return false, errAuthorization
	}
	return allowed, err
}

func versionedMTLSAdmission(writer versionedMTLSOutboundStore) *projectAdmission {
	admission := newProjectAdmission(4, 32, func(ctx context.Context, digest [32]byte, scope string) (string, error) {
		identity, ok := boundMTLSFromContext(ctx)
		if !ok || !validVersionedMTLSIdentity(identity) || digest != identity.internal || scope != admissionWriteScope {
			return "", errAuthorization
		}
		// The typed identity came only from the verified TLS gate. The
		// restricted rate and writer SQL revalidate its independent proof.
		return identity.project, nil
	})
	admission.enableBoundedAuthWait(250*time.Millisecond, 8, 4)
	admission.fair = &fairWriter{capacity: 12, maxWaiting: 32}
	admission.enableBoundedLocalWait()
	admission.rateRetryAfter = "1"
	admission.rate = writer.requestToken
	return admission
}

type versionedMTLSRolePin struct {
	target, manifest string
	deadline         time.Time
}

func versionedMTLSRole(ctx context.Context, db *pgxpool.Pool, kind string) (versionedMTLSRolePin, error) {
	var pin versionedMTLSRolePin
	err := db.QueryRow(ctx, `
		SELECT target_id::text,runtime_manifest_digest,commissioning_until
		FROM hookstride_data.versioned_mtls_inbound_role_state($1)`, kind).
		Scan(&pin.target, &pin.manifest, &pin.deadline)
	if err != nil || !uuidPattern.MatchString(pin.target) || !validBillingManifest(pin.manifest) ||
		!pin.deadline.After(time.Now()) {
		return versionedMTLSRolePin{}, errMTLSInboundConfig
	}
	return pin, nil
}

func useVersionedMTLSListener(ctx context.Context, writer, reader *pgxpool.Pool) (bool, error) {
	var readGrant, writeGrant bool
	const query = `SELECT coalesce(has_function_privilege(session_user,to_regprocedure($1)::oid,'EXECUTE'),false)`
	if err := reader.QueryRow(ctx, query, "hookstride_data.lookup_versioned_mtls_binding(bytea,bytea)").Scan(&readGrant); err != nil {
		return false, errMTLSInboundConfig
	}
	if err := writer.QueryRow(ctx, query, "hookstride_data.versioned_mtls_accept_outbound(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid,text,text,text,jsonb,boolean)").Scan(&writeGrant); err != nil {
		return false, errMTLSInboundConfig
	}
	if readGrant != writeGrant {
		return false, errMTLSInboundConfig
	}
	return readGrant, nil
}

func openVersionedMTLSListenerPools(ctx context.Context, dsn, authDSN string, writer, reader *pgxpool.Pool) (*pgxpool.Pool, *pgxpool.Pool, error) {
	writeCfg, werr := pgxpool.ParseConfig(dsn)
	readCfg, rerr := pgxpool.ParseConfig(authDSN)
	if werr != nil || rerr != nil || writeCfg.ConnConfig.User == readCfg.ConnConfig.User ||
		!sameBillingTLS(writeCfg.ConnConfig, readCfg.ConnConfig) {
		return nil, nil, errMTLSInboundConfig
	}
	for _, cfg := range []*pgxpool.Config{writeCfg, readCfg} {
		for name, value := range cfg.ConnConfig.RuntimeParams {
			if name != "application_name" || len(value) > 64 {
				return nil, nil, errMTLSInboundConfig
			}
		}
	}
	expected, werr := readBillingDatabaseIdentity(ctx, writer)
	actual, rerr := readBillingDatabaseIdentity(ctx, reader)
	if werr != nil || rerr != nil || actual != expected || !validBillingManifest(expected.systemDigest) {
		return nil, nil, errMTLSInboundConfig
	}
	wpin, werr := versionedMTLSRole(ctx, writer, "mtls_writer")
	rpin, rerr := versionedMTLSRole(ctx, reader, "mtls_listener")
	if werr != nil || rerr != nil || wpin.target != expected.target || rpin.target != expected.target ||
		wpin.manifest != rpin.manifest {
		return nil, nil, errMTLSInboundConfig
	}
	writeCfg.MaxConns, readCfg.MaxConns = 12, 8
	for _, cfg := range []*pgxpool.Config{writeCfg, readCfg} {
		if cfg.ConnConfig.RuntimeParams == nil {
			cfg.ConnConfig.RuntimeParams = map[string]string{}
		}
		cfg.ConnConfig.RuntimeParams["synchronous_commit"] = "on"
		pinBillingPool(cfg, expected)
	}
	w, err := pgxpool.NewWithConfig(ctx, writeCfg)
	if err != nil {
		return nil, nil, errMTLSInboundConfig
	}
	r, err := pgxpool.NewWithConfig(ctx, readCfg)
	if err != nil {
		w.Close()
		return nil, nil, errMTLSInboundConfig
	}
	if got, err := versionedMTLSRole(ctx, w, "mtls_writer"); err != nil || got.target != wpin.target || got.manifest != wpin.manifest {
		w.Close()
		r.Close()
		return nil, nil, errMTLSInboundConfig
	}
	if got, err := versionedMTLSRole(ctx, r, "mtls_listener"); err != nil || got.target != rpin.target || got.manifest != rpin.manifest {
		w.Close()
		r.Close()
		return nil, nil, errMTLSInboundConfig
	}
	return w, r, nil
}
