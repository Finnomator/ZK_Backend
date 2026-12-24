import io
import logging
import struct
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from app import database
from app.auth import auth_device, DeviceDB
from app.database import SessionDep
from app.internal.helper import rfid_uids_to_little_endian_bytes
from app.models.badgpslog import BadGpsLogDB
from app.models.gps_entry import GpsEntryDB
from app.models.rfid import GpsTrackingConsentRfidUidDB

log = logging.getLogger("app.gps")

router = APIRouter(prefix="/gps-tracking", tags=["GPS Tracking"])


def parse_raw_gps(raw_data: io.BytesIO, imei: str) -> list[GpsEntryDB]:
    fmt = '<ffffBBfQ'

    struct_size = struct.calcsize(fmt)

    db_entries: list[GpsEntryDB] = []

    while True:
        chunk = raw_data.read(struct_size)

        if not chunk:
            break

        (lat, lon, speed, alt, vsat, usat, accuracy, unix_timestamp) = struct.unpack(fmt, chunk)

        dt_utc = datetime.fromtimestamp(unix_timestamp, tz=timezone.utc)

        db_entries.append(
            GpsEntryDB(latitude=lat, longitude=lon, speed=speed, altitude=alt, vsat=vsat, usat=usat, accuracy=accuracy,
                       timestamp=dt_utc, imei=imei))

    return db_entries


_COPY_COLUMNS = ("latitude", "longitude", "speed", "altitude", "vsat", "usat", "accuracy", "timestamp", "imei")


def store_gps_entries(session: Session, imei: str, entries: list[GpsEntryDB]) -> int:
    """Store the entries this device has not sent before and return how many.

    Devices send a whole file again when they did not get our reply.

    Bulk-inserts with COPY, which is several times faster than session.add_all().
    Values are written unescaped: they are all numbers and timestamps, apart
    from the imei, which must already exist in devicedb.
    """
    if not entries:
        return 0

    database.lock_device_uploads(session, imei)

    buffer = io.StringIO()
    for entry in entries:
        # The column has no time zone, so COPY drops the offset. Timestamps are
        # UTC already (see parse_raw_gps).
        buffer.write("\t".join(str(getattr(entry, column)) for column in _COPY_COLUMNS) + "\n")
    buffer.seek(0)

    # The raw connection shares the session's transaction.
    columns = ", ".join(_COPY_COLUMNS)
    with session.connection().connection.cursor() as cursor:
        cursor.execute(f"CREATE TEMP TABLE gps_upload ON COMMIT DROP AS SELECT {columns} FROM gpsentrydb WITH NO DATA")
        cursor.copy_expert(f"COPY gps_upload ({columns}) FROM STDIN", buffer)
        cursor.execute("ANALYZE gps_upload")
        # The time range is implied by the join, but spelling it out lets
        # Postgres skip everything outside of it.
        cursor.execute(f"""
            INSERT INTO gpsentrydb ({columns})
            SELECT {columns} FROM gps_upload u
            WHERE NOT EXISTS (
                SELECT 1 FROM gpsentrydb g
                WHERE g.imei = %s AND g."timestamp" = u."timestamp"
                  AND g."timestamp" BETWEEN %s AND %s)
            """, (imei, *_utc_range(entries)))
        stored = cursor.rowcount
    session.commit()

    return stored


def _utc_range(entries: list[GpsEntryDB]) -> tuple[datetime, datetime]:
    timestamps = [entry.timestamp.replace(tzinfo=None) for entry in entries]
    return min(timestamps), max(timestamps)


@router.post("/log/upload")
async def upload_gps(request: Request, session: SessionDep, device: DeviceDB = Depends(auth_device)):
    upload_time = datetime.now(timezone.utc)

    body = await request.body()

    if not body:
        log.warning("Device %s uploaded an empty GPS log", device.imei,
                    extra={"imei": device.imei})
        raise HTTPException(400, "Body is empty")

    if len(body) % struct.calcsize('<ffffBBfQ'):
        # Not fatal on its own, but it means the body is not a whole number of
        # records, which is the signature of a damaged upload.
        log.warning("GPS log from %s is %d B, not a multiple of the %d B record size",
                    device.imei, len(body), struct.calcsize('<ffffBBfQ'),
                    extra={"imei": device.imei, "bytes": len(body)})

    try:
        # Parsing and storing a day of entries takes long enough to stall every
        # other request if it runs on the event loop.
        parsed_gps_entries = await run_in_threadpool(parse_raw_gps, io.BytesIO(body), device.imei)
    except Exception as e:
        bad = BadGpsLogDB(raw_data=body, imei=device.imei, upload_timestamp=upload_time)
        session.add(bad)
        session.commit()
        # The device is told 200 so it stops retrying, so this line is the only
        # signal that a device just lost a log. See repair_bad_gps_logs.py.
        log.error("Could not parse the %d B GPS log from %s (%s). Stored as badgpslogdb #%s",
                  len(body), device.imei, e, bad.id,
                  extra={"imei": device.imei, "bytes": len(body),
                         "badgpslog_id": bad.id, "error": str(e)})
        raise HTTPException(200, "Malformed log") # Prevent device from uploading logs unnecessarily

    span = ((parsed_gps_entries[0].timestamp, parsed_gps_entries[-1].timestamp)
            if parsed_gps_entries else None)

    stored = await run_in_threadpool(store_gps_entries, session, device.imei, parsed_gps_entries)
    skipped = len(parsed_gps_entries) - stored

    if span:
        log.info("Stored %d GPS entries from %s (%d B, %s to %s), skipped %d already stored",
                 stored, device.imei, len(body),
                 span[0].isoformat(), span[1].isoformat(), skipped,
                 extra={"imei": device.imei, "entries": stored, "skipped": skipped,
                        "bytes": len(body)})
    else:
        log.info("GPS upload from %s contained no entries", device.imei,
                 extra={"imei": device.imei, "bytes": len(body)})

    return {
        "Added": stored
    }


@router.get("/rfids/download", tags=["RFIDs"])
def download_gprs_tracking_consented_rfids(session: database.SessionDep):
    gps_rfid_uids: list[int] = session.exec(select(GpsTrackingConsentRfidUidDB.rfid_uid)).all()
    bin_rfid_uids = rfid_uids_to_little_endian_bytes(gps_rfid_uids)
    return Response(status_code=200, content=bin_rfid_uids, media_type="application/octet-stream")
