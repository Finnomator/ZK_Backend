import logging
from datetime import timedelta

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from app import database
from app import vehicle_locations

log = logging.getLogger("app.tasks")

RETENTION = timedelta(days=6 * 30)

# A fixed time rather than an interval: an interval starts over with every
# restart, so a day with a restart was skipped. After the nightly uploads.
VEHICLE_LOCATIONS_AT = CronTrigger(hour=5, timezone="Europe/Berlin")

scheduler = BackgroundScheduler()


def _on_job_problem(event):
    # A scheduled job that dies takes its traceback with it unless the scheduler
    # is asked to hand it over.
    if event.code == EVENT_JOB_MISSED:
        log.warning("Scheduled job %s missed its run time", event.job_id,
                    extra={"job_id": event.job_id})
    else:
        log.error("Scheduled job %s failed", event.job_id,
                  exc_info=event.exception, extra={"job_id": event.job_id})


scheduler.add_listener(_on_job_problem, EVENT_JOB_ERROR | EVENT_JOB_MISSED)
scheduler.start()


def _delete_old_user_data():
    log.info("Deleting user data older than %s days", RETENTION.days)
    result = database.remove_user_data_older_than(RETENTION, False)
    log.info("Retention sweep removed %d log entries",result.log_entries_deleted,
             extra={"log_entries_deleted": result.log_entries_deleted,
                    "retention_days": RETENTION.days})

def start_background_user_data_cleanup_task():
    scheduler.add_job(_delete_old_user_data, "interval", days=1, id="delete_user_data")
    log.info("Scheduled the daily user-data retention sweep")


def stop_background_user_data_cleanup_task():
    scheduler.remove_job("delete_user_data")
    log.info("Stopped the user-data retention sweep")


def start_vehicle_location_gathering():
    job = scheduler.add_job(vehicle_locations.fetch_locations_and_place_in_db, VEHICLE_LOCATIONS_AT,
                            id="gather_vehicle_locations", misfire_grace_time=3600)
    log.info("Scheduled the daily vehicle location fetch, next at %s", job.next_run_time.isoformat())

def stop_vehicle_location_gathering():
    scheduler.remove_job("gather_vehicle_locations")
    log.info("Stopped the vehicle location fetch")
