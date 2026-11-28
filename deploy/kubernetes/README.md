# Kubernetes readiness (pre-deployment scaffold)

Coolify and Docker Compose remain the supported deployment. Europe remains the initial region. Do not apply this chart to production.

The Helm chart under helm/hookstride-go packages the Go API only. It defaults to zero replicas, no public ingress, disabled HPA, and no image, credentials or database address. Supply an immutable tested image digest, an existing Secret with database-url, and the approved database CIDR. No database, worker, cloud resources or secrets are provisioned by the chart.

## Render and validate locally

```sh
chart=deploy/kubernetes/helm/hookstride-go
helm lint "$chart" -f "$chart/ci-values.yaml"
helm template hookstride "$chart" -f "$chart/ci-values.yaml" > /tmp/hookstride-kube-fixture.yaml
helm template hookstride "$chart" -f "$chart/ci-values.yaml" --set autoscaling.enabled=true
```

The fixture uses deliberately non-routable addresses and is not for installation. Before a pilot, use a disposable namespace and cluster with a NetworkPolicy-enforcing CNI; validate DNS labels and database CIDR translation for that CNI. The chart permits API ingress only from labeled gateway pods in its namespace and egress only to the configured database address and cluster DNS. Verify denied access experimentally, including IPv6 and service NAT. Kubernetes Secrets alone do not establish encryption at rest. Use encrypted secret management and TLS database connections.

The API probes distinguish process liveness from dependency readiness; readiness checks writer and reader connectivity with a one-second deadline, without returning database details. It is not an end-to-end delivery health check. Run additive schema initialization as a controlled one-off release step before pods start, not as concurrent init containers. The API has a graceful shutdown path; validate rollout and client retry behavior before exposure.

## Worker and scaling gates

- Current worker uses a Docker network route guard which rejects a direct IPv4/IPv6 default route. Normal Kubernetes pods often have a default route even when CNI policy blocks traffic. Do not disable this guard merely to deploy. First implement and test an equivalent fail-closed Kubernetes isolation design using enforced policies, trusted filtering proxy, DNS and egress checks; prove direct outbound connections and private receiver addresses are denied. Only then package and enable the worker Deployment.
- The worker currently targets one synced project. General multi-project scheduling, fair admission across replicas, per-destination concurrency, DB pool budgeting and regional ownership must be validated before horizontal scale.
- Optional API HPA is a template, not an approved autoscaling policy. Requires Metrics Server and a defined connection budget; cap replicas based on database capacity. Future worker autoscaling should consider oldest due work, queue depth and receiver isolation (KEDA or custom metrics), not CPU alone.
- Add PodDisruptionBudgets, topology spread, restricted pod security, workload-specific service accounts, configuration sync, immutable image promotion, policy checks and a disposable-cluster integration test before enabling live workloads. Single-node Kubernetes does not provide high availability.
- PostgreSQL remains an independently operated durable service. Validate backups, PITR, promotion fencing and regional ownership separately; don't run independent writers for one workspace.

No Kubernetes installation or VPS configuration change is performed by this scaffold.
