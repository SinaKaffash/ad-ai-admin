from datetime import datetime, timedelta


def aggregation_deadline(first_received_at: datetime, maximum_seconds: int) -> datetime:
    return first_received_at + timedelta(seconds=maximum_seconds)


def next_ready_at(received_at: datetime, quiet_seconds: int, deadline: datetime) -> datetime:
    """Move the quiet boundary without ever extending the hard batch deadline."""

    return min(received_at + timedelta(seconds=quiet_seconds), deadline)
