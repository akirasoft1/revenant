# GCP cost guardrails for `revenant-discord-bot-2`

Added 2026-11-06 after a leaked Vertex service-account key ran ~30k inference
calls (~$325+) on the project. Three independent layers cap what a stolen
credential can cost:

| Layer | What | Where |
|---|---|---|
| 1. Model allowlist | Org policy `vertexai.allowedModels` on the project: only `publishers/google/models/gemini-3.8-flash:predict` and `gemini-3.8-live:predict`. Every other model (other Geminis, Claude, Grok, ...) is refused with `FAILED_PRECONDITION`. | `gcloud org-policies describe vertexai.allowedModels --project=revenant-discord-bot-2` |
| 2. Live quota | `BidiGenContentConcurrentReqsPerProjectPerBaseModel` for `gemini-3.8-live`: 5 in `us-central1`, 0 in `asia-south1`. `gemini-3.8-flash` runs on Dynamic Shared Quota and has no per-project quota to lower, so layers 1 and 3 cover it. | `gcloud beta quotas preferences list --project=revenant-discord-bot-2` |
| 3. Budget kill switch | $50/month budget → Pub/Sub `billing-budget-alerts` → this function, which DISABLES `aiplatform` + `generativelanguage` when month-to-date cost reaches the cap. Billing, Cloud Run (hangar) and Firestore are never touched. | this directory |

**Changing models:** a new `AGENT_MODEL` / `VOICE_LIVE_MODEL` must be added to
the allowlist first, or every call fails with
`Organization Policy constraint constraints/vertexai.allowedModels violated`.
Enforcement took ~15+ minutes to propagate when first applied.

## Kill switch

- **Function:** Cloud Run function `budget-killswitch` (gen2, `us-central1`,
  python313, max 1 instance), runs as `budget-killswitch@` (roles:
  `serviceusage.serviceUsageAdmin`, `run.invoker`, `eventarc.eventReceiver`,
  `logging.logWriter`); built by `function-builder@`
  (`cloudbuild.builds.builder` only).
- **Env:** `TARGET_PROJECT`, `KILL_SERVICES`, and a one-off
  `KILL_OFFSET_USD` + `KILL_OFFSET_INTERVAL=2026-11` that raises the cap for
  November 2026 only (that month already carried the fraud). The offset
  expires by itself: December's notifications have a different interval start.
- **Billing data lags by hours**, so the real ceiling is "cap + a few hours of
  abuse". Layers 1–2 limit what those hours can cost.
- **After it fires:** raise the budget (or the offset) BEFORE re-enabling the
  APIs, otherwise the next notification disables them again. Then
  `gcloud services enable aiplatform.googleapis.com generativelanguage.googleapis.com --project revenant-discord-bot-2`
  and restart the agent + voice sidecars.
- **Budget creation needs a temporary org-policy relaxation:** the org's
  `iam.allowedPolicyMemberDomains` blocks granting
  `billing-budget-alert@system.gserviceaccount.com` publish on the topic. It
  was relaxed on this project only for the create, then restored (deleted
  the project-level policy so the org's is inherited again).

## Deploy

```bash
cd infra/budget-killswitch
P=revenant-discord-bot-2; SA=budget-killswitch@$P.iam.gserviceaccount.com
gcloud functions deploy budget-killswitch --gen2 --project $P --billing-project $P \
  --region us-central1 --runtime python313 --source . --entry-point handle \
  --trigger-topic billing-budget-alerts --service-account $SA --trigger-service-account $SA \
  --build-service-account projects/$P/serviceAccounts/function-builder@$P.iam.gserviceaccount.com \
  --memory 256Mi --max-instances 1 --timeout 300s \
  --set-env-vars "^;^TARGET_PROJECT=$P;KILL_SERVICES=aiplatform.googleapis.com,generativelanguage.googleapis.com"
```
(`^;^` switches gcloud's env-var delimiter, because `KILL_SERVICES` contains a comma.
`--billing-project` is needed while the local gcloud default project is the deleted
`revenant-discord-bot`.)

## Tests

```bash
python3 -m venv /tmp/ks && /tmp/ks/bin/pip install pytest -r requirements.txt
/tmp/ks/bin/python -m pytest -q tests
```
