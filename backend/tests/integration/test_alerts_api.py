"""Integration tests for alerts schema constraints, global/nested queries, and ack API."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.alert import Alert, AlertSeverity
from app.models.drone import Drone
from app.models.user import User


async def test_alerts_list_filters_and_ownership(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
    operator_b: User,
) -> None:
    drone_a = (
        await api_client.post(
            "/api/v1/drones", json={"name": "Alert-A", "serial_number": "SN-AL-A"}
        )
    ).json()
    drone_id = uuid.UUID(drone_a["id"])
    now = datetime.now(UTC)

    db_session.add_all(
        [
            Alert(
                drone_id=drone_id,
                alert_type="low_battery",
                severity=AlertSeverity.WARNING.value,
                message="Battery below 25%",
                acknowledged=False,
            ),
            Alert(
                drone_id=drone_id,
                alert_type="critical_battery",
                severity=AlertSeverity.CRITICAL.value,
                message="Battery below 10%",
                acknowledged=True,
                acknowledged_by=operator_a.id,
                acknowledged_at=now,
            ),
        ]
    )
    await db_session.commit()

    all_resp = await api_client.get(f"/api/v1/drones/{drone_id}/alerts")
    assert all_resp.status_code == 200
    assert all_resp.json()["total"] == 2

    crit_resp = await api_client.get(
        f"/api/v1/drones/{drone_id}/alerts",
        params={"severity": "critical", "acknowledged": "true"},
    )
    assert crit_resp.status_code == 200
    assert crit_resp.json()["total"] == 1
    assert crit_resp.json()["items"][0]["alert_type"] == "critical_battery"

    missing_drone = await api_client.get(f"/api/v1/drones/{uuid.uuid4()}/alerts")
    assert missing_drone.status_code == 404


async def test_alert_db_check_constraints_enforced(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
) -> None:
    drone = (
        await api_client.post(
            "/api/v1/drones", json={"name": "Alert-Chk", "serial_number": "SN-AC"}
        )
    ).json()
    drone_id = uuid.UUID(drone["id"])

    db_session.add(
        Alert(
            drone_id=drone_id,
            alert_type="test",
            severity="catastrophic",
            message="Invalid severity",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()

    db_session.add(
        Alert(
            drone_id=drone_id,
            alert_type="test",
            severity=AlertSeverity.INFO.value,
            message="Acknowledged without timestamp",
            acknowledged=True,
            acknowledged_at=None,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_global_alerts_list_scoped_filtered_and_paginated(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
    operator_b: User,
) -> None:
    drone_a1 = (
        await api_client.post(
            "/api/v1/drones", json={"name": "Global-A1", "serial_number": "SN-GA-1"}
        )
    ).json()
    drone_a2 = (
        await api_client.post(
            "/api/v1/drones", json={"name": "Global-A2", "serial_number": "SN-GA-2"}
        )
    ).json()
    drone_b = Drone(
        owner_id=operator_b.id,
        name="Global-B1",
        serial_number="SN-GB-1",
        api_key_prefix="ffeeddccbbaa",
        api_key_hash="0" * 64,
    )
    db_session.add(drone_b)
    await db_session.flush()

    base = datetime.now(UTC)
    db_session.add_all(
        [
            Alert(
                drone_id=uuid.UUID(drone_a1["id"]),
                alert_type="low_battery",
                severity=AlertSeverity.WARNING.value,
                message="A1 warning unack",
                acknowledged=False,
                created_at=base - timedelta(minutes=3),
            ),
            Alert(
                drone_id=uuid.UUID(drone_a1["id"]),
                alert_type="critical_battery",
                severity=AlertSeverity.CRITICAL.value,
                message="A1 critical ack",
                acknowledged=True,
                acknowledged_by=operator_a.id,
                acknowledged_at=base - timedelta(minutes=1),
                created_at=base - timedelta(minutes=2),
            ),
            Alert(
                drone_id=uuid.UUID(drone_a2["id"]),
                alert_type="signal_lost",
                severity=AlertSeverity.CRITICAL.value,
                message="A2 critical unack",
                acknowledged=False,
                created_at=base - timedelta(minutes=1),
            ),
            Alert(
                drone_id=drone_b.id,
                alert_type="geofence_breach",
                severity=AlertSeverity.CRITICAL.value,
                message="B1 hidden alert",
                acknowledged=False,
                created_at=base,
            ),
        ]
    )
    await db_session.commit()

    all_resp = await api_client.get("/api/v1/alerts")
    assert all_resp.status_code == 200
    all_body = all_resp.json()
    assert all_body["total"] == 3
    assert [item["message"] for item in all_body["items"]] == [
        "A2 critical unack",
        "A1 critical ack",
        "A1 warning unack",
    ]

    page_resp = await api_client.get("/api/v1/alerts", params={"limit": 1, "offset": 1})
    assert page_resp.status_code == 200
    assert page_resp.json()["total"] == 3
    assert page_resp.json()["limit"] == 1
    assert page_resp.json()["offset"] == 1
    assert len(page_resp.json()["items"]) == 1
    assert page_resp.json()["items"][0]["message"] == "A1 critical ack"

    drone_resp = await api_client.get("/api/v1/alerts", params={"drone_id": drone_a1["id"]})
    assert drone_resp.status_code == 200
    assert drone_resp.json()["total"] == 2

    other_drone_resp = await api_client.get("/api/v1/alerts", params={"drone_id": str(drone_b.id)})
    assert other_drone_resp.status_code == 200
    assert other_drone_resp.json()["total"] == 0
    assert other_drone_resp.json()["items"] == []

    filtered_resp = await api_client.get(
        "/api/v1/alerts",
        params={
            "drone_id": drone_a2["id"],
            "severity": "critical",
            "acknowledged": "false",
        },
    )
    assert filtered_resp.status_code == 200
    assert filtered_resp.json()["total"] == 1
    assert filtered_resp.json()["items"][0]["message"] == "A2 critical unack"


async def test_acknowledge_alert_sets_audit_fields_and_is_idempotent(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
) -> None:
    drone = (
        await api_client.post(
            "/api/v1/drones", json={"name": "Ack-Drone", "serial_number": "SN-ACK-1"}
        )
    ).json()
    alert = Alert(
        drone_id=uuid.UUID(drone["id"]),
        alert_type="low_battery",
        severity=AlertSeverity.WARNING.value,
        message="Battery low",
        acknowledged=False,
    )
    db_session.add(alert)
    await db_session.commit()
    await db_session.refresh(alert)
    alert_id = alert.id
    operator_a_id = operator_a.id

    first = await api_client.patch(f"/api/v1/alerts/{alert_id}/acknowledge")
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["acknowledged"] is True
    assert first_body["acknowledged_by"] == str(operator_a_id)
    assert first_body["acknowledged_at"] is not None
    parsed_ack_at = datetime.fromisoformat(first_body["acknowledged_at"].replace("Z", "+00:00"))
    assert parsed_ack_at.tzinfo is not None
    assert parsed_ack_at.utcoffset() == timedelta(0)

    await asyncio.sleep(0.05)

    second = await api_client.patch(f"/api/v1/alerts/{alert_id}/acknowledge")
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["acknowledged"] is True
    assert second_body["acknowledged_by"] == first_body["acknowledged_by"]
    assert second_body["acknowledged_at"] == first_body["acknowledged_at"]

    db_session.expire_all()
    persisted = (await db_session.execute(select(Alert).where(Alert.id == alert_id))).scalar_one()
    assert persisted.acknowledged is True
    assert persisted.acknowledged_by == operator_a_id
    assert persisted.acknowledged_at == parsed_ack_at


async def test_acknowledge_alert_missing_and_cross_owner_return_404(
    api_client: AsyncClient,
    db_session: AsyncSession,
    operator_a: User,
    operator_b: User,
) -> None:
    missing_resp = await api_client.patch(f"/api/v1/alerts/{uuid.uuid4()}/acknowledge")
    assert missing_resp.status_code == 404

    other_drone = Drone(
        owner_id=operator_b.id,
        name="Ack-Bravo",
        serial_number="SN-ACK-BRV",
        api_key_prefix="998877665544",
        api_key_hash="0" * 64,
    )
    db_session.add(other_drone)
    await db_session.flush()

    other_alert = Alert(
        drone_id=other_drone.id,
        alert_type="signal_lost",
        severity=AlertSeverity.CRITICAL.value,
        message="Bravo alert",
        acknowledged=False,
    )
    db_session.add(other_alert)
    await db_session.commit()
    await db_session.refresh(other_alert)
    other_alert_id = other_alert.id

    cross_resp = await api_client.patch(f"/api/v1/alerts/{other_alert_id}/acknowledge")
    assert cross_resp.status_code == 404

    db_session.expire_all()
    persisted = (
        await db_session.execute(select(Alert).where(Alert.id == other_alert_id))
    ).scalar_one()
    assert persisted.acknowledged is False
    assert persisted.acknowledged_by is None
    assert persisted.acknowledged_at is None
