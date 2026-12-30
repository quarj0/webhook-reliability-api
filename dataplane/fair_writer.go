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

type writerProject struct {
	active int
	lastServed uint64
}

// Least-recently-served project wins, with FIFO within each project.
// State is bounded by the admitted and queued requests, not tenant count.
type fairWriter struct {
	mu sync.Mutex
	capacity, maxWaiting, active int
	perProject, maxWaitingPerProject int
	sequence uint64
	projects map[string]*writerProject
	waiting []*writerWaiter
}

func (f *fairWriter) remove(index int) {
	copy(f.waiting[index:], f.waiting[index+1:])
	f.waiting[len(f.waiting)-1] = nil
	f.waiting = f.waiting[:len(f.waiting)-1]
}

func (f *fairWriter) clean(project string) {
	if f.projects[project].active != 0 {
		return
	}
	for _, w := range f.waiting {
		if w.project == project {
			return
		}
	}
	delete(f.projects, project)
}

func (f *fairWriter) dispatch() {
	for f.active < f.capacity && len(f.waiting) > 0 {
		index := -1
		for i, w := range f.waiting {
			state := f.projects[w.project]
			if f.perProject > 0 && state.active >= f.perProject { continue }
			if index < 0 || state.lastServed < f.projects[f.waiting[index].project].lastServed { index = i }
		}
		if index < 0 { return }
		w := f.waiting[index]
		f.remove(index)
		f.active++
		f.sequence++
		state := f.projects[w.project]
		state.active++
		state.lastServed = f.sequence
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
	// A full queue of capped projects must not reject an unrelated
	// project when a global slot is free. dispatch maintains the
	// invariant that no existing eligible waiter can use a free slot.
	state := f.projects[project]
	if f.active < f.capacity && (f.perProject == 0 || state == nil || state.active < f.perProject) {
		if f.projects == nil { f.projects = make(map[string]*writerProject) }
		if state == nil { state = &writerProject{}; f.projects[project] = state }
		f.active++
		f.sequence++
		state.active++
		state.lastServed = f.sequence
		f.mu.Unlock()
		if ctx.Err() != nil { f.release(project); return nil }
		return sync.OnceFunc(func(){ f.release(project) })
	}
	if len(f.waiting) >= f.maxWaiting {
		f.mu.Unlock()
		return nil
	}
	if f.maxWaitingPerProject > 0 {
		waiting := 0
		for _, pending := range f.waiting { if pending.project == project { waiting++ } }
		if waiting >= f.maxWaitingPerProject { f.mu.Unlock(); return nil }
	}
	if f.projects == nil {
		f.projects = make(map[string]*writerProject)
	}
	if f.projects[project] == nil {
		f.projects[project] = &writerProject{}
	}
	f.waiting = append(f.waiting, w)
	f.dispatch()
	f.mu.Unlock()
	select {
	case <-w.ready:
		if ctx.Err() == nil {
			return sync.OnceFunc(func() { f.release(project) })
		}
	case <-ctx.Done():
	}
	f.mu.Lock()
	if w.granted {
		f.active--
		f.projects[project].active--
	} else {
		for i, candidate := range f.waiting {
			if candidate == w {
				f.remove(i)
				break
			}
		}
	}
	f.clean(project)
	f.dispatch()
	f.mu.Unlock()
	return nil
}

func (f *fairWriter) release(project string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.active--
	f.projects[project].active--
	f.clean(project)
	f.dispatch()
}
