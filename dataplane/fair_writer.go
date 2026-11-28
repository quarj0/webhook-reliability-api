package main

import (
	"context"
	"sync"
)

type writerWaiter struct {
	project string
	ready chan struct{}
	granted bool
}

// Bounded per-process intake scheduler. Choose the oldest waiting project
// other than the last served when possible, preserving FIFO within a project.
type fairWriter struct {
	mu sync.Mutex
	capacity, maxWaiting, active int
	last string
	waiting []*writerWaiter
}

func (f *fairWriter) dispatch() {
	for f.active < f.capacity && len(f.waiting) > 0 {
		index := 0
		for i, w := range f.waiting {
			if w.project != f.last {
				index = i
				break
			}
		}
		w := f.waiting[index]
		f.waiting = append(f.waiting[:index], f.waiting[index+1:]...)
		f.active++
		f.last = w.project
		w.granted = true
		close(w.ready)
	}
}

func (f *fairWriter) acquire(ctx context.Context, project string) func() {
	if ctx.Err() != nil {
		return nil
	}
	w := &writerWaiter{project: project, ready: make(chan struct{})}
	f.mu.Lock()
	if len(f.waiting) >= f.maxWaiting {
		f.mu.Unlock()
		return nil
	}
	f.waiting = append(f.waiting, w)
	f.dispatch()
	f.mu.Unlock()
	select {
	case <-w.ready:
		if ctx.Err() == nil {
			return sync.OnceFunc(f.release)
		}
	case <-ctx.Done():
	}
	f.mu.Lock()
	if w.granted {
		f.active--
	} else {
		for i, candidate := range f.waiting {
			if candidate == w {
				f.waiting = append(f.waiting[:i], f.waiting[i+1:]...)
				break
			}
		}
	}
	f.dispatch()
	f.mu.Unlock()
	return nil
}

func (f *fairWriter) release() {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.active--
	f.dispatch()
}
