package main

import (
	"context"
	"errors"
	"os"
	"strconv"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type deliveryObservation struct {
	attempt int
	claim   time.Duration
	commit  time.Duration
}

func deliveryNotificationsEnabled() bool {
	return os.Getenv("HOOKSTRIDE_GO_DELIVERY_WAKEUP") == "1"
}

func configuredDeliveryParallelism() (int, error) {
	raw := os.Getenv("HOOKSTRIDE_GO_DELIVERY_PARALLELISM")
	if raw == "" {
		return deliveryParallelism, nil
	}
	n, err := strconv.Atoi(raw)
	if err != nil || n < 1 || n > 32 {
		return 0, errors.New("delivery parallelism must be between 1 and 32")
	}
	return n, nil
}

// Broadcast to all sleeping slots. A notification carries no event data;
// each slot still uses the existing scoped, leased database claim.
type deliveryWakeups struct {
	mu sync.Mutex
	ch chan struct{}
}

func newDeliveryWakeups() *deliveryWakeups {
	return &deliveryWakeups{ch: make(chan struct{})}
}

func (w *deliveryWakeups) next() <-chan struct{} {
	w.mu.Lock()
	defer w.mu.Unlock()
	return w.ch
}

func (w *deliveryWakeups) signal() {
	w.mu.Lock()
	defer w.mu.Unlock()
	close(w.ch)
	w.ch = make(chan struct{})
}

func listenDeliveryWakeups(ctx context.Context, pool *pgxpool.Pool, wake *deliveryWakeups) {
	for ctx.Err() == nil {
		// A dedicated session avoids occupying a pooled delivery slot and
		// preserves LISTEN state. Polling works even if LISTEN is unavailable.
		connectCtx, cancel := context.WithTimeout(ctx, 3*time.Second)
		conn, err := pgx.ConnectConfig(connectCtx, pool.Config().ConnConfig.Copy())
		if err == nil {
			_, err = conn.Exec(connectCtx, "LISTEN hookstride_delivery_ready")
		}
		cancel()
		if err == nil {
			wake.signal() // Recheck durable work after connecting/reconnecting.
			for ctx.Err() == nil {
				if _, err = conn.WaitForNotification(ctx); err != nil {
					break
				}
				wake.signal()
			}
		}
		if conn != nil {
			closeCtx, closeCancel := context.WithTimeout(context.Background(), time.Second)
			_ = conn.Close(closeCtx)
			closeCancel()
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(time.Second):
		}
	}
}
