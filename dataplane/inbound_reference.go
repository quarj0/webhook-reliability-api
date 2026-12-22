package main

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
	"strings"
	"unicode/utf8"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// The feature is automatic on the canonical signed and scoped fleet. Explicit
// false disables it for emergency rollback; unknown settings fail closed.
func trustedReferenceAutoEnabled(raw string) bool {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "", "1", "true", "yes", "on":
		return true
	default:
		return false
	}
}

func trustedReferenceReaderReady(ctx context.Context, db *pgxpool.Pool) bool {
	var ready bool
	err := db.QueryRow(ctx, `
		SELECT COALESCE(has_table_privilege(
		    to_regclass('hookstride_data.inbound_reference_bindings')::oid, 'SELECT'
		),false)
		AND to_regclass('hookstride_data.inbound_reference_tombstones') IS NOT NULL
		AND to_regprocedure('hookstride_data.trusted_reference_publisher_ready(uuid)') IS NOT NULL
		AND (SELECT count(*) = 2 AND bool_and(has_column_privilege(attrelid,attname,'SELECT'))
		    FROM pg_catalog.pg_attribute
		    WHERE attrelid=to_regclass('hookstride_data.inbound_source_configs')
		      AND attnum>0 AND NOT attisdropped AND (
		          (attname='trusted_reference_mode' AND atttypid='boolean'::regtype)
		          OR (attname='trusted_reference_published_epoch' AND atttypid='uuid'::regtype)
		      ))
	`).Scan(&ready)
	return err == nil && ready
}

var trustedRefPath = regexp.MustCompile(`^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)*$`)

func (source inboundSource) validReferenceMode(commissioned bool) bool {
	if !source.ReferenceRouting {
		return source.ReferencePath == ""
	}
	// Do not let an old/custom rule snapshot, static files, batches, or
	// provider-specific body normalization participate in this authority.
	// Additional providers need fixtures for exactly the signed reference field.
	return commissioned && source.Provider == "custom" && len(source.Routes) == 0 &&
		len(source.Transforms) == 0 && (source.ReferencePath == "" ||
		len(source.ReferencePath) <= 160 && trustedRefPath.MatchString(source.ReferencePath))
}

func signedInboundReference(data map[string]json.RawMessage, path string) string {
	var value string
	if path != "" {
		if len(path) > 160 || !trustedRefPath.MatchString(path) {
			return ""
		}
		value = signedStringAt(data, strings.Split(path, ".")...)
	} else {
		value = signedStringAt(data, "data", "reference")
		if value == "" {
			value = signedStringAt(data, "data", "object", "metadata", "reference")
		}
		if value == "" {
			value = signedStringAt(data, "reference")
		}
	}
	if utf8.RuneCountInString(value) > 255 || strings.ContainsRune(value, 0) {
		return ""
	}
	return value
}

// Resolve ownership in the same transaction as receipt, destination and quota
// writes. Config/activation are locked by the caller; no from-payload value is
// interpreted as a project, source, or destination UUID.
func routeTrustedInbound(ctx context.Context, tx pgx.Tx, source inboundSource, messages []inboundMessage) ([]inboundMessage, error) {
	if !source.validReferenceMode(true) || len(messages) != 1 {
		return nil, errDestination
	}
	var current bool
	err := tx.QueryRow(ctx, `
		SELECT true FROM hookstride_data.inbound_source_configs
		WHERE project_id=$1 AND id=$2 AND trusted_reference_mode
		  AND trusted_reference_published_epoch=$3
	`, source.Project, source.ID, source.activation).Scan(&current)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, errDestination
	}
	if err != nil {
		return nil, err
	}
	msg := messages[0]
	msg.Destinations, msg.Transformed = nil, nil
	if msg.Reference != "" {
		// Hold shared authority through receipt and outbox commit. A successful
		// retirement is a fence against accepting any later delivery for this binding.
		if _, err := tx.Exec(ctx, `
			SELECT pg_advisory_xact_lock_shared(hashtextextended(
				$1::uuid::text || ':' || $2::uuid::text || ':' || $3::text, 53
			))
		`, source.Project, source.ID, msg.Reference); err != nil {
			return nil, err
		}
		var destination string
		err := tx.QueryRow(ctx, `
			SELECT b.destination_id::text
			FROM hookstride_data.inbound_reference_bindings b
			JOIN hookstride_data.destinations d
			  ON d.project_id = b.project_id AND d.id = b.destination_id
			WHERE b.project_id = $1 AND b.source_id = $2 AND b.reference = $3
			  AND b.activation_id = $4 AND d.active AND d.transport = 'http'
		`, source.Project, source.ID, msg.Reference, source.activation).Scan(&destination)
		if err == nil {
			msg.Destinations = []string{destination}
		} else if !errors.Is(err, pgx.ErrNoRows) {
			return nil, err
		}
	}
	return []inboundMessage{msg}, nil
}
