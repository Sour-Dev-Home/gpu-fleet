# One-time adoptions of resources first made by hand. Once the apply that imports them has run, the block is a no-op;
# delete it in a later PR (keeping it is harmless).

# The broker's uptime check was created in the console on 2026-12-04, because Google refuses service-agent auth on a
# URL check and documents no label set for a Cloud Run one (ADR 0061). Terraform adopts it instead of making a second.
import {
  to = google_monitoring_uptime_check_config.broker_health[0]
  id = "projects/${var.project_id}/uptimeCheckConfigs/fleet-broker-health-iDM8k-3ZuQw"
}
