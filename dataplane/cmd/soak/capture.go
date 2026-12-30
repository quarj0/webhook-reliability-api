package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"
)

type captureJob struct {
	receipt receipt
	done    chan bool
}

// A bounded writer acknowledges only after the whole batch is flushed
// and fsynced. Duplicate network deliveries remain distinct records.
func captureWriter(file *os.File, jobs <-chan captureJob, failed chan<- error) {
	w := bufio.NewWriterSize(file, 64*1024)
	var failure error
	for first := range jobs {
		batch := []captureJob{first}
		timer := time.NewTimer(5 * time.Millisecond)
	collect:
		for len(batch) < 256 {
			select {
			case j, ok := <-jobs:
				if !ok {
					break collect
				}
				batch = append(batch, j)
			case <-timer.C:
				break collect
			}
		}
		timer.Stop()
		if failure == nil {
			for _, j := range batch {
				r := j.receipt
				if _, err := fmt.Fprintf(w, "%s\t%s\t%s\t%d\t%s\n", r.project, r.destination, r.run, r.seq, r.id); err != nil {
					failure = err
					break
				}
			}
			if failure == nil {
				failure = w.Flush()
			}
			if failure == nil {
				failure = file.Sync()
			}
		}
		for _, j := range batch {
			j.done <- failure == nil
		}
	}
	failed <- failure
}

func receiverHandler(m manifest, secrets map[string]string, jobs chan<- captureJob, workers int) http.Handler {
	projects := map[string]tenant{}
	for _, p := range m.Projects {
		projects[p.Destination] = p
	}
	slots := make(chan struct{}, workers)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			w.WriteHeader(404)
			return
		}
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			w.WriteHeader(503)
			return
		}
		p, ok := projects[r.Header.Get("X-Webhook-Destination")]
		if !ok {
			w.WriteHeader(401)
			return
		}
		rec, err := signedReceipt(r, p, secrets[p.Destination], m.Run, time.Now())
		if err != nil {
			w.WriteHeader(401)
			return
		}
		job := captureJob{rec, make(chan bool, 1)}
		select {
		case jobs <- job:
		default:
			w.WriteHeader(503)
			return
		}
		select {
		case ok := <-job.done:
			if ok {
				w.WriteHeader(204)
			} else {
				w.WriteHeader(503)
			}
		case <-r.Context().Done():
		}
	})
}

func runReceiver(input, keys, journal, address string, workers, queue int) error {
	m, err := readManifest(input)
	if err != nil {
		return err
	}
	if workers < 1 || workers > 2048 || queue < 1 || queue > 65536 {
		return errors.New("invalid receiver bounds")
	}
	host, _, err := net.SplitHostPort(address)
	if err != nil || !loopback(host) {
		return errors.New("receiver requires a literal loopback listener")
	}
	f, err := os.Open(keys)
	if err != nil {
		return errors.New("cannot open signing key manifest")
	}
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 || info.Size() > 2<<20 {
		f.Close()
		return errors.New("signing keys require a private regular file")
	}
	var secrets map[string]string
	decoder := json.NewDecoder(f)
	err = decoder.Decode(&secrets)
	extra := decoder.Decode(new(any))
	f.Close()
	if err != nil || extra != io.EOF || len(secrets) != len(m.Projects) {
		return errors.New("invalid signing key manifest")
	}
	seen := map[string]bool{}
	for _, p := range m.Projects {
		if seen[p.Destination] || len(secrets[p.Destination]) < 16 || len(secrets[p.Destination]) > 512 {
			return errors.New("invalid or repeated receiver destination")
		}
		seen[p.Destination] = true
	}
	listener, err := net.Listen("tcp", address)
	if err != nil {
		return errors.New("cannot bind synthetic receiver")
	}
	defer listener.Close()
	out, err := os.OpenFile(journal, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return errors.New("cannot create private receiver journal")
	}
	defer out.Close()
	if _, err := fmt.Fprintln(out, strings.Join(receiverHeader, "\t")); err != nil {
		return errors.New("cannot write receiver header")
	}
	if err := out.Sync(); err != nil {
		return errors.New("cannot sync receiver header")
	}
	jobs := make(chan captureJob, queue)
	failed := make(chan error, 1)
	go captureWriter(out, jobs, failed)
	// Close the request server before closing jobs: no handler may enqueue
	// into a closed channel. Shutdown waits for in-flight handlers.
	srv := &http.Server{Handler: receiverHandler(m, secrets, jobs, workers), ReadHeaderTimeout: 2 * time.Second, ReadTimeout: 5 * time.Second, WriteTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 8192}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	serveDone := make(chan error, 1)
	go func() { serveDone <- srv.Serve(listener) }()
	fmt.Fprintln(os.Stdout, "http://"+listener.Addr().String())
	var serveErr error
	select {
	case <-ctx.Done():
	case serveErr = <-serveDone:
	}
	// A blocked disk may stop the receiver, but cannot produce a false 2xx.
	// Wait for all handlers before closing the writer. Operator interruption
	// may require killing the disposable fixture if storage is unresponsive.
	shutdownErr := srv.Shutdown(context.Background())
	close(jobs)
	writerErr := <-failed
	if (serveErr != nil && !errors.Is(serveErr, http.ErrServerClosed)) || shutdownErr != nil || writerErr != nil {
		return errors.New("synthetic receiver did not complete cleanly")
	}
	return nil
}
