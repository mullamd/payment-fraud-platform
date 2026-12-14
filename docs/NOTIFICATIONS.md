# Notifications, Verification and Rollback

> **Planned, not built.** This is the design for a production system. Today the pipelines check the code and images before a deploy, CloudFormation and Helm undo failed changes by themselves, and a person looks at the result.

Every deployment ends with an email to the team saying whether the application is working as expected.

## 1. Notification channels

One SNS topic per environment: `pfp-{env}-deployments`, with email subscriptions. Message attributes (`status`, `env`) allow filtering, for example on-call receives only prod failures.

```
CloudFormation stack events ──► EventBridge rule ──┐
Inspector scan results      ──► EventBridge rule ──┼──► SNS pfp-{env}-deployments ──► email
GitLab pipeline (Helm, verification, approvals) ───┘
```

| Event | Source | Example subject |
|---|---|---|
| Security gate blocked | EventBridge (Inspector) | `BLOCKED: sha-abc123 has 2 critical CVEs` |
| CloudFormation result | EventBridge (stack status change) | `pfp-dev-network UPDATE_COMPLETE` / `UPDATE_ROLLBACK_COMPLETE` |
| Helm result | GitLab pipeline | `risk-analytics-portal revision 7 deployed to dev` |
| Verification result | GitLab pipeline | `VERIFIED: application working as expected` |
| Approval needed | GitLab pipeline | `sha-abc123 waiting for preprod approval` |

Fraud alerts for analysts use a separate topic, `pfp-{env}-fraud-alerts`.

## 2. Post-deployment verification

```
deploy → verify:health → verify:e2e → verify:bake → notify
                                                     ├─ success → VERIFIED email
                                                     └─ failure → rollback → FAILED email
```

### Health checks

| Component | Check | Pass when |
|---|---|---|
| MSK | Cluster state, topics | `ACTIVE`, all three topics exist |
| Scoring Lambda | Function state, MSK trigger | `Active`, trigger `Enabled` |
| Investigation Agent Lambda | Function state, a dry run | `Active`, lists waiting cases |
| DynamoDB | Table status | `ACTIVE` |
| Streamlit on EKS | Pods, `/healthz` | All pods ready, HTTP 200 |
| Bedrock | Test prompt | Valid response |
| Athena | Test query | Query succeeds |

### End-to-end business tests

| Synthetic payment | Expected | Also checks |
|---|---|---|
| $25 grocery purchase | `APPROVE` | Decision stored in DynamoDB |
| 6 payments in 2 minutes from 2 countries | `BLOCK` | Investigation report stored, analyst email sent |
| Unusual $2,000 electronics purchase | `REVIEW` | Rules fired are recorded |

End-to-end latency (Kafka to decision) is measured and reported.

### Bake period

Normal synthetic traffic runs while CloudWatch metrics are checked (10 minutes in preprod and prod, 2 minutes in dev):

| Metric | Threshold |
|---|---|
| Lambda error rate | < 1% |
| p95 scoring latency | < 500 ms |
| Kafka consumer lag | Not growing |
| `payments.dlq` | 0 messages |
| CloudWatch alarms | All `OK` |
| EKS pod restarts | 0 |

Thresholds are parameters per environment.

## 3. Rollback

| Component | Mechanism |
|---|---|
| Lambda | Each deploy publishes a new version behind a `live` alias; rollback repoints the alias to the previous version |
| Streamlit (Helm) | `--atomic` rolls back failed releases automatically; `helm rollback` for later issues; manual `helm-rollback` job |
| Infrastructure | CloudFormation rolls back failed stack updates automatically |

After a rollback, health checks run again to confirm the previous version is healthy.

## 4. Email examples

**Success**

```
✅ DEPLOYMENT VERIFIED — preprod
Application is working as expected.

Release:          sha-abc123  (feat: add velocity rule)
Health checks     7/7 passed
End-to-end tests  3/3 passed (APPROVE ✓ BLOCK ✓ REVIEW ✓)
Latency (p95)     112 ms
Error rate        0.0%
Alarms            all OK
Helm revision     8 (previous 7)
Pipeline:         <link>
```

**Failure**

```
❌ VERIFICATION FAILED — preprod
Failed check:  End-to-end test BLOCK: no investigation report within 60s
Action taken:  Rolled back automatically
  • Helm:   revision 8 → 7
  • Lambda: sha-abc123 → sha-9f8e7d
After rollback: health checks 7/7 passed
Pipeline:      <link>
```

## 5. Ongoing monitoring

- CloudWatch Synthetics canary every 15 minutes while the platform is running (test payment + UI check).
- CloudWatch alarms to SNS for errors, latency, DLQ messages, and pod restarts.
- CloudWatch dashboard for throughput, latency, decision mix, and fraud rate.
