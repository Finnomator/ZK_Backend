import logging
from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response, HTTPException
from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from app import database
from app.auth import auth_device
from app.helpers.log_parser import parse_log
from app.models.badlog import BadLogDB
from app.models.device import DeviceDB
from app.models.log import LogEntryDB

log = logging.getLogger("app.devicelog")

router = APIRouter(prefix="/log", tags=["Logs"])


def _identity(entry) -> tuple:
    # The database returns UTC without a time zone.
    return entry.timestamp.replace(tzinfo=None), entry.level, entry.task, entry.message


def store_new_log_entries(session: Session, imei: str, entries: list[LogEntryDB]) -> Counter:
    """Store the entries this device has not sent before and count them by level.

    Devices send a whole file again when they did not get our reply, usually
    with new lines added to it. Lines repeated within one file are kept.
    """
    database.lock_device_uploads(session, imei)

    # Without a synced clock, timestamps restart with every boot. Two such lines
    # can look the same without being the same event, so they are always kept.
    dated = [e for e in entries if e.timestamp.year >= 2025]
    known: set[tuple] = set()

    if dated:
        # Kept aware: newer sqlmodel versions refuse naive datetimes in queries.
        timestamps = [e.timestamp for e in dated]
        known = {_identity(row) for row in session.exec(
            select(LogEntryDB.timestamp, LogEntryDB.level, LogEntryDB.task, LogEntryDB.message)
            .where(LogEntryDB.imei == imei)
            .where(LogEntryDB.timestamp >= min(timestamps))
            .where(LogEntryDB.timestamp <= max(timestamps)))}

    new = [e for e in entries if e.timestamp.year < 2025 or _identity(e) not in known]

    # Counted before committing: commit expires every instance, so reading
    # e.level afterwards would issue a SELECT per entry.
    levels = Counter(getattr(e.level, "value", str(e.level)) for e in new)

    session.add_all(new)
    session.commit()

    return levels


@router.post("/upload")
async def upload_log(session: database.SessionDep, request: Request, device: DeviceDB = Depends(auth_device)):
    upload_time = datetime.now(timezone.utc)
    file = await request.body()  # read raw bytes from body
    raw_log = file.decode()
    try:
        parsed_entries = await run_in_threadpool(parse_log, raw_log)
    except Exception as ve:
        bad = BadLogDB(text=raw_log, upload_timestamp=upload_time, imei=device.imei)
        session.add(bad)
        session.commit()
        # The device gets a 200 and deletes its copy, so this is the only notice
        # that the parser could not handle what it sent.
        log.error("Could not parse the %d B log from %s (%s). Stored as badlogdb #%s",
                  len(file), device.imei, ve, bad.id,
                  extra={"imei": device.imei, "bytes": len(file),
                         "badlog_id": bad.id, "error": str(ve)})
        # Return success because we saved the log and the device can delete its log
        raise HTTPException(200, "Malformed log")

    log_db: list[LogEntryDB] = [LogEntryDB.from_dataclass(pe, device.imei, upload_time) for pe in parsed_entries]

    levels = await run_in_threadpool(store_new_log_entries, session, device.imei, log_db)
    stored = levels.total()
    skipped = len(log_db) - stored

    log.info("Stored %d log entries from %s (%d B) %s, skipped %d already stored",
             stored, device.imei, len(file), dict(levels), skipped,
             extra={"imei": device.imei, "entries": stored, "skipped": skipped, "bytes": len(file),
                    "levels": {k: v for k, v in levels.items()}})

    # A device reporting its own errors is worth surfacing without having to
    # query the log table.
    serious = levels.get("ERROR", 0) + levels.get("CRITICAL", 0)
    if serious:
        log.warning("Device %s reported %d error/critical line(s) in this batch",
                    device.imei, serious,
                    extra={"imei": device.imei, "serious_lines": serious})

    return Response(status_code=200)
