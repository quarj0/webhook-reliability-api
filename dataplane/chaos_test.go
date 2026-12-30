package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"slices"
	"strconv"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestMultiTenantReconciliationAfterProcessKill(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("set HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL to run PostgreSQL chaos tests")
	}
	parsed, err := url.Parse(dsn)
	if err != nil || parsed.Hostname() != "127.0.0.1" || parsed.Path != "/hookstride_data_plane_test" {
		t.Fatal("chaos testing requires a disposable loopback database named hookstride_data_plane_test")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Second)
	defer cancel()
	pool, err := pgxpool.New(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatal(err)
	}
	tenants := []testTenant{
		seedTenant(t, ctx, pool, 50),
		seedTenant(t, ctx, pool, 50),
		seedTenant(t, ctx, pool, 1),
	}

	executable, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	client := &http.Client{Timeout: 7 * time.Second}
	defer client.CloseIdleConnections()
	start := func() (string, func()) {
		t.Helper()
		listener, err := net.Listen("tcp", "127.0.0.1:0")
		if err != nil {
			t.Fatal(err)
		}
		port := listener.Addr().(*net.TCPAddr).Port
		_ = listener.Close()
		var processLog bytes.Buffer
		process := exec.CommandContext(ctx, executable, "-test.run=^TestDataPlaneServerProcess$")
		process.Env = append(os.Environ(), "HOOKSTRIDE_TEST_CHILD=1",
			"HOOKSTRIDE_DATA_PLANE_DATABASE_URL="+dsn, "HOOKSTRIDE_DATA_PLANE_PORT="+strconv.Itoa(port))
		process.Stderr = &processLog
		if err := process.Start(); err != nil {
			t.Fatal(err)
		}
		stop := sync.OnceFunc(func() {
			_ = process.Process.Kill()
			_ = process.Wait()
			client.CloseIdleConnections()
		})
		t.Cleanup(stop)
		base := "http://127.0.0.1:" + strconv.Itoa(port)
		for range 100 {
			resp, err := client.Get(base + "/health/")
			if err == nil {
				resp.Body.Close()
				if resp.StatusCode == 200 {
					return base, stop
				}
			}
			time.Sleep(20 * time.Millisecond)
		}
		stop()
		t.Fatalf("data plane did not start: %s", &processLog)
		return "", nil
	}

	single := func(tenant testTenant, seq int) []byte {
		return fmt.Appendf(nil, `{"endpoint":%q,"event_type":"booking.confirmed","payload":{"sequence":%d}}`, tenant.endpoints[0], seq)
	}
	base, cut := start()

	type acknowledgement struct {
		event  event
		tenant testTenant
	}
	var all []acknowledgement
	var lock sync.Mutex
	var group sync.WaitGroup
	const perTenant = 16
	started := time.Now()
	for _, tenant := range tenants[:2] {
		for seq := range perTenant {
			group.Go(func() {
				status, raw, err := call(client, base, "POST", "/api/v1/events/", tenant.key, strconv.Itoa(seq), single(tenant, seq))
				var record event
				if err != nil || status != 201 || json.Unmarshal(raw, &record) != nil || record.ID == "" {
					t.Errorf("tenant acceptance failed: status=%d error=%v response=%s", status, err, raw)
					return
				}
				lock.Lock()
				all = append(all, acknowledgement{record, tenant})
				lock.Unlock()
			})
		}
	}
	group.Wait()
	if len(all) != 2*perTenant {
		t.Fatal("incomplete acceptances before process kill")
	}
	t.Logf("committed %d tenant-scoped events in %v before kill", len(all), time.Since(started))

	// The sender abandons its response before reading an event ID.
	a := tenants[0]
	conn, err := net.DialTimeout("tcp", base[len("http://"):], time.Second)
	if err != nil {
		t.Fatal(err)
	}
	body := single(a, 99)
	fmt.Fprintf(conn,
		"POST /api/v1/events/ HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\nIdempotency-Key: lost-response\r\nContent-Length: %d\r\nConnection: close\r\n\r\n",
		a.key, len(body))
	if _, err := conn.Write(body); err != nil {
		conn.Close()
		t.Fatal(err)
	}
	var original event
	for range 100 {
		var receipt []byte
		err = pool.QueryRow(ctx, `SELECT result FROM hookstride_data.acceptance_receipts
		    WHERE project_id=$1::uuid AND idempotency_key='lost-response'`,
			a.project).Scan(&receipt)
		if err == nil {
			var items []event
			if err := json.Unmarshal(receipt, &items); err != nil || len(items) != 1 {
				conn.Close()
				t.Fatal("durable receipt was malformed")
			}
			original = items[0]
			break
		}
		time.Sleep(20 * time.Millisecond)
	}
	conn.Close()
	if original.ID == "" {
		t.Fatal("request never reached the durable receipt")
	}

	cut()
	base, stop := start()
	defer stop()
	status, raw, err := call(client, base, "POST", "/api/v1/events/", a.key, "lost-response", body)
	var recovered event
	if err != nil || status != 200 || json.Unmarshal(raw, &recovered) != nil || recovered.ID != original.ID {
		t.Fatalf("lost-response retry returned an unexpected receipt: %d %s %v", status, raw, err)
	}
	all = append(all, acknowledgement{original, a})

	lookup := func(key, id string, expected int) {
		t.Helper()
		status, _, err := call(client, base, "GET", "/api/v1/events/"+id+"/", key, "", nil)
		if err != nil || status != expected {
			t.Fatalf("lookup returned %d, want %d: %v", status, expected, err)
		}
	}
	var ids []string
	for _, ack := range all {
		lookup(ack.tenant.key, ack.event.ID, 200)
		other := tenants[1]
		if ack.tenant.project == other.project {
			other = tenants[0]
		}
		lookup(other.key, ack.event.ID, 404)
		ids = append(ids, ack.event.ID)
	}
	slices.Sort(ids)
	if len(slices.Compact(ids)) != len(all) {
		t.Fatal("event IDs collided across tenants")
	}
	assertUsage := func(tenant testTenant, expected int) {
		t.Helper()
		var accepted, records, queued int
		err := pool.QueryRow(ctx, `
		    SELECT COALESCE((SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid), 0),
		        (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
		        (SELECT count(*) FROM hookstride_data.events e
		         JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id WHERE project_id=$1::uuid)`,
			tenant.project).Scan(&accepted, &records, &queued)
		if err != nil || accepted != expected || records != expected || queued != expected {
			t.Fatalf("usage=%d records=%d outbox=%d want=%d err=%v", accepted, records, queued, expected, err)
		}
	}
	for _, tc := range []struct {
		tenant testTenant
		want   int
	}{
		{tenant: tenants[0], want: perTenant + 1},
		{tenant: tenants[1], want: perTenant},
		{tenant: tenants[2], want: 0},
	} {
		assertUsage(tc.tenant, tc.want)
	}
	fanout := func(first, second string) []byte {
		return fmt.Appendf(nil, `{"endpoints":[%q,%q],"event_type":"booking.confirmed","payload":null}`, first, second)
	}
	assertPost := func(path, key, idem string, body []byte, expected int) []byte {
		t.Helper()
		status, raw, err := call(client, base, "POST", path, key, idem, body)
		if err != nil || status != expected {
			t.Fatalf("post returned %d, want %d: %s %v", status, expected, raw, err)
		}
		return raw
	}
	assertPost("/api/v1/events/", a.key, "lost-response", single(a, 100), 409)
	b := tenants[1]
	assertPost("/api/v1/events/fanout/", a.key, "cross", fanout(a.endpoints[0], b.endpoints[0]), 400)
	c := tenants[2]
	assertPost("/api/v1/events/fanout/", c.key, "over-quota", fanout(c.endpoints[0], c.endpoints[1]), 429)
	assertUsage(c, 0)
	const fanoutPath = "/api/v1/events/fanout/"
	var fanoutResponses [6]int
	var fanoutIDs [6][]string
	for i := range fanoutResponses {
		group.Go(func() {
			status, raw, err := call(client, base, "POST", fanoutPath, a.key, "batch",
				fanout(a.endpoints[i%2], a.endpoints[(i+1)%2]))
			var response struct {
				Events []event `json:"events"`
			}
			if err != nil || json.Unmarshal(raw, &response) != nil || len(response.Events) != 2 {
				t.Errorf("concurrent fan-out: status=%d error=%v", status, err)
				return
			}
			fanoutResponses[i] = status
			for _, item := range response.Events {
				fanoutIDs[i] = append(fanoutIDs[i], item.ID)
			}
		})
	}
	group.Wait()
	slices.Sort(fanoutResponses[:])
	if fanoutResponses != [6]int{200, 200, 200, 200, 200, 201} {
		t.Fatalf("unexpected fan-out statuses: %v", fanoutResponses)
	}
	for _, ids := range fanoutIDs {
		if !slices.Equal(fanoutIDs[0], ids) {
			t.Fatalf("fan-out retry returned different IDs: %v", ids)
		}
	}
	assertUsage(a, perTenant+3)

	// Force only the outbox write to fail. Earlier writes must roll back,
	// including the reservation of the idempotency key.
	const rejectOutbox = "ALTER TABLE hookstride_data.delivery_outbox ADD CONSTRAINT fixture_outbox_failure CHECK (false) NOT VALID"
	const restoreOutbox = "ALTER TABLE hookstride_data.delivery_outbox DROP CONSTRAINT IF EXISTS fixture_outbox_failure"
	if _, err := pool.Exec(ctx, rejectOutbox); err != nil {
		t.Fatal(err)
	}
	defer func() {
		_, _ = pool.Exec(ctx, restoreOutbox)
	}()
	assertPost("/api/v1/events/", c.key, "outbox-outage", single(c, 42), 503)
	assertUsage(c, 0)
	if _, err := pool.Exec(ctx, restoreOutbox); err != nil {
		t.Fatal(err)
	}
	assertPost("/api/v1/events/", c.key, "outbox-outage", single(c, 42), 201)
	assertUsage(c, 1)

	t.Logf("reconciled all %d acknowledgements and verified tenant isolation and atomic metering", len(all))

	// A separate cohort tests a process death DURING active intake. Hold
	// the usage rows so the acceptance transactions cannot commit. Observe
	// an actual blocked backend before killing the API, not a guessed sleep.
	crashTenants := []testTenant{seedTenant(t, ctx, pool, 30), seedTenant(t, ctx, pool, 30)}
	baseline := make([]event, len(crashTenants))
	for i, tenant := range crashTenants {
		raw := assertPost("/api/v1/events/", tenant.key, "before-crash", single(tenant, -1), 201)
		if err := json.Unmarshal(raw, &baseline[i]); err != nil || baseline[i].ID == "" {
			t.Fatal("missing baseline acknowledgement")
		}
	}
	lockTx, err := pool.Begin(ctx)
	if err != nil { t.Fatal(err) }
	defer lockTx.Rollback(ctx)
	var blocker int
	if err := lockTx.QueryRow(ctx, "SELECT pg_backend_pid()").Scan(&blocker); err != nil { t.Fatal(err) }
	for _, tenant := range crashTenants {
		if _,err := lockTx.Exec(ctx,"SELECT accepted FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid FOR UPDATE",tenant.project);err!=nil {t.Fatal(err)}
	}
	const during = 8
	type crashAck struct { tenant, seq int; id string }
	acks := make(chan crashAck,len(crashTenants)*during)
	for i,tenant := range crashTenants {
		for seq:=range during {
			group.Go(func(){
				status,raw,err:=call(client,base,"POST","/api/v1/events/",tenant.key,fmt.Sprintf("during-%d",seq),single(tenant,seq))
				if err==nil && (status==201 || status==200) {
					var ev event
					if json.Unmarshal(raw,&ev)!=nil || ev.ID=="" {t.Error("invalid acknowledgement during kill");return}
					acks<-crashAck{i,seq,ev.ID}
				}
			})
		}
	}
	blocked:=0
	for range 100 {
		if err:=pool.QueryRow(ctx,"SELECT count(*) FROM pg_stat_activity WHERE $1::int=ANY(pg_blocking_pids(pid))",blocker).Scan(&blocked);err!=nil {t.Fatal(err)}
		if blocked>0 {break}
		time.Sleep(20*time.Millisecond)
	}
	if blocked==0 {t.Fatal("no in-flight database transaction observed")}
	stop()
	if err:=lockTx.Rollback(ctx);err!=nil {t.Fatal(err)}
	group.Wait()
	close(acks)
	known:=map[[2]int]string{}
	for ack:=range acks {known[[2]int{ack.tenant,ack.seq}]=ack.id}
	var restarted func()
	base,restarted=start()
	defer restarted()
	for i,tenant:=range crashTenants {
		raw:=assertPost("/api/v1/events/",tenant.key,"before-crash",single(tenant,-1),200)
		var original event
		if json.Unmarshal(raw,&original)!=nil || original.ID!=baseline[i].ID {t.Fatal("baseline acknowledgement lost")}
		unique:=map[string]bool{original.ID:true}
		for seq:=range during {
			key:=fmt.Sprintf("during-%d",seq)
			status,raw,err:=call(client,base,"POST","/api/v1/events/",tenant.key,key,single(tenant,seq))
			var ev event
			if err!=nil || (status!=200 && status!=201) || json.Unmarshal(raw,&ev)!=nil || ev.ID=="" || unique[ev.ID] {
				t.Fatalf("recovery tenant=%d seq=%d status=%d err=%v",i,seq,status,err)
			}
			if id,ok:=known[[2]int{i,seq}];ok && id!=ev.ID {t.Fatal("acknowledged ID changed after crash")}
			unique[ev.ID]=true
			retry:=assertPost("/api/v1/events/",tenant.key,key,single(tenant,seq),200)
			var duplicate event
			if json.Unmarshal(retry,&duplicate)!=nil || duplicate.ID!=ev.ID {t.Fatal("retry changed identity")}
		}
		assertUsage(tenant,during+1)
		var receipts int
		if err:=pool.QueryRow(ctx,"SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid",tenant.project).Scan(&receipts);err!=nil || receipts!=during+1 {t.Fatalf("receipt mismatch: %d %v",receipts,err)}
	}
	t.Logf("killed API with %d blocked database backend(s); reconciled %d unique events and receipts after restart",blocked,len(crashTenants)*(during+1))
}
