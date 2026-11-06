"""Budget kill switch for revenant-discord-bot-2.

A Cloud Billing budget publishes its status (month-to-date costAmount,
budgetAmount, costIntervalStart, ...) to Pub/Sub several times a day. When
cost reaches the cap, this function DISABLES the configured AI APIs
(aiplatform = Vertex, generativelanguage = consumer Gemini key). It never
touches billing itself or any other service, so the hangar site and Firestore
stay up.

Why: in Nov 2026 a leaked Vertex SA key was used for ~$325+ of inference
before anyone noticed. Billing data lags by hours, so this caps the bill at
roughly "cap + a few hours of abuse", not "unlimited".

Re-enabling after it fires: raise the budget (or set KILL_OFFSET_*) first,
otherwise the next notification turns the APIs off again.

Env:
  TARGET_PROJECT        project whose services are disabled (required)
  KILL_SERVICES         comma-separated service names
  KILL_OFFSET_USD       extra headroom added to the cap ...
  KILL_OFFSET_INTERVAL  ... only for this budget month ("YYYY-MM"); used once,
                        for November 2026, which already carried the fraud.
"""
import base64
import json
import logging
import os

import functions_framework

log = logging.getLogger("budget-killswitch")
logging.basicConfig(level=logging.INFO)

DEFAULT_SERVICES = "aiplatform.googleapis.com,generativelanguage.googleapis.com"


class ServiceUsage:
    """Thin wrapper over the Service Usage API (swapped for a fake in tests)."""

    def __init__(self):
        from google.cloud import service_usage_v1

        self._c = service_usage_v1.ServiceUsageClient()
        self._v1 = service_usage_v1

    def _name(self, project, service):
        return f"projects/{project}/services/{service}"

    def is_enabled(self, project, service):
        s = self._c.get_service(request={"name": self._name(project, service)})
        return s.state == self._v1.State.ENABLED

    def disable(self, project, service):
        req = self._v1.DisableServiceRequest(
            name=self._name(project, service),
            disable_dependent_services=False,
            check_if_service_has_usage=self._v1.DisableServiceRequest.CheckIfServiceHasUsage.SKIP,
        )
        self._c.disable_service(request=req).result(timeout=240)


def _cap(msg):
    cap = float(msg["budgetAmount"])
    offset = os.environ.get("KILL_OFFSET_USD")
    interval = os.environ.get("KILL_OFFSET_INTERVAL")
    if offset and interval and str(msg.get("costIntervalStart", "")).startswith(interval):
        cap += float(offset)
    return cap


def decide_and_act(cloud_event, usage):
    project = os.environ.get("TARGET_PROJECT")
    if not project:
        raise RuntimeError("TARGET_PROJECT is not set; refusing to act")
    services = [s.strip() for s in os.environ.get("KILL_SERVICES", DEFAULT_SERVICES).split(",") if s.strip()]

    try:
        msg = json.loads(base64.b64decode(cloud_event.data["message"]["data"]))
        cost = float(msg["costAmount"])
        cap = _cap(msg)
    except Exception as e:  # a bad message must never take the bot offline
        log.error("ignoring unparseable budget message: %r", e)
        return {"action": "ignored"}

    log.info("budget=%s cost=%.2f cap=%.2f interval=%s",
             msg.get("budgetDisplayName"), cost, cap, msg.get("costIntervalStart"))
    if cost < cap:
        return {"action": "none", "cost": cost, "cap": cap}

    disabled = []
    for svc in services:
        if usage.is_enabled(project, svc):
            log.warning("KILL SWITCH: cost %.2f >= cap %.2f; disabling %s on %s", cost, cap, svc, project)
            usage.disable(project, svc)
            disabled.append(svc)
    if not disabled:
        log.info("cap exceeded but %s already disabled", services)
        return {"action": "already_disabled", "cost": cost, "cap": cap}
    return {"action": "disabled", "services": disabled, "cost": cost, "cap": cap}


@functions_framework.cloud_event
def handle(cloud_event):
    decide_and_act(cloud_event, ServiceUsage())
