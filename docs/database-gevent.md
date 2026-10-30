# Supabase PostgreSQL and Celery gevent worker

Webhook delivery is dominated by outbound HTTP waits rather than CPU work.
The Docker Compose worker uses Celery's gevent pool with 100 greenlets:

```bash
celery -A config worker -P gevent -c 100 --prefetch-multiplier 1 -l info
```

The deployed database uses a single `DATABASE_URL` with Supabase's **Session
pooler**, usually port 5432. No individual PostgreSQL environment variables
are required. All Django connections use `CONN_MAX_AGE=0` by default, which
avoids retaining idle sessions across many greenlets.

The delivery task claims its database lease inside a short transaction,
commits it, explicitly closes the database connection, performs outbound
HTTP, and then opens a fresh connection to record the result. This prevents
greenlets waiting on remote webhook servers from holding Supabase sessions.

Start with 100 greenlets per worker. Increase concurrency only after
measuring outbound sockets, Redis throughput, Supabase connection limits,
latency, and host file-descriptor limits.

Production requires a controlled network egress policy for untrusted
destination URLs. Application-level DNS checks alone do not fully prevent
SSRF from DNS rebinding.
