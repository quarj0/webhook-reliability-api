# Neon + gevent production notes

The production delivery worker uses Celery's gevent pool because webhook delivery is dominated by outbound network waits rather than CPU work.

```bash
celery -A config worker -P gevent -c 100 --prefetch-multiplier 1 -l info
```

Use a Neon pooled PostgreSQL hostname in production. The API may keep a modest persistent connection age, while worker, Beat, and migration containers use `POSTGRES_CONN_MAX_AGE=0`.

The delivery task claims its database lease inside a short transaction, commits it, explicitly closes the database connection, performs the outbound HTTP request, and then opens a fresh connection to record the result. This prevents greenlets that are waiting on remote webhook servers from unnecessarily retaining Neon database connections.

Start at 100 greenlets per worker. Increase concurrency only after measuring outbound socket usage, Redis throughput, Neon latency, database connection behavior, and host file-descriptor limits.
