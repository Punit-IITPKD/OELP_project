"""Customer cadence and empirical remaining-time estimates on confirmed histories."""
from collections import defaultdict
from datetime import timedelta
from statistics import median

from pydantic import Field

from .common import Contract


class ObservedClockRow(Contract):
    customer_id: str
    last_purchase: str
    waiting_days: int = Field(ge=0)
    completed_intervals: int = Field(ge=0)
    purchase_count: int = Field(gt=0)
    median_interval_days: float | None = None
    cadence_reference_date: str | None = None
    days_overdue: int | None = None
    conditional_median_date: str | None = None
    supporting_intervals: int = 0
    status: str
    recent_purchases: list[str]


class ObservedClock(Contract):
    as_of: str
    counts: dict[str, int]
    first_purchase_customers: int = Field(ge=0)
    rows: list[ObservedClockRow]


def observed_purchase_clock(purchases, as_of):
    by_customer = defaultdict(set)
    events = defaultdict(set)
    for event in purchases:
        if event.occurred_at < as_of and (event.available_at is None or event.available_at <= as_of):
            by_customer[event.customer_id].add(event.occurred_at)
            events[event.customer_id].add(event.event_id)
    rows = []
    counts = defaultdict(int)
    for customer, timestamps in by_customer.items():
        dates = sorted(timestamps)
        last = dates[-1]
        waiting = (as_of - last).total_seconds() / 86400
        gaps = [(right - left).total_seconds() / 86400 for left, right in zip(dates, dates[1:])]
        interval = median(gaps) if len(gaps) >= 3 else None
        reference = last + timedelta(days=interval) if interval is not None else None
        overdue = (as_of.date() - reference.date()).days if reference is not None else None
        supported = [days for days in gaps if days > waiting]
        estimate = last + timedelta(days=median(supported)) if len(supported) >= 3 else None
        if overdue is None:
            status = "Insufficient history"
        elif overdue < -7:
            status = "Upcoming"
        elif overdue <= 0:
            status = "Expected window"
        elif overdue <= 30:
            status = "Overdue"
        else:
            status = "Significantly overdue"
        counts[status] += 1
        rows.append(ObservedClockRow(
            customer_id=customer, last_purchase=last.isoformat(), waiting_days=int(waiting),
            completed_intervals=len(gaps), purchase_count=len(events[customer]), median_interval_days=interval,
            cadence_reference_date=reference.isoformat() if reference else None, days_overdue=overdue,
            conditional_median_date=estimate.isoformat() if estimate else None, supporting_intervals=len(supported),
            status=status, recent_purchases=[item.isoformat() for item in dates[-10:]],
        ))
    rows.sort(key=lambda item: (item.days_overdue is None, -(item.days_overdue or 0), item.customer_id))
    return ObservedClock(as_of=as_of.isoformat(), counts=dict(counts),
                         first_purchase_customers=sum(row.purchase_count == 1 for row in rows), rows=rows)
