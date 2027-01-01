# High-volume capacity review

An owner can request a review from Production → Billing → Custom for more than
10 million monthly credits. The form creates a project billing ticket. It never
submits a checkout, changes the allowance or reserves throughput. Treat all
ticket numbers as customer estimates. Validate the project, billing authority,
contract and actual workload independently before preparing an agreement.

## Internal calculation

Run from the repository root with Python. The following example uses illustrative
dedicated monthly costs for 100 million events, including storage headroom.

```sh
python -m scripts.volume_planning --deployment dedicated --events 100000000 \
  --payload-bytes 16384 --fanout 1 --attempts-milli 1000 --peak-factor 10 \
  --retention-days 90 --cost-cents 484479 --fee-bps 300 --margin-bps 7000
```

Supply all-in monthly costs in USD cents for this exact workload, excluding the
percentage collection fee. Use measured tenant consumption plus allocated idle
capacity and support for a shared account. Include the entire reserved fleet for
a dedicated account. Recalculate costs when the retention, payload mix, retries
or capacity changes. The deployment label never invents a sharing discount.

The model assumes uniform payloads and fanout. Exclude valid duplicates from
event counts. Count each destination separately. Each started 64 KiB chunk is
one prospective credit, with a minimum of one. An attempts value of 1100 means
1.1 attempts per delivery. Automatic retries increase load only. Do not infer
credit counts by rounding the mean payload of a mixed workload.

The internal comparison starts at the existing 10M Custom estimate. Each
additional million credits contributes $14 through 25M, $12 through 50M, $10
through 100M and $8 through 1B. These trial rates test declining marginal
prices against cost. They exclude add-ons and are never public offers. Over
1B, omit the trial price and negotiate. The cost floor rounds up to cents.
A positive shortfall rejects the modeled price at the requested margin.
A zero shortfall still requires commercial and capacity review.

Before approval, review fanout distribution, busiest receiver, per-destination
latency and concurrency, retry amplification, supported retention, egress and
backlog recovery. Peak attempts are compared with the advisory 200/s calculator
ceiling. The calculation grants no throughput or entitlement.
