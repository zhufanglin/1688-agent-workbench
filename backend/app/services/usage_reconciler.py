from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.models import UsageReconciliation
from app.services.usage_service import UsageService, parse_day


class UsageReconciler:
    def __init__(self, settings: Settings, session: Session, *, client=None) -> None:
        self.settings = settings
        self.session = session
        self.client = client

    def reconcile(self, start: str, end: str) -> dict:
        if self.settings.openai_admin_key is None:
            return {"status": "unavailable", "reason": "openai_admin_key_missing"}
        if self.client is None:
            from openai import OpenAI

            key = self.settings.openai_admin_key.get_secret_value()
            self.client = OpenAI(api_key=key, admin_api_key=key)

        start_at, end_at = parse_day(start), parse_day(end)
        query = {
            "start_time": int(start_at.timestamp()),
            "end_time": int(end_at.timestamp()),
            "bucket_width": "1d",
        }
        if self.settings.openai_project_id:
            query["project_ids"] = [self.settings.openai_project_id]

        usage = self.client.admin.organization.usage
        official = {
            "completions": self._dump(usage.completions(**query)),
            "images": self._dump(usage.images(**query)),
            "costs": self._dump(usage.costs(**query)),
        }
        local = UsageService(self.session).summary(start=start, end=end, group_by="model")
        official_cost = self._sum_costs(official["costs"])
        local_cost = local["estimated_cost"]["total"]
        absolute = abs(official_cost - local_cost)
        percentage = absolute / official_cost if official_cost else None
        status = "matched" if absolute <= 0.000001 else "warning"
        difference = {
            "absolute_usd": round(absolute, 8),
            "percentage": round(percentage, 6) if percentage is not None else None,
        }
        record = UsageReconciliation(
            period_start=start_at,
            period_end=end_at,
            local_json=local,
            official_json=official,
            difference_json=difference,
            status=status,
        )
        self.session.add(record)
        self.session.commit()
        return {
            "id": record.id,
            "status": status,
            "official_cost_usd": round(official_cost, 8),
            "local_estimate_usd": local_cost,
            "difference": difference,
            "created_at": record.created_at,
        }

    @staticmethod
    def _dump(response) -> dict[str, Any]:
        if isinstance(response, dict):
            return response
        return response.model_dump(mode="json")

    @staticmethod
    def _sum_costs(payload: dict) -> float:
        total = 0.0
        for bucket in payload.get("data", []):
            for result in bucket.get("results", []):
                amount = result.get("amount") or {}
                if amount.get("currency", "usd").lower() == "usd":
                    total += float(amount.get("value") or 0)
        return total
