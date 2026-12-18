// Command soak offers a bounded, synthetic, open-loop workload and records
// every outcome to disk. It deliberately never retries a request.
package main

import (
	"bytes"
	"context"
	"encoding/csv"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"regexp"
	"strconv"
	"sync"
	"sync/atomic"
	"time"
)

type tenant struct {
	Project     string `json:"project"`
	Destination string `json:"destination"`
	Key         string `json:"key"`
	Count       int64  `json:"count"`
}
type manifest struct {
	Run             string   `json:"run"`
	DurationSeconds int      `json:"duration_seconds"`
	Projects        []tenant `json:"projects"`
}

var uuid = regexp.MustCompile("^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$")
var runID = regexp.MustCompile("^[a-z0-9-]{8,40}$")

func validate(m manifest) error {
	if !runID.MatchString(m.Run) || m.DurationSeconds < 1 || m.DurationSeconds > 86400 || len(m.Projects) < 1 || len(m.Projects) > 1000 {
		return errors.New("invalid run ID, duration or project count")
	}
	seen, keys := map[string]bool{}, map[string]bool{}
	var total int64
	for _, p := range m.Projects {
		if !uuid.MatchString(p.Project) || !uuid.MatchString(p.Destination) || len(p.Key) < 16 || len(p.Key) > 512 || seen[p.Project] || keys[p.Key] || p.Count < 1 || p.Count > 10000000 || p.Count > int64(m.DurationSeconds)*10000 {
			return errors.New("invalid or repeated synthetic project/key, or invalid count/rate")
		}
		seen[p.Project], keys[p.Key] = true, true
		total += p.Count
	}
	if total > 1000000000 {
		return errors.New("workload exceeds one billion offers")
	}
	return nil
}

// Only literal loopback origins with an explicit port are allowed. This
// prevents DNS rebinding, accidental public targeting and redirect escapes.
func origin(s string) (string, error) {
	u, err := url.Parse(s)
	if err != nil || u.Scheme != "http" || u.User != nil || u.Port() == "" || (u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.Fragment != "" {
		return "", errors.New("expected an explicit HTTP loopback origin")
	}
	ip := net.ParseIP(u.Hostname())
	if ip == nil || !ip.IsLoopback() {
		return "", errors.New("only literal loopback is permitted")
	}
	return "http://" + u.Host + "/api/v1/events/", nil
}

type offer struct {
	p   int
	seq int64
	due time.Time
}
type outcome struct {
	offer
	status              int
	kind, id            string
	scheduledUS, httpUS int64
}
type counters struct{ offered, accepted, missed, rejected, uncertain atomic.Int64 }

func dueOffset(duration time.Duration, seq, count int64, project int) time.Duration {
	// Spread small projects over the entire test, and stagger projects that
	// have equal rates. Floating-point rounding is negligible at nanosecond
	// resolution over the explicitly bounded 24-hour test.
	phase := float64(project%997+1) / 998
	return time.Duration(float64(duration) * (float64(seq) + phase) / float64(count))
}
func key(m manifest, o offer) string { return fmt.Sprintf("soak-%s-%d", m.Run, o.seq) }
func send(ctx context.Context, c *http.Client, target string, m manifest, o offer) outcome {
	p := m.Projects[o.p]
	result := outcome{offer: o, kind: "transport_error"}
	start := time.Now()
	if start.Sub(o.due) > time.Second {
		result.kind = "generator_missed"
		result.scheduledUS = start.Sub(o.due).Microseconds()
		return result
	}
	body, _ := json.Marshal(map[string]any{"endpoint": p.Destination, "event_type": "fixture.soak", "payload": map[string]any{"run": m.Run, "sequence": o.seq}})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, target, bytes.NewReader(body))
	if err == nil {
		req.Header.Set("Authorization", "Bearer "+p.Key)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key", key(m, o))
		// Disable Transport replay of a body on a reused connection.
		req.GetBody = nil
		resp, e := c.Do(req)
		if e == nil {
			result.status = resp.StatusCode
			raw, readErr := io.ReadAll(io.LimitReader(resp.Body, 65537))
			resp.Body.Close()
			if readErr == nil && len(raw) <= 65536 {
				if resp.StatusCode == 201 {
					var event struct {
						ID string `json:"id"`
					}
					if json.Unmarshal(raw, &event) == nil && uuid.MatchString(event.ID) {
						result.kind, result.id = "accepted", event.ID
					} else {
						result.kind = "invalid_ack"
					}
				} else if resp.StatusCode == 429 || resp.StatusCode == 503 {
					var problem struct {
						Code string `json:"code"`
					}
					if json.Unmarshal(raw, &problem) == nil && resp.Header.Get("Retry-After") != "" &&
						((resp.StatusCode == 429 && (problem.Code == "PROJECT_RATE_LIMIT" || problem.Code == "PROJECT_CONCURRENCY_LIMIT")) ||
							(resp.StatusCode == 503 && problem.Code == "SERVICE_BUSY")) {
						result.kind = "rejected"
					} else {
						result.kind = "unexpected_http"
					}
				} else {
					result.kind = "unexpected_http"
				}
			} else {
				result.kind = "invalid_response"
			}
		}
	}
	result.scheduledUS = time.Since(o.due).Microseconds()
	result.httpUS = time.Since(start).Microseconds()
	return result
}

func run(ctx context.Context, m manifest, target string, workers, queueSize int, output io.Writer) error {
	if err := validate(m); err != nil {
		return err
	}
	if workers < 1 || workers > 2048 || queueSize < 1 || queueSize > 65536 {
		return errors.New("invalid worker/queue bound")
	}
	endpoint, err := origin(target)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	transport := &http.Transport{MaxIdleConns: workers, MaxIdleConnsPerHost: workers, MaxConnsPerHost: workers}
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, Timeout: 10 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	jobs := make(chan offer, queueSize)
	results := make(chan outcome, queueSize)
	totals := make([]counters, len(m.Projects))
	journalDone := make(chan error, 1)
	go func() {
		w := csv.NewWriter(output)
		w.Comma = '\t'
		err := w.Write([]string{"project", "destination", "idempotency_key", "status", "outcome", "event_id", "scheduled_us", "http_us"})
		n := 0
		for r := range results {
			if err == nil {
				p := m.Projects[r.p]
				err = w.Write([]string{p.Project, p.Destination, key(m, r.offer), strconv.Itoa(r.status), r.kind, r.id, strconv.FormatInt(r.scheduledUS, 10), strconv.FormatInt(r.httpUS, 10)})
				n++
				if n%4096 == 0 {
					w.Flush()
					if err == nil {
						err = w.Error()
					}
				}
				if err != nil {
					cancel()
				}
			}
		}
		w.Flush()
		if err == nil {
			err = w.Error()
		}
		journalDone <- err
	}()
	record := func(r outcome) {
		c := &totals[r.p]
		switch r.kind {
		case "accepted":
			c.accepted.Add(1)
		case "generator_missed":
			c.missed.Add(1)
		case "rejected":
			c.rejected.Add(1)
		default:
			c.uncertain.Add(1)
		}
		// Backpressure from a stalled journal must be visible as generator delay;
		// never discard outcomes or claim success after a writer error.
		results <- r
	}
	var consumers sync.WaitGroup
	for i := 0; i < workers; i++ {
		consumers.Add(1)
		go func() {
			defer consumers.Done()
			for o := range jobs {
				record(send(ctx, client, endpoint, m, o))
			}
		}()
	}
	start := time.Now().Add(250 * time.Millisecond)
	duration := time.Duration(m.DurationSeconds) * time.Second
	var producers sync.WaitGroup
	for i, p := range m.Projects {
		producers.Add(1)
		go func(i int, p tenant) {
			defer producers.Done()
			for seq := int64(0); seq < p.Count; seq++ {
				if ctx.Err() != nil {
					return
				}
				due := start.Add(dueOffset(duration, seq, p.Count, i))
				timer := time.NewTimer(time.Until(due))
				select {
				case <-ctx.Done():
					timer.Stop()
					return
				case <-timer.C:
				}
				o := offer{i, seq, due}
				totals[i].offered.Add(1)
				select {
				case jobs <- o:
				default:
					record(outcome{offer: o, kind: "generator_missed", scheduledUS: time.Since(due).Microseconds()})
				}
			}
		}(i, p)
	}
	producers.Wait()
	close(jobs)
	consumers.Wait()
	close(results)
	journalErr := <-journalDone
	failed := ctx.Err() != nil || journalErr != nil
	for i, p := range m.Projects {
		c := &totals[i]
		offered, accepted := c.offered.Load(), c.accepted.Load()
		missed, rejected, uncertain := c.missed.Load(), c.rejected.Load(), c.uncertain.Load()
		fmt.Fprintf(os.Stderr, "project=%s planned=%d offered=%d accepted=%d missed=%d rejected=%d uncertain=%d\n", p.Project, p.Count, offered, accepted, missed, rejected, uncertain)
		if offered != p.Count || accepted != p.Count || missed+rejected+uncertain != 0 {
			failed = true
		}
	}
	if journalErr != nil {
		return errors.New("outcome journal failed; result is invalid")
	}
	if failed {
		return errors.New("strict first-pass acceptance failed; reconcile journal before retrying")
	}
	return nil
}

func main() {
	input := flag.String("manifest", "", "private synthetic project manifest")
	target := flag.String("origin", "", "literal loopback HTTP origin")
	journal := flag.String("journal", "", "new outcome TSV path, or existing journal in verify mode")
	verify := flag.Bool("verify", false, "reconcile a completed journal against a disposable database")
	receiverJournal := flag.String("receiver-journal", "", "signed receiver journal path")
	receive := flag.Bool("receive", false, "run an owned synthetic receiver on loopback")
	listen := flag.String("listen", "127.0.0.1:0", "literal loopback receiver address")
	signingKeys := flag.String("signing-keys", "", "private destination-to-signing-key JSON map")
	workers := flag.Int("workers", 256, "bounded concurrent HTTP workers")
	queue := flag.Int("queue", 4096, "bounded generator and result queue")
	flag.Parse()
	if os.Getenv("HOOKSTRIDE_SYNTHETIC_SOAK") != "1" {
		fmt.Fprintln(os.Stderr, "explicit synthetic soak opt-in required")
		os.Exit(2)
	}
	var err error
	if *receive && *verify {
		err = errors.New("receive and verify are mutually exclusive")
	} else if *receive {
		err = runReceiver(*input, *signingKeys, *receiverJournal, *listen, *workers, *queue)
	} else if *verify {
		err = verifyJournal(*input, *journal, *receiverJournal)
	} else if *receiverJournal != "" {
		err = errors.New("receiver journal requires receive or verify mode")
	} else {
		err = execute(*input, *target, *journal, *workers, *queue)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
func readManifest(input string) (manifest, error) {
	var m manifest
	f, err := os.Open(input)
	if err != nil {
		return m, errors.New("cannot open manifest")
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 || info.Size() > 2<<20 {
		return m, errors.New("manifest must be a private regular file, at most 2 MiB")
	}
	d := json.NewDecoder(f)
	d.DisallowUnknownFields()
	if d.Decode(&m) != nil || d.Decode(new(any)) != io.EOF {
		return m, errors.New("invalid manifest JSON")
	}
	return m, validate(m)
}
func execute(input, target, journal string, workers, queue int) error {
	m, err := readManifest(input)
	if err != nil {
		return err
	}
	if _, err := origin(target); err != nil {
		return err
	}
	if workers < 1 || workers > 2048 || queue < 1 || queue > 65536 {
		return errors.New("invalid worker/queue bound")
	}
	out, err := os.OpenFile(journal, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return errors.New("cannot create new private journal")
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	runErr := run(ctx, m, target, workers, queue, out)
	syncErr := out.Sync()
	closeErr := out.Close()
	if syncErr != nil || closeErr != nil {
		return errors.New("journal persistence failed")
	}
	return runErr
}
