package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgtype"
)

func timingExportFixture(t *testing.T, n int) ([]pgtype.UUID, json.RawMessage) {
	t.Helper()
	ids := make([]pgtype.UUID, n)
	body := make([]map[string]pgtype.UUID, n)
	for i := range ids {
		if err := ids[i].Scan(fmt.Sprintf("11000000-0000-4000-8000-%012x", i+1)); err != nil {
			t.Fatal(err)
		}
		body[i] = map[string]pgtype.UUID{"id": ids[i]}
	}
	summaries, err := json.Marshal(body)
	if err != nil {
		t.Fatal(err)
	}
	return ids, summaries
}

func timingFixtureRows(t *testing.T, ids []pgtype.UUID, payload string) []timingHistoryRecord {
	t.Helper()
	result := make([]timingHistoryRecord, len(ids))
	for i, id := range ids {
		body, err := json.Marshal(map[string]any{"id": id, "payload": payload})
		if err != nil {
			t.Fatal(err)
		}
		result[i] = timingHistoryRecord{id: id, record: body}
	}
	return result
}

func TestTimingExportReadsBoundedOrderedAuthorizedBatches(t *testing.T) {
	ids, summaries := timingExportFixture(t, 17)
	calls := []int{}
	position := 0
	expectedKey := [32]byte{17}
	reader := func(ctx context.Context, key [32]byte, got []pgtype.UUID) ([]timingHistoryRecord, error) {
		if key != expectedKey || ctx.Err() != nil || len(got) > timingHistoryBatchSize {
			t.Fatal("invalid scope/context/batch")
		}
		for _, id := range got {
			if id != ids[position] {
				t.Fatal("unordered identifier")
			}
			position++
		}
		calls = append(calls, len(got))
		return timingFixtureRows(t, got, "fixture"), nil
	}
	result := eventExport{}
	budget := maxExportRecordBytes
	if err := readTimingExportDetails(context.Background(), reader, expectedKey, summaries, len(ids), &result, &budget); err != nil {
		t.Fatal(err)
	}
	if fmt.Sprint(calls) != "[8 8 1]" || len(result.Results) != 17 || result.Truncated {
		t.Fatalf("unexpected batches/result: %v %d %v", calls, len(result.Results), result.Truncated)
	}
	for i, item := range result.Results {
		var record struct {
			ID pgtype.UUID `json:"id"`
		}
		if json.Unmarshal(item, &record) != nil || record.ID != ids[i] {
			t.Fatal("record order changed")
		}
	}
}

func TestTimingExportRejectsCardinalityOrderAndForeignRecordBeforeAppending(t *testing.T) {
	ids, summaries := timingExportFixture(t, 8)
	foreign, _ := timingExportFixture(t, 9)
	for _, mode := range []string{"missing", "extra", "out-of-order", "foreign-row", "foreign-payload", "invalid-payload"} {
		t.Run(mode, func(t *testing.T) {
			result := eventExport{}
			// Even a cap too small for one record must not hide an invalid
			// later row of a batch that was already read.
			budget := 1
			reader := func(_ context.Context, _ [32]byte, got []pgtype.UUID) ([]timingHistoryRecord, error) {
				rows := timingFixtureRows(t, got, "fixture")
				switch mode {
				case "missing":
					rows = rows[:7]
				case "extra":
					rows = append(rows, rows[0])
				case "out-of-order":
					rows[0], rows[7] = rows[7], rows[0]
				case "foreign-row":
					rows[7] = timingFixtureRows(t, foreign[8:], "fixture")[0]
				case "foreign-payload":
					rows[7].record = timingFixtureRows(t, foreign[8:], "fixture")[0].record
				case "invalid-payload":
					rows[7].record = json.RawMessage(`{"id":`)
				}
				return rows, nil
			}
			if err := readTimingExportDetails(context.Background(), reader, [32]byte{}, summaries, len(ids), &result, &budget); err == nil || len(result.Results) != 0 {
				t.Fatal("malformed scope/cardinality/order accepted")
			}
		})
	}
}

func TestTimingExportBoundsIdentifiersCancellationAndExactWireCap(t *testing.T) {
	ids, summaries := timingExportFixture(t, 17)
	calls := 0
	reader := func(_ context.Context, _ [32]byte, got []pgtype.UUID) ([]timingHistoryRecord, error) {
		calls++
		return timingFixtureRows(t, got, strings.Repeat("<", 20)), nil
	}
	for _, bad := range []json.RawMessage{
		json.RawMessage("null"), json.RawMessage(`[{}]`),
		json.RawMessage(`[{"id":"00000000-0000-0000-0000-000000000000"}]`),
	} {
		result := eventExport{}
		budget := maxExportRecordBytes
		if err := readTimingExportDetails(context.Background(), reader, [32]byte{}, bad, 1, &result, &budget); err == nil {
			t.Fatal("bad summaries accepted")
		}
	}
	duplicate, _ := json.Marshal([]map[string]pgtype.UUID{{"id": ids[0]}, {"id": ids[0]}})
	budget := maxExportRecordBytes
	result := eventExport{}
	if err := readTimingExportDetails(context.Background(), reader, [32]byte{}, duplicate, 2, &result, &budget); err == nil {
		t.Fatal("duplicate accepted")
	}
	if err := readTimingExportDetails(context.Background(), reader, [32]byte{}, summaries, 16, &result, &budget); err == nil {
		t.Fatal("summary count mismatch accepted")
	}
	_, over := timingExportFixture(t, 201)
	if err := readTimingExportDetails(context.Background(), reader, [32]byte{}, over, 201, &result, &budget); err == nil {
		t.Fatal("unbounded identifiers accepted")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := readTimingExportDetails(ctx, reader, [32]byte{}, summaries, len(ids), &result, &budget); !errors.Is(err, context.Canceled) || calls != 0 {
		t.Fatal("sensitive batch began after cancellation or invalid input")
	}
	ctx, cancel = context.WithCancel(context.Background())
	during := func(_ context.Context, _ [32]byte, got []pgtype.UUID) ([]timingHistoryRecord, error) {
		cancel()
		return timingFixtureRows(t, got, "fixture"), nil
	}
	if err := readTimingExportDetails(ctx, during, [32]byte{}, summaries, len(ids), &result, &budget); !errors.Is(err, context.Canceled) || len(result.Results) != 0 {
		t.Fatal("cancelled batch returned records")
	}
	// Exactly one escaped JSON record fits; no second batch can be fetched.
	encoded, err := json.Marshal(timingFixtureRows(t, ids[:1], strings.Repeat("<", 20))[0].record)
	if err != nil {
		t.Fatal(err)
	}
	budget = len(encoded) + 1
	if err := readTimingExportDetails(context.Background(), reader, [32]byte{}, summaries, len(ids), &result, &budget); err != nil {
		t.Fatal(err)
	}
	if !result.Truncated || len(result.Results) != 1 || budget != 0 || calls != 1 {
		t.Fatalf("strict encoded cap escaped: truncated=%v count=%d budget=%d calls=%d", result.Truncated, len(result.Results), budget, calls)
	}
}
