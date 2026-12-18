# Django admission fence assessment for #598

Keep the epoch unset. The fence covers Django quota increases and new
deliverable events. It does not grant Go permission to accept or bill.

## Findings reproduced on 8aefd6ec

A database writer could insert a pending event and change its UUID before
commit. The deferred insert saw a missing row, and the update fast path
treated the new ID as an existing retry. The fast path now requires a stable
ID and endpoint. Moving an endpoint between projects also moved all pending
events without firing event triggers. The endpoint trigger rejects project
changes, including moves between active projects. Signing material is scoped
to the original project. Create a new destination for a new project.

Both regressions exercise ORM writes with database permissions. They do not
establish that a customer can perform either operation through HTTP.

## Scope and locking

The freeze checks workspace and project identity and activity. It locks usage,
event, endpoint and project tables in that order before checking trigger
presence. It takes a project row lock without first waiting on a workspace
row. The event constraint waits until commit to acquire a shared project
lock, since old writers may insert before taking quota locks. It checks the
surviving event and its current parents. Deleted events need no admission,
and unresolved surviving references fail closed. The endpoint guard uses
only OLD and NEW. It takes no additional row locks.

Under READ COMMITTED, competing project locks serialize the freeze with
admission. A stale higher-isolation transaction can receive a serialization
failure. Roll back the entire transaction on serialization failure or
deadlock. Multi-project transactions still need consistent project order.
The fence does not prove that untrusted database owners, trigger-disabling
roles or other databases obey the epoch.

## Rollback and release limits

Before a freeze, reversing the event migration removes its event and endpoint
guards in one transaction. With any frozen project the reverse migration
refuses to proceed. There is no supported unfreeze or owner transfer here.
Keep this migration inactive pending independent security review, tested
handover and a rollback that reconciles all accepted events and usage.
Never clear an epoch to recover a worker.

The PostgreSQL repeatable-read regression queues events for two sibling
projects before a second connection commits a freeze. The deferred check
must abort the entire batch with SQLSTATE 40001. A fresh transaction must
reject the frozen project with HSF01 while accepting the sibling. This is
transactional test evidence only. Independent review is still required.
