package main

import (
	"context"
	"errors"
	"strings"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// These are restricted service connection identities, not plan feature flags.
type billingRuntimeConfig struct {
	routerDSN, outboundDSN, inboundDSN string
	target, manifest                  string
}

type billingDatabaseIdentity struct {
	database string
	oid      uint32
	address  string
	port     int
}

func readBillingDatabaseIdentity(ctx context.Context, db *pgxpool.Pool) (billingDatabaseIdentity, error) {
	var id billingDatabaseIdentity
	err := db.QueryRow(ctx, `
		SELECT pg_catalog.current_database(),oid,
		       coalesce(pg_catalog.inet_server_addr()::text,'local'),coalesce(pg_catalog.inet_server_port(),0)
		FROM pg_catalog.pg_database WHERE datname=pg_catalog.current_database()`).Scan(&id.database,&id.oid,&id.address,&id.port)
	return id,err
}

type commissionedBillingRuntime struct {
	router, outbound, inbound *pgxpool.Pool
	target, manifest          string
	routerUntil, outboundUntil, inboundUntil atomic.Int64
}

func (r *commissionedBillingRuntime) Close() {
	for _, db := range []*pgxpool.Pool{r.router,r.outbound,r.inbound} {
		if db != nil {
			db.Close()
		}
	}
}

func (r *commissionedBillingRuntime) refresh(ctx context.Context) error {
	var result error
	for _, entry := range []struct{
		db *pgxpool.Pool
		kind string
		until *atomic.Int64
	}{
		{r.router,"router",&r.routerUntil},
		{r.outbound,"outbound",&r.outboundUntil},
		{r.inbound,"inbound",&r.inboundUntil},
	} {
		// An unavailable writer must not prevent healthy separate roles from
		// renewing their own bounded receipts.
		request, cancel := context.WithTimeout(ctx,3*time.Second)
		var until time.Time
		var err error
		if entry.kind=="router" {
			err=entry.db.QueryRow(request,`
				SELECT hookstride_data.versioned_billing_router_heartbeat($1::uuid,$2)`,
				r.target,r.manifest).Scan(&until)
		} else {
			err=entry.db.QueryRow(request,`
				SELECT hookstride_data.versioned_billing_role_heartbeat($1,$2::uuid,$3)`,
				entry.kind,r.target,r.manifest).Scan(&until)
		}
		cancel()
		if err != nil || !until.After(time.Now()) || until.After(time.Now().Add(120*time.Second)) {
			result=errors.New("versioned billing role receipt unavailable")
			continue
		}
		entry.until.Store(until.UnixNano())
	}
	return result
}

func (r *commissionedBillingRuntime) ready() error {
	now:=time.Now().UnixNano()
	if r.routerUntil.Load()<=now || r.outboundUntil.Load()<=now || r.inboundUntil.Load()<=now {
		return errors.New("versioned billing runtime unavailable")
	}
	return nil
}

func (r *commissionedBillingRuntime) maintain(ctx context.Context) {
	ticker:=time.NewTicker(15*time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			// No credentials/provider data in logs; acceptance SQL still checks
			// the exact fresh persisted role receipt before returning success.
			_ = r.refresh(ctx)
		}
	}
}

func validBillingManifest(s string) bool {
	if len(s)!=64 { return false }
	for _,c:=range s {
		if !strings.ContainsRune("0123456789abcdef",c) { return false }
	}
	return true
}

func openCommissionedBillingRuntime(ctx context.Context, base *pgxpool.Pool, config billingRuntimeConfig) (*commissionedBillingRuntime,error) {
	if !uuidPattern.MatchString(config.target) || !validBillingManifest(config.manifest) {
		return nil,errors.New("versioned billing target or manifest unavailable")
	}
	expected,err:=readBillingDatabaseIdentity(ctx,base)
	if err!=nil { return nil,errors.New("versioned billing database identity unavailable") }
	r:=&commissionedBillingRuntime{target:config.target,manifest:config.manifest}
	ok:=false
	defer func(){ if !ok { r.Close() } }()
	users:=map[string]bool{}
	baseConfig:=base.Config().ConnConfig
	for _,entry:=range []struct{dsn string; dst **pgxpool.Pool}{
		{config.routerDSN,&r.router},{config.outboundDSN,&r.outbound},{config.inboundDSN,&r.inbound},
	} {
		cfg,err:=pgxpool.ParseConfig(entry.dsn)
		if entry.dsn=="" || err!=nil || cfg.ConnConfig.User==baseConfig.User || users[cfg.ConnConfig.User] ||
			cfg.ConnConfig.Host!=baseConfig.Host || cfg.ConnConfig.Port!=baseConfig.Port ||
			cfg.ConnConfig.Database!=baseConfig.Database {
			return nil,errors.New("versioned billing role database differs")
		}
		users[cfg.ConnConfig.User]=true
		cfg.MaxConns=4
		if cfg.ConnConfig.RuntimeParams==nil { cfg.ConnConfig.RuntimeParams=map[string]string{} }
		cfg.ConnConfig.RuntimeParams["synchronous_commit"]="on"
		pool,err:=pgxpool.NewWithConfig(ctx,cfg)
		if err!=nil { return nil,errors.New("versioned billing role connection unavailable") }
		*entry.dst=pool
		got,err:=readBillingDatabaseIdentity(ctx,pool)
		if err!=nil || got!=expected {
			return nil,errors.New("versioned billing role database identity differs")
		}
	}
	if err:=r.refresh(ctx);err!=nil { return nil,err }
	if err:=r.ready();err!=nil { return nil,err }
	ok=true
	return r,nil
}
