package main

import (
	"errors"
	"io"
	"os"
	"path/filepath"
	"sync"
	"syscall"
	"time"
)

// The dedicated private issuer owns this persistent bounded nonce store. An
// exclusive process lock prevents overlapping instances on the same volume.
// Never store a CSR, certificate, credential, or signed command here.
type mtlsIssuerReplay struct {
	path string
	dir  *os.File
	lock *os.File
	mu   sync.Mutex
}

func openMTLSIssuerReplay(path string) (*mtlsIssuerReplay, error) {
	st, err := os.Lstat(path)
	if err != nil || !st.IsDir() || st.Mode().Perm() != 0700 {
		return nil, errors.New("invalid issuer replay storage")
	}
	if owner, ok := st.Sys().(*syscall.Stat_t); !ok || int(owner.Uid) != os.Geteuid() {
		return nil, errors.New("invalid issuer replay storage owner")
	}
	dir, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	lock, err := os.OpenFile(filepath.Join(path, ".issuer.lock"), os.O_CREATE|os.O_RDWR|syscall.O_NOFOLLOW, 0600)
	if err != nil {
		dir.Close()
		return nil, err
	}
	info, err := lock.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm() != 0600 {
		lock.Close()
		dir.Close()
		return nil, errors.New("invalid issuer replay lock")
	}
	if err = syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		lock.Close()
		dir.Close()
		return nil, errors.New("issuer replay storage is already in use")
	}
	return &mtlsIssuerReplay{path: path, dir: dir, lock: lock}, nil
}

func (replay *mtlsIssuerReplay) close() {
	_ = replay.lock.Close()
	_ = replay.dir.Close()
}

func (replay *mtlsIssuerReplay) claim(requestID string, now time.Time) bool {
	if !mtlsIssuerUUID.MatchString(requestID) || requestID == "00000000-0000-0000-0000-000000000000" {
		return false
	}
	replay.mu.Lock()
	defer replay.mu.Unlock()
	// Signed commands expire after 15 seconds, with at most two seconds future
	// tolerance. Persist a longer 60-second replay fence across process restart.
	// Bound both directory inspection and active entries; unknown files fail closed.
	scan, err := os.Open(replay.path)
	if err != nil {
		return false
	}
	entries, err := scan.ReadDir(1026)
	_ = scan.Close()
	if (err != nil && !errors.Is(err, io.EOF)) || len(entries) > 1025 {
		return false
	}
	retained := 0
	for _, entry := range entries {
		if entry.Name() == ".issuer.lock" {
			continue
		}
		if !mtlsIssuerUUID.MatchString(entry.Name()) {
			return false
		}
		info, err := entry.Info()
		if err != nil || !info.Mode().IsRegular() || info.Mode().Perm() != 0600 || info.Size() != 0 {
			return false
		}
		if now.After(info.ModTime().Add(time.Minute)) {
			if err := os.Remove(filepath.Join(replay.path, entry.Name())); err != nil {
				return false
			}
			continue
		}
		retained++
	}
	if retained >= 1024 {
		return false
	}
	// O_EXCL + file and directory sync precede issuing the public leaf. If
	// persistence is uncertain, fail closed and never retry the issuance.
	nonce, err := os.OpenFile(filepath.Join(replay.path, requestID), os.O_WRONLY|os.O_CREATE|os.O_EXCL|syscall.O_NOFOLLOW, 0600)
	if err != nil {
		return false
	}
	synced := nonce.Sync() == nil
	closed := nonce.Close() == nil
	return synced && closed && replay.dir.Sync() == nil
}
