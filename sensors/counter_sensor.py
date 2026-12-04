#!/usr/bin/env python3
"""Emit versioned counter events for active rules using a sensor-owned cache."""

from datetime import datetime, timezone
from uuid import uuid4

import attune


class CounterSensor(attune.PollingSensor):
    interval = 1.0
    cache_path = "/api/v1/cache/namespaces/counters/entries"

    def setup(self) -> None:
        self.interval = float(self.config.get("default_interval_seconds", 1))

    def poll(self, rule: attune.RuleState) -> None:
        owner = {"owner_type": "sensor", "owner_ref": self.context.sensor_ref}
        lookup = self.http_client.post(
            f"{self.cache_path}/lookup-many",
            json={**owner, "external_ids": [rule.rule_ref]},
        )
        if lookup.status_code == 409 and lookup.json().get("code") == "cache_not_populated":
            revision, counter = 0, 0
        else:
            lookup.raise_for_status()
            state = lookup.json()["data"]
            revision = state["revision"]
            counter = state["items"][0]["value"]["counter"] if state["items"] else 0

        counter += 1
        update = self.http_client.post(
            f"{self.cache_path}/apply",
            json={
                **owner,
                "request_id": str(uuid4()),
                "expected_revision": revision,
                "entries": [{"external_id": rule.rule_ref, "value": {"counter": counter}}],
            },
        )
        if update.status_code == 409 and update.json().get("code") == "cache_precondition_failed":
            # Another active rule advanced the namespace. The next tick reads again.
            return
        update.raise_for_status()

        event = self.http_client.post(
            "/api/v1/events",
            json={
                "trigger_ref": rule.trigger_ref,
                "trigger_instance_id": f"rule_{rule.rule_id}",
                "payload": {
                    "counter": counter,
                    "rule_ref": rule.rule_ref,
                    "sensor_ref": self.context.sensor_ref,
                    "fired_at": datetime.now(timezone.utc).isoformat(),
                },
            },
        )
        event.raise_for_status()


if __name__ == "__main__":
    attune.run_sensor(CounterSensor)
