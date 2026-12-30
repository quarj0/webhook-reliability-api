package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

const maxPollingCredentialTTL = 365 * 24 * time.Hour

var (
	errInvalidPollingConsumerName = errors.New("invalid polling consumer name")
	errInvalidPollingGrant        = errors.New("invalid polling credential grant")
)

type issuedPollingToken struct {
	Token  string
	Digest [32]byte
	Prefix string
}

type issuePollingCredentialParams struct {
	ProjectID     string
	DestinationID string
	ConsumerID    string
	AllowRead     bool
	AllowAck      bool
	ExpiresAt     time.Time
}

type issuedPollingCredential struct {
	Token     string    `json:"token"`
	Prefix    string    `json:"prefix"`
	Digest    [32]byte  `json:"-"`
	AllowRead bool      `json:"allow_read"`
	AllowAck  bool      `json:"allow_ack"`
	ExpiresAt time.Time `json:"expires_at"`
}

type rotatedPollingCredential struct {
	Issued          issuedPollingCredential `json:"credential"`
	RevokedPrevious bool                    `json:"revoked_previous"`
}

type pollingManagementStore interface {
	createPollingConsumer(ctx context.Context, projectID, destinationID, name string) (string, error)
	issuePollingCredential(ctx context.Context, params issuePollingCredentialParams) (issuedPollingCredential, error)
	revokePollingCredential(ctx context.Context, projectID, destinationID, consumerID string, digest [32]byte) (bool, error)
	rotatePollingCredential(ctx context.Context, params issuePollingCredentialParams, oldDigest [32]byte) (rotatedPollingCredential, error)
}

// generatePollingToken matches pollingKeyDigest in dataplane/polling_http.go:21-38
// (whpc_ + 32 random bytes encoded as lowercase hex, 69 bytes total).
func generatePollingToken() (issuedPollingToken, error) {
	var raw [32]byte
	if _, err := rand.Read(raw[:]); err != nil {
		return issuedPollingToken{}, err
	}
	token := pollingTokenPrefix + hex.EncodeToString(raw[:])
	digest := sha256.Sum256([]byte(token))
	prefix := token[:13] + "..." + token[len(token)-4:]
	return issuedPollingToken{Token: token, Digest: digest, Prefix: prefix}, nil
}

func parsePollingTokenDigest(token string) ([32]byte, bool) {
	if !strings.HasPrefix(token, pollingTokenPrefix) ||
		len(token) != len(pollingTokenPrefix)+64 ||
		token != strings.ToLower(token) {
		return [32]byte{}, false
	}
	if _, err := hex.DecodeString(token[len(pollingTokenPrefix):]); err != nil {
		return [32]byte{}, false
	}
	return sha256.Sum256([]byte(token)), true
}

func validatePollingConsumerName(name string) error {
	trimmed := strings.TrimSpace(name)
	if trimmed != name || len([]rune(trimmed)) < 1 || len([]rune(trimmed)) > 120 {
		return errInvalidPollingConsumerName
	}
	return nil
}

func validatePollingGrant(params issuePollingCredentialParams, now time.Time) (time.Time, error) {
	if !params.AllowRead && !params.AllowAck {
		return time.Time{}, errInvalidPollingGrant
	}
	exp := params.ExpiresAt.UTC()
	if exp.IsZero() || !exp.After(now.UTC()) {
		return time.Time{}, errInvalidPollingGrant
	}
	if exp.Sub(now.UTC()) > maxPollingCredentialTTL {
		return time.Time{}, errInvalidPollingGrant
	}
	return exp, nil
}

func (s postgresStore) createPollingConsumer(ctx context.Context, projectID, destinationID, name string) (string, error) {
	if err := validatePollingConsumerName(name); err != nil {
		return "", err
	}
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return "", err
	}
	defer tx.Rollback(ctx)

	var consumerID string
	if err := tx.QueryRow(ctx, `
		SELECT hookstride_data.create_polling_consumer($1::uuid, $2::uuid, $3)::text
	`, projectID, destinationID, name).Scan(&consumerID); err != nil {
		return "", err
	}
	if err := tx.Commit(ctx); err != nil {
		return "", err
	}
	return consumerID, nil
}

func issuePollingCredentialTx(ctx context.Context, tx pgx.Tx, params issuePollingCredentialParams, now time.Time) (issuedPollingCredential, error) {
	exp, err := validatePollingGrant(params, now)
	if err != nil {
		return issuedPollingCredential{}, err
	}
	issued, err := generatePollingToken()
	if err != nil {
		return issuedPollingCredential{}, err
	}
	if _, err := tx.Exec(ctx, `
		SELECT hookstride_data.issue_polling_credential($1::uuid, $2::uuid, $3::uuid, $4, $5, $6, $7)
	`, params.ProjectID, params.DestinationID, params.ConsumerID, issued.Digest[:], params.AllowRead, params.AllowAck, exp); err != nil {
		return issuedPollingCredential{}, err
	}
	return issuedPollingCredential{
		Token:     issued.Token,
		Prefix:    issued.Prefix,
		Digest:    issued.Digest,
		AllowRead: params.AllowRead,
		AllowAck:  params.AllowAck,
		ExpiresAt: exp,
	}, nil
}

func (s postgresStore) issuePollingCredential(ctx context.Context, params issuePollingCredentialParams) (issuedPollingCredential, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return issuedPollingCredential{}, err
	}
	defer tx.Rollback(ctx)

	cred, err := issuePollingCredentialTx(ctx, tx, params, time.Now().UTC())
	if err != nil {
		return issuedPollingCredential{}, err
	}
	if err := tx.Commit(ctx); err != nil {
		return issuedPollingCredential{}, err
	}
	return cred, nil
}

func (s postgresStore) revokePollingCredential(ctx context.Context, projectID, destinationID, consumerID string, digest [32]byte) (bool, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return false, err
	}
	defer tx.Rollback(ctx)

	var revoked bool
	if err := tx.QueryRow(ctx, `
		SELECT hookstride_data.revoke_polling_credential($1::uuid, $2::uuid, $3::uuid, $4)
	`, projectID, destinationID, consumerID, digest[:]).Scan(&revoked); err != nil {
		return false, err
	}
	if err := tx.Commit(ctx); err != nil {
		return false, err
	}
	return revoked, nil
}

var errPollingCredentialUnavailable = errors.New("previous polling credential is not active")

// rotatePollingCredential locks and verifies the previous credential BEFORE
// issuing the replacement so:
//  1. lock order matches authorize_polling_consumer (credential -> stream -> consumer), preventing deadlocks;
//  2. unknown, cross-consumer, expired, or already-revoked digests fail closed without minting new credentials.
func (s postgresStore) rotatePollingCredential(ctx context.Context, params issuePollingCredentialParams, oldDigest [32]byte) (rotatedPollingCredential, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return rotatedPollingCredential{}, err
	}
	defer tx.Rollback(ctx)

	var locked bool
	err = tx.QueryRow(ctx, `
		SELECT true
		FROM hookstride_data.polling_credentials
		WHERE digest = $1
		  AND project_id = $2::uuid
		  AND destination_id = $3::uuid
		  AND consumer_id = $4::uuid
		  AND revoked_at IS NULL
		  AND expires_at > clock_timestamp()
		FOR UPDATE
	`, oldDigest[:], params.ProjectID, params.DestinationID, params.ConsumerID).Scan(&locked)
	if err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			return rotatedPollingCredential{}, errPollingCredentialUnavailable
		}
		return rotatedPollingCredential{}, err
	}

	issued, err := issuePollingCredentialTx(ctx, tx, params, time.Now().UTC())
	if err != nil {
		return rotatedPollingCredential{}, err
	}

	// Issuance may wait on stream and consumer locks. Recheck the locked
	// predecessor against database time now. A failed update rolls back issuance.
	result, err := tx.Exec(ctx, `
		UPDATE hookstride_data.polling_credentials
		SET revoked_at = clock_timestamp()
		WHERE digest = $1 AND project_id = $2::uuid
		  AND destination_id = $3::uuid AND consumer_id = $4::uuid
		  AND revoked_at IS NULL AND expires_at > clock_timestamp()
	`, oldDigest[:], params.ProjectID, params.DestinationID, params.ConsumerID)
	if err != nil {
		return rotatedPollingCredential{}, err
	}
	if result.RowsAffected() != 1 {
		return rotatedPollingCredential{}, errPollingCredentialUnavailable
	}
	if err := tx.Commit(ctx); err != nil {
		return rotatedPollingCredential{}, err
	}
	return rotatedPollingCredential{Issued: issued, RevokedPrevious: true}, nil
}
