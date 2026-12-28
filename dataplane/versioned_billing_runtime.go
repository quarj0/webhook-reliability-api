package main

import (
	"context"
	"errors"
	"net/url"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// These are restricted service connection identities, not plan feature flags.
type billingRuntimeConfig struct {
	routerDSN, outboundDSN, inboundDSN string
	privateListenerDSN, privateWriterDSN string
	target, manifest                  string
}

type billingDatabaseIdentity struct {
	database string
	oid      uint32
	address  string
	port     int
	systemDigest string
	target string
}

func readBillingDatabaseIdentity(ctx context.Context, db *pgxpool.Pool) (billingDatabaseIdentity, error) {
	var id billingDatabaseIdentity
	err := db.QueryRow(ctx, `
		SELECT database_name,database_oid,server_address,server_port,system_identifier_sha256,target_id::text
		FROM hookstride_data.versioned_billing_connection_identity()`).Scan(&id.database,&id.oid,&id.address,&id.port,&id.systemDigest,&id.target)
	return id,err
}

type commissionedBillingRuntime struct {
	legacy,router, outbound, inbound *pgxpool.Pool
	target, manifest          string
	routerUntil, outboundUntil, inboundUntil atomic.Int64
	private *privateControlStore
}

func (r *commissionedBillingRuntime) Close() {
	if r.private != nil { r.private.reader.Close(); r.private.writer.Close() }
	for _, db := range []*pgxpool.Pool{r.legacy,r.router,r.outbound,r.inbound} {
		if db != nil {
			db.Close()
		}
	}
}

func (r *commissionedBillingRuntime) refresh(ctx context.Context) error {
	var result error
	if r.private != nil { _ = r.private.observeRoles(ctx) }
	// Even an idle base reader is an actual pinned service, not inferred
	// from the router or writer credentials. Probe its physical connection
	// independently of the three mandatory writer heartbeat renewals.
	baseCtx, cancelBase := context.WithTimeout(ctx, 3*time.Second)
	if r.legacy == nil || r.legacy.Ping(baseCtx) != nil {
		result = errors.New("versioned billing base receipt unavailable")
	}
	cancelBase()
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

func strictBillingTLS(cfg *pgx.ConnConfig) bool {
	tls := cfg.TLSConfig
	if tls==nil || tls.InsecureSkipVerify || tls.RootCAs==nil ||
		tls.ServerName!=cfg.Host || len(cfg.Fallbacks)!=0 {
		return false
	}
	// Require explicit canonical URL connection parameters, not ambient
	// PGSSLMODE/PGSSLROOTCERT/PGSERVICE or a fallback host. Never log this URL.
	u,err:=url.Parse(cfg.ConnString())
	if err!=nil || (u.Scheme!="postgresql" && u.Scheme!="postgres") ||
		u.User==nil || u.Fragment!="" || u.Hostname()!=cfg.Host ||
		u.Port()!=strconv.Itoa(int(cfg.Port)) || strings.TrimPrefix(u.Path,"/")!=cfg.Database ||
		u.User.Username()!=cfg.User || strings.Contains(u.Host,",") {
		return false
	}
	password,present:=u.User.Password()
	if !present || password=="" { return false }
	q,err:=url.ParseQuery(u.RawQuery)
	if err!=nil || len(q["sslmode"])!=1 || q.Get("sslmode")!="verify-full" ||
		len(q["sslrootcert"])!=1 || !filepath.IsAbs(q.Get("sslrootcert")) {
		return false
	}
	for name,values:=range q {
		if len(values)!=1 { return false }
		switch name {
		case "sslmode","sslrootcert","connect_timeout","application_name":
		default:return false
		}
	}
	return true
}

func sameBillingTLS(base, candidate *pgx.ConnConfig) bool {
	if !strictBillingTLS(base) || !strictBillingTLS(candidate) ||
		base.Host!=candidate.Host || base.Port!=candidate.Port || base.Database!=candidate.Database ||
		!base.TLSConfig.RootCAs.Equal(candidate.TLSConfig.RootCAs) {
		return false
	}
	for key,value:=range candidate.RuntimeParams {
		if key!="application_name" || len(value)>64 {
			return false
		}
	}
	return true
}

func verifyBillingPhysicalConnection(ctx context.Context, conn *pgx.Conn, expected billingDatabaseIdentity) error {
	var got billingDatabaseIdentity
	err:=conn.QueryRow(ctx,`
		SELECT database_name,database_oid,server_address,server_port,system_identifier_sha256,target_id::text
		FROM hookstride_data.versioned_billing_connection_identity()`).Scan(
			&got.database,&got.oid,&got.address,&got.port,&got.systemDigest,&got.target)
	if err!=nil || got!=expected {
		return errors.New("versioned billing physical connection differs")
	}
	return nil
}

func pinBillingPool(cfg *pgxpool.Config, expected billingDatabaseIdentity) {
	after,before:=cfg.AfterConnect,cfg.BeforeAcquire
	cfg.AfterConnect=func(ctx context.Context, conn *pgx.Conn) error {
		if after!=nil {
			if err:=after(ctx,conn);err!=nil { return err }
		}
		return verifyBillingPhysicalConnection(ctx,conn,expected)
	}
	cfg.BeforeAcquire=func(ctx context.Context, conn *pgx.Conn) bool {
		return (before==nil || before(ctx,conn)) && verifyBillingPhysicalConnection(ctx,conn,expected)==nil
	}
}

func openCommissionedBillingRuntime(ctx context.Context, base *pgxpool.Pool, config billingRuntimeConfig) (*commissionedBillingRuntime,error) {
	if !uuidPattern.MatchString(config.target) || !validBillingManifest(config.manifest) {
		return nil,errors.New("versioned billing target or manifest unavailable")
	}
	baseConfig:=base.Config().ConnConfig
	if !strictBillingTLS(baseConfig) { return nil,errors.New("versioned billing requires pinned verify-full TLS") }
	for key,value:=range baseConfig.RuntimeParams {
		switch key {
		case "synchronous_commit":
			if value!="on" { return nil,errors.New("versioned billing connection durability differs") }
		case "hookstride.delivery_wakeup":
			if value!="on" { return nil,errors.New("versioned billing connection durability differs") }
		case "application_name":
			if len(value)>64 { return nil,errors.New("versioned billing connection metadata differs") }
		default:
			return nil,errors.New("versioned billing connection routing parameters unavailable")
		}
	}
	expected,err:=readBillingDatabaseIdentity(ctx,base)
	if err!=nil || expected.target!=config.target || !validBillingManifest(expected.systemDigest) {
		return nil,errors.New("versioned billing database identity unavailable")
	}
	r:=&commissionedBillingRuntime{target:config.target,manifest:config.manifest}
	ok:=false
	defer func(){ if !ok { r.Close() } }()
	users:=map[string]bool{}
	guardedLegacy:=base.Config()
	pinBillingPool(guardedLegacy,expected)
	r.legacy,err=pgxpool.NewWithConfig(ctx,guardedLegacy)
	if err!=nil { return nil,errors.New("versioned legacy connection proof unavailable") }
	if err:=r.legacy.Ping(ctx);err!=nil { return nil,errors.New("versioned legacy identity unavailable") }
	for _,entry:=range []struct{dsn string; dst **pgxpool.Pool}{
		{config.routerDSN,&r.router},{config.outboundDSN,&r.outbound},{config.inboundDSN,&r.inbound},
	} {
		cfg,err:=pgxpool.ParseConfig(entry.dsn)
		if entry.dsn=="" || err!=nil || cfg.ConnConfig.User==baseConfig.User || users[cfg.ConnConfig.User] ||
			!sameBillingTLS(baseConfig,cfg.ConnConfig) {
			return nil,errors.New("versioned billing role database differs")
		}
		users[cfg.ConnConfig.User]=true
		cfg.MaxConns=4
		if cfg.ConnConfig.RuntimeParams==nil { cfg.ConnConfig.RuntimeParams=map[string]string{} }
		cfg.ConnConfig.RuntimeParams["synchronous_commit"]="on"
		pinBillingPool(cfg,expected)
		pool,err:=pgxpool.NewWithConfig(ctx,cfg)
		if err!=nil { return nil,errors.New("versioned billing role connection unavailable") }
		*entry.dst=pool
		got,err:=readBillingDatabaseIdentity(ctx,pool)
		if err!=nil || got!=expected {
			return nil,errors.New("versioned billing role database identity differs")
		}
	}
	// The separately commissioned private audience cannot widen the ordinary
	// API role. Missing private authority leaves only that route unavailable,
	// not existing funded delivery or the legacy public compatibility path.
	if config.privateListenerDSN!="" || config.privateWriterDSN!="" {
		r.private,_=openPrivateControlStore(ctx,baseConfig,expected,config,users)
	}
	if err:=r.refresh(ctx);err!=nil { return nil,err }
	if err:=r.ready();err!=nil { return nil,err }
	ok=true
	return r,nil
}

func openPrivateControlStore(ctx context.Context,base *pgx.ConnConfig,expected billingDatabaseIdentity,config billingRuntimeConfig,used map[string]bool) (*privateControlStore,error) {
    store:=&privateControlStore{target:config.target,manifest:config.manifest}
    ok:=false
    defer func(){if !ok {if store.reader!=nil {store.reader.Close()};if store.writer!=nil {store.writer.Close()}}}()
    identities:=map[string]bool{}
    for _,entry:=range []struct{dsn string; dst **pgxpool.Pool}{
        {config.privateListenerDSN,&store.reader},{config.privateWriterDSN,&store.writer},
    } {
        cfg,err:=pgxpool.ParseConfig(entry.dsn)
        if entry.dsn=="" || err!=nil || cfg.ConnConfig.User==base.User || used[cfg.ConnConfig.User] ||
            identities[cfg.ConnConfig.User] || !sameBillingTLS(base,cfg.ConnConfig) {
            return nil,errors.New("private billing service identities unavailable")
        }
        identities[cfg.ConnConfig.User]=true
        cfg.MaxConns=4
        if cfg.ConnConfig.RuntimeParams==nil {cfg.ConnConfig.RuntimeParams=map[string]string{}}
        cfg.ConnConfig.RuntimeParams["synchronous_commit"]="on"
        pinBillingPool(cfg,expected)
        pool,err:=pgxpool.NewWithConfig(ctx,cfg)
        if err!=nil {return nil,errors.New("private billing service unavailable")}
        *entry.dst=pool
    }
    // The acquisition hook independently checks every physical connection.
    // Temporary commissioning/lease failure is recoverable without restart.
    _=store.observeRoles(ctx)
    ok=true
    return store,nil
}

func (s privateControlStore) observeRoles(ctx context.Context) error {
    // Role receipts only establish actual restricted connection identity.
    // They cannot stand in for the live signed private listener command.
    for _,entry:=range []struct{db *pgxpool.Pool; kind string}{
        {s.reader,"private_control_listener"},{s.writer,"private_control_writer"},
    } {
        request,cancel:=context.WithTimeout(ctx,2*time.Second)
        var target,manifest string
        var until time.Time
        err:=entry.db.QueryRow(request,"SELECT target_id::text,runtime_manifest_digest,commissioning_until FROM hookstride_data.versioned_private_control_role_state($1)",entry.kind).Scan(&target,&manifest,&until)
        cancel()
        if err!=nil || target!=s.target || manifest!=s.manifest || !until.After(time.Now()) {
            return errors.New("private billing role receipt unavailable")
        }
    }
    return nil
}
