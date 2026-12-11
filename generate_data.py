"""Generate deterministic synthetic AML transaction batches with realistic cohorts."""

from datetime import datetime, timedelta, timezone
import random
from typing import Any

SAFE_COUNTRIES = ("US", "CA", "GB", "DE", "SG", "FR", "JP")
HIGH_RISK_COUNTRIES = ("IR", "KP", "SY", "MM")
RETAIL_CHANNELS = ("ACH", "CARD", "WIRE", "CASH")


def _tx(
    tx_id: str,
    customer_id: str,
    ts: datetime,
    tx_type: str,
    amount: Any,
    direction: str,
    channel: str,
    country: str | None = "US",
    counterparty_id: str | None = None,
) -> dict[str, Any]:
    """Build one synthetic transaction dictionary."""
    return {
        "tx_id": tx_id,
        "customer_id": customer_id,
        "timestamp": ts.isoformat().replace("+00:00", "Z"),
        "tx_type": tx_type,
        "amount": amount,
        "direction": direction,
        "channel": channel,
        "counterparty_id": counterparty_id,
        "country": country,
    }


def _scaled_count(base: int, scale: float) -> int:
    """Scale a cohort count proportionally while preserving at least one item."""
    return max(1, round(base * scale))


def generate_dataset(total_rows: int = 5000, seed: int = 42) -> list[dict[str, Any]]:
    """Generate a deterministic batch of valid, near-miss, duplicate, and bad rows."""
    if total_rows < 50:
        raise ValueError("total_rows must be at least 50")

    rng = random.Random(seed)
    scale = total_rows / 5000.0
    anchor = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    rows: list[dict[str, Any]] = []
    seq = 0

    def next_id(prefix: str = "TX") -> str:
        nonlocal seq
        seq += 1
        return f"{prefix}-{seed}-{seq:06d}"

    # 1. Structuring actors (cash IN $8,150-$9,990 across 5 days)
    for idx in range(_scaled_count(6, scale)):
        cid = f"CUST-BAD-STR-{idx:03d}"
        for day_offset in (0, 1, 3, 4):
            rows.append(
                _tx(
                    next_id("TX-STR"),
                    cid,
                    anchor + timedelta(days=day_offset, hours=rng.randint(1, 8)),
                    "CASH",
                    round(rng.uniform(8150, 9990), 2),
                    "IN",
                    "CASH",
                    "US",
                )
            )

    # 2. High-value wire actors (>= $50,000)
    for idx in range(_scaled_count(6, scale)):
        cid = f"CUST-BAD-WIRE-{idx:03d}"
        for rep in range(2):
            rows.append(
                _tx(
                    next_id("TX-WIRE"),
                    cid,
                    anchor + timedelta(days=rep * 2, hours=rng.randint(1, 10)),
                    "WIRE",
                    round(rng.uniform(52000, 95000), 2),
                    "OUT",
                    "WIRE",
                    rng.choice(SAFE_COUNTRIES),
                    f"CP-{rng.randint(100, 999)}",
                )
            )

    # 3. High-risk jurisdiction actors
    for idx in range(_scaled_count(4, scale)):
        cid = f"CUST-BAD-GEO-{idx:03d}"
        for rep in range(2):
            rows.append(
                _tx(
                    next_id("TX-GEO"),
                    cid,
                    anchor + timedelta(days=rep + 1, hours=rng.randint(1, 10)),
                    "WIRE",
                    round(rng.uniform(4000, 18000), 2),
                    "OUT",
                    "WIRE",
                    rng.choice(HIGH_RISK_COUNTRIES),
                    f"CP-HR-{rng.randint(10, 99)}",
                )
            )

    # 4. Multi-typology actors (high-value wire + high-risk country + structuring)
    for idx in range(_scaled_count(3, scale)):
        cid = f"CUST-BAD-MULTI-{idx:03d}"
        rows.append(
            _tx(
                next_id("TX-MULTI"),
                cid,
                anchor + timedelta(days=1),
                "WIRE",
                round(rng.uniform(60000, 85000), 2),
                "OUT",
                "WIRE",
                rng.choice(HIGH_RISK_COUNTRIES),
            )
        )
        for day_offset in (2, 3, 4):
            rows.append(
                _tx(
                    next_id("TX-MULTI"),
                    cid,
                    anchor + timedelta(days=day_offset),
                    "CASH",
                    round(rng.uniform(8500, 9800), 2),
                    "IN",
                    "CASH",
                    "US",
                )
            )

    # 5. Dormant reactivation actors (>= 90 days idle, then >= $10,000)
    for idx in range(_scaled_count(3, scale)):
        cid = f"CUST-BAD-DORM-{idx:03d}"
        rows.append(
            _tx(
                next_id("TX-DORM"),
                cid,
                anchor - timedelta(days=110),
                "ACH",
                250.0,
                "IN",
                "ACH",
                "US",
            )
        )
        rows.append(
            _tx(
                next_id("TX-DORM"),
                cid,
                anchor + timedelta(days=2),
                "WIRE",
                round(rng.uniform(12000, 28000), 2),
                "OUT",
                "WIRE",
                "US",
            )
        )

    # 6. Near-miss boundary rows (CTR $10,000 excluded, 2-deposit, steady SMB)
    for idx in range(_scaled_count(20, scale)):
        rows.append(
            _tx(
                next_id("TX-NM"),
                f"CUST-NM-CTR-{idx:03d}",
                anchor + timedelta(days=rng.randint(0, 6)),
                "CASH",
                10000.0,
                "IN",
                "CASH",
                "US",
            )
        )
    for idx in range(_scaled_count(15, scale)):
        cid = f"CUST-NM-TWO-{idx:03d}"
        for day_offset in (0, 2):
            rows.append(
                _tx(
                    next_id("TX-NM"),
                    cid,
                    anchor + timedelta(days=day_offset),
                    "CASH",
                    9100.0,
                    "IN",
                    "CASH",
                    "US",
                )
            )
    for idx in range(_scaled_count(20, scale)):
        rows.append(
            _tx(
                next_id("TX-SMB"),
                f"CUST-SMB-{idx:03d}",
                anchor + timedelta(days=rng.randint(0, 6)),
                "CASH",
                round(rng.uniform(3800, 6200), 2),
                "IN",
                "CASH",
                "US",
            )
        )

    # 7. Duplicate tx_id rows for idempotency checks
    dup_count = _scaled_count(10, scale)
    for idx in range(dup_count):
        if idx < len(rows):
            rows.append(dict(rows[idx]))

    # 8. Malformed rows for quarantine checks
    bad_templates = [
        {"tx_id": next_id("TX-BAD"), "customer_id": "CUST-BAD-1", "timestamp": "not-a-date", "tx_type": "WIRE", "amount": 500.0, "direction": "OUT", "channel": "WIRE"},
        {"tx_id": next_id("TX-BAD"), "customer_id": "CUST-BAD-2", "timestamp": "2026-12-01T12:00:00", "tx_type": "CASH", "amount": 500.0, "direction": "IN", "channel": "CASH"},
        {"tx_id": next_id("TX-BAD"), "customer_id": "CUST-BAD-3", "timestamp": "2026-12-01T12:00:00Z", "tx_type": "ACH", "amount": -125.0, "direction": "OUT", "channel": "ACH"},
        {"tx_id": next_id("TX-BAD"), "customer_id": "CUST-BAD-4", "timestamp": "2026-12-01T12:00:00Z", "tx_type": "CARD", "amount": "N/A", "direction": "OUT", "channel": "CARD"},
        {"tx_id": next_id("TX-BAD"), "customer_id": "", "timestamp": "2026-12-01T12:00:00Z", "tx_type": "WIRE", "amount": 900.0, "direction": "OUT", "channel": "WIRE"},
    ]
    bad_count = _scaled_count(28, scale)
    for idx in range(bad_count):
        bad = dict(bad_templates[idx % len(bad_templates)])
        bad["tx_id"] = next_id("TX-BAD")
        rows.append(bad)

    # 9. Normal retail/SMB noise filling up to total_rows
    noise_customers = [f"CUST-RET-{i:04d}" for i in range(1, 201)]
    while len(rows) < total_rows:
        channel = rng.choice(RETAIL_CHANNELS)
        tx_type = channel
        rows.append(
            _tx(
                next_id("TX-NOISE"),
                rng.choice(noise_customers),
                anchor + timedelta(hours=rng.randint(0, 140), minutes=rng.randint(0, 59)),
                tx_type,
                round(rng.uniform(15.0, 2400.0), 2),
                rng.choice(("IN", "OUT")),
                channel,
                rng.choice(SAFE_COUNTRIES),
                f"CP-{rng.randint(1000, 9999)}",
            )
        )

    rng.shuffle(rows)
    return rows[:total_rows]
