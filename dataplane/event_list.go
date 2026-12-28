package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/jackc/pgx/v5"
)

//go:embed event_list.sql
var eventListSQL string

type eventListOptions struct {
	sourceID, status, eventType, endpoint, origin, search, eventID, idempotencyKey string
	httpStatus                                                                     int
	from, until                                                                    *time.Time
	limit, offset                                                                  int64
	export                                                                         bool
	projectExport                                                                  bool
	dashboardPreview                                                               bool
}

type eventListPage struct {
	Count    int64           `json:"count"`
	Next     *string         `json:"next"`
	Previous *string         `json:"previous"`
	Results  json.RawMessage `json:"results"`
}

func (a api) listEvents(w http.ResponseWriter, r *http.Request) {
	digest, ok := historyKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	options, invalid := parseEventList(r.URL.Query())
	if preview, present := r.URL.Query()["preview"]; present {
		if len(preview) != 1 || preview[0] != "1" {
			writeError(w, http.StatusBadRequest, "invalid dashboard preview request")
			return
		}
		// Private dashboard capability only; never enable payload projection
		// via a customer API key or public API alias.
		privateDigest, allowed := dashboardHistoryKeyDigest(r)
		if !allowed || privateDigest != digest || (r.URL.Path != "/api/v1/events/" && r.URL.Path != privateHistoryV2Base+"events/") {
			writeStoreError(w, errAuthorization)
			return
		}
		options.dashboardPreview = true
	}
	if invalid != nil {
		writeJSON(w, http.StatusBadRequest, invalid)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	page, err := a.reads.list(ctx, digest, options)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	if page.Count > options.offset && page.Count-options.offset > options.limit {
		page.Next = eventPageLink(r.URL, options.limit, options.offset+options.limit)
	}
	if options.offset > 0 {
		page.Previous = eventPageLink(r.URL, options.limit, max(0, options.offset-options.limit))
	}
	writeJSON(w, http.StatusOK, page)
}

func parseEventList(query url.Values) (eventListOptions, map[string]string) {
	options := eventListOptions{
		status: query.Get("status"), eventType: query.Get("event_type"), endpoint: query.Get("endpoint"),
		origin: query.Get("origin"), search: strings.TrimSpace(query.Get("q")), limit: 50,
	}
	options.sourceID = query.Get("source_id")
	options.idempotencyKey = query.Get("idempotency_key")
	if strings.ContainsRune(options.idempotencyKey, 0) || !utf8.ValidString(options.idempotencyKey) ||
		utf8.RuneCountInString(options.idempotencyKey) > 255 {
		return options, map[string]string{"idempotency_key": "Invalid idempotency key."}
	}
	if options.sourceID != "" && !uuidPattern.MatchString(options.sourceID) {
		return options, map[string]string{"source_id": "Invalid source UUID."}
	}
	switch options.status {
	case "", "pending", "delivering", "delivered", "failed", "held_for_credits", "expired_for_credits":
	default:
		return options, map[string]string{"status": "Invalid event status."}
	}
	switch options.origin {
	case "", "api", "replay", "incoming":
	default:
		return options, map[string]string{"origin": "Unknown source type."}
	}
	if options.endpoint != "" && !uuidPattern.MatchString(options.endpoint) {
		return options, map[string]string{"endpoint": "Invalid endpoint UUID."}
	}
	if strings.ContainsRune(options.eventType, 0) || !utf8.ValidString(options.eventType) ||
		utf8.RuneCountInString(options.eventType) > 160 {
		return options, map[string]string{"event_type": "Invalid event type."}
	}
	if strings.ContainsRune(options.search, 0) || !utf8.ValidString(options.search) ||
		utf8.RuneCountInString(options.search) > 120 {
		return options, map[string]string{"q": "Invalid event search."}
	}
	if uuidPattern.MatchString(options.search) {
		options.eventID = options.search
	}
	if raw := query.Get("http_status"); raw != "" {
		code, err := strconv.Atoi(raw)
		if err != nil || len(raw) != 3 || code < 100 || code > 599 {
			return options, map[string]string{"http_status": "Use an HTTP status between 100 and 599."}
		}
		options.httpStatus = code
	}
	if raw := query.Get("http_class"); raw != "" {
		if options.httpStatus != 0 || (raw != "2xx" && raw != "5xx") {
			return options, map[string]string{"http_class": "Choose 2xx or 5xx without an exact status."}
		}
		if raw == "2xx" {
			options.httpStatus = -2
		} else {
			options.httpStatus = -5
		}
	}
	if raw := query.Get("from_date"); raw != "" {
		day, err := time.Parse(time.DateOnly, raw)
		if err != nil || day.Year() < 1 {
			return options, map[string]string{"from_date": "Use YYYY-MM-DD."}
		}
		options.from = &day
	}
	if raw := query.Get("to_date"); raw != "" {
		day, err := time.Parse(time.DateOnly, raw)
		if err != nil || day.Year() < 1 {
			return options, map[string]string{"to_date": "Use YYYY-MM-DD."}
		}
		until := day.AddDate(0, 0, 1)
		options.until = &until
	}
	if limit, err := strconv.ParseInt(query.Get("limit"), 10, 64); err == nil && limit > 0 {
		options.limit = min(200, limit)
	}
	if offset, err := strconv.ParseInt(query.Get("offset"), 10, 64); err == nil && offset >= 0 {
		options.offset = offset
	}
	return options, nil
}

func eventPageLink(request *url.URL, limit, offset int64) *string {
	params := request.Query()
	params.Set("limit", strconv.FormatInt(limit, 10))
	if offset == 0 {
		params.Del("offset")
	} else {
		params.Set("offset", strconv.FormatInt(offset, 10))
	}
	link := request.EscapedPath() + "?" + params.Encode()
	return &link
}

func (s postgresStore) list(ctx context.Context, digest [32]byte, options eventListOptions) (eventListPage, error) {
	return queryEventList(ctx, s.db, digest, options)
}

func queryEventList(ctx context.Context, db eventDetailQuerier, digest [32]byte, options eventListOptions) (eventListPage, error) {
	var page eventListPage
	var err error
	if productionHistory(db) {
		if options.projectExport || options.dashboardPreview {
			return eventListPage{}, errAuthorization
		}
		err = db.QueryRow(ctx, `SELECT * FROM hookstride_data.api_event_list($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)`, digest[:], options.status, options.eventType,
			options.endpoint, options.origin, options.search, options.eventID, options.httpStatus,
			options.from, options.until, options.limit, options.offset, options.export, options.sourceID, options.idempotencyKey,
		).Scan(&page.Count, &page.Results)
	} else {
		err = db.QueryRow(ctx, eventListSQL, digest[:], options.status, options.eventType,
			options.endpoint, options.origin, options.search, options.eventID, options.httpStatus,
			options.from, options.until, options.limit, options.offset, options.export, options.sourceID, options.idempotencyKey, options.projectExport, options.dashboardPreview,
		).Scan(&page.Count, &page.Results)
	}
	if errors.Is(err, pgx.ErrNoRows) {
		return eventListPage{}, errAuthorization
	}
	return page, err
}
