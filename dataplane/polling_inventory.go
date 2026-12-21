package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// Internal management inventory only. A control-plane API must first resolve
// authenticated canonical workspace/project membership and operation role.
// No raw token or digest is returned, including on credential inventory.
type pollingConsumerMetadata struct {
	ID           string     `json:"id"`
	Name         string     `json:"name"`
	Acknowledged int64      `json:"acknowledged_position,string"`
	Delivered    int64      `json:"delivered_position,string"`
	Backlog      int64      `json:"retained_backlog,string"`
	RetentionGap bool       `json:"retention_gap"`
	CreatedAt    time.Time  `json:"created_at"`
	LastFetchAt  *time.Time `json:"last_fetch_at"`
	LastAckAt    *time.Time `json:"last_ack_at"`
}

type pollingCredentialMetadata struct {
	ID        string     `json:"id"`
	Prefix    string     `json:"prefix"`
	AllowRead bool       `json:"allow_read"`
	AllowAck  bool       `json:"allow_ack"`
	CreatedAt time.Time  `json:"created_at"`
	ExpiresAt time.Time  `json:"expires_at"`
	RevokedAt *time.Time `json:"revoked_at"`
}

func (s postgresStore) listPollingConsumers(ctx context.Context, projectID, destinationID string) ([]pollingConsumerMetadata, error) {
	rows, err := s.db.Query(ctx, `
       SELECT c.id::text,c.name,c.acknowledged_position,c.delivered_position,
              (s.next_position-1-GREATEST(c.acknowledged_position,s.retained_from-1)),
              c.acknowledged_position<s.retained_from-1,c.created_at,c.last_fetch_at,c.last_ack_at
       FROM hookstride_data.polling_consumers c
       JOIN hookstride_data.polling_streams s ON s.project_id=c.project_id AND s.destination_id=c.destination_id
       JOIN hookstride_data.projects p ON p.id=s.project_id AND p.environment='production'
       JOIN hookstride_data.destinations d ON d.project_id=s.project_id AND d.id=s.destination_id AND d.transport='polling'
       WHERE c.project_id=$1::uuid AND c.destination_id=$2::uuid
       ORDER BY c.name,c.id LIMIT 100
    `, projectID, destinationID)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (pollingConsumerMetadata, error) {
		var item pollingConsumerMetadata
		err := row.Scan(&item.ID, &item.Name, &item.Acknowledged, &item.Delivered, &item.Backlog,
			&item.RetentionGap, &item.CreatedAt, &item.LastFetchAt, &item.LastAckAt)
		return item, err
	})
}

// Bound history reads and support a stable cursor tied to the exact consumer.
// Empty or unknown cursors cannot grant access to a different credential.
func (s postgresStore) listPollingCredentials(ctx context.Context, target pollingTarget, afterID string) ([]pollingCredentialMetadata, error) {
	rows, err := s.db.Query(ctx, `
       SELECT k.credential_id::text,k.display_prefix,k.can_read,k.can_ack,k.created_at,k.expires_at,k.revoked_at
       FROM hookstride_data.polling_credentials k
       JOIN hookstride_data.projects p ON p.id=k.project_id AND p.environment='production'
       JOIN hookstride_data.destinations d ON d.project_id=k.project_id AND d.id=k.destination_id AND d.transport='polling'
       WHERE k.project_id=$1::uuid AND k.destination_id=$2::uuid AND k.consumer_id=$3::uuid
         AND ($4='' OR (k.created_at,k.credential_id) < (
             SELECT previous.created_at,previous.credential_id
             FROM hookstride_data.polling_credentials previous
             WHERE previous.project_id=k.project_id AND previous.destination_id=k.destination_id
               AND previous.consumer_id=k.consumer_id AND previous.credential_id=NULLIF($4,'')::uuid
         ))
       ORDER BY k.created_at DESC,k.credential_id DESC LIMIT 51
    `, target.project, target.destination, target.consumer, afterID)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (pollingCredentialMetadata, error) {
		var item pollingCredentialMetadata
		err := row.Scan(&item.ID, &item.Prefix, &item.AllowRead, &item.AllowAck, &item.CreatedAt, &item.ExpiresAt, &item.RevokedAt)
		return item, err
	})
}

func (s postgresStore) deletePollingConsumer(ctx context.Context, target pollingTarget) (bool, error) {
	var deleted bool
	err := s.db.QueryRow(ctx, `SELECT hookstride_data.delete_polling_consumer($1::uuid,$2::uuid,$3::uuid)`,
		target.project, target.destination, target.consumer).Scan(&deleted)
	return deleted, err
}

func (s postgresStore) revokePollingCredentialByID(ctx context.Context, target pollingTarget, id string) (bool, error) {
	// A handle is a lifecycle identifier, not authentication. Revoke is
	// monotonic and scoped to the exact project/destination/group.
	result, err := s.db.Exec(ctx, `
      UPDATE hookstride_data.polling_credentials k SET revoked_at=COALESCE(k.revoked_at,clock_timestamp())
      FROM hookstride_data.projects p,hookstride_data.destinations d
      WHERE k.project_id=$1::uuid AND k.destination_id=$2::uuid AND k.consumer_id=$3::uuid
        AND k.credential_id=$4::uuid AND p.id=k.project_id AND p.environment='production'
        AND d.project_id=k.project_id AND d.id=k.destination_id AND d.transport='polling'
    `, target.project, target.destination, target.consumer, id)
	if err != nil {
		return false, err
	}
	return result.RowsAffected() == 1, nil
}

func (s postgresStore) rotatePollingCredentialByID(ctx context.Context, params issuePollingCredentialParams, id string) (rotatedPollingCredential, error) {
	// The native digest stays inside the trusted store; rotation re-locks and
	// validates it, so races with revoke/delete fail closed.
	var raw []byte
	err := s.db.QueryRow(ctx, `
      SELECT k.digest FROM hookstride_data.polling_credentials k
      JOIN hookstride_data.projects p ON p.id=k.project_id AND p.environment='production'
      JOIN hookstride_data.destinations d ON d.project_id=k.project_id AND d.id=k.destination_id AND d.transport='polling'
      WHERE k.project_id=$1::uuid AND k.destination_id=$2::uuid AND k.consumer_id=$3::uuid AND k.credential_id=$4::uuid
    `, params.ProjectID, params.DestinationID, params.ConsumerID, id).Scan(&raw)
	if errors.Is(err, pgx.ErrNoRows) {
		return rotatedPollingCredential{}, errPollingCredentialUnavailable
	}
	if err != nil {
		return rotatedPollingCredential{}, err
	}
	if len(raw) != 32 {
		return rotatedPollingCredential{}, errPollingCredentialUnavailable
	}
	var digest [32]byte
	copy(digest[:], raw)
	return s.rotatePollingCredential(ctx, params, digest)
}
