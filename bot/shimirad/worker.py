"""Background worker: the durable job queue for broadcasts and daily reminders.

Run it next to the bot (Docker Compose service `worker`). Every unit of work is a
row in `jobs`, claimed with `FOR UPDATE SKIP LOCKED` on PostgreSQL, so several
workers never send the same thing and a killed worker's job returns to the queue
after its lease. A broadcast records one delivery row per recipient; a reminder
records one row per user and Tehran day. Both keep the reason of a failure.

A plain broadcast enqueues its own job when it is created, and this loop also
picks up any queued broadcast that has no job yet, so an older deployment's rows
still get sent.
"""
import asyncio
import logging
import os
import signal

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from .broadcast import claim_broadcast_by_id, finish_broadcast_if_done, mark_delivery, next_deliveries, release_sending
from .jobs import claim, finish, release_expired
from .models import Broadcast
from .reminders import REMINDER_TEXT, claim_reminder, enqueue_due, finish_reminder, release_stuck

BATCH = int(os.environ.get('BROADCAST_BATCH', '20'))
PAUSE = float(os.environ.get('BROADCAST_PAUSE', '0.05'))
INTERVAL = float(os.environ.get('WORKER_INTERVAL', '2'))
REMINDER_INTERVAL = float(os.environ.get('REMINDER_INTERVAL', '60'))
STUCK_AFTER = float(os.environ.get('REMINDER_STUCK_SECONDS', '600'))
BROADCAST_STUCK_MINUTES = float(os.environ.get('BROADCAST_STUCK_MINUTES', '15'))


def describe_error(exc):
    """Short Persian reason stored with a failed delivery."""
    if isinstance(exc, TelegramForbiddenError):
        return 'کاربر ربات را بلاک کرده یا حذف کرده است'
    if isinstance(exc, TelegramRetryAfter):
        return 'محدودیت ارسال تلگرام'
    return str(exc) or exc.__class__.__name__


async def deliver_broadcast(send, engine, broadcast_id, batch=BATCH, pause=PAUSE):
    """Send every pending delivery with send(user_id, text); returns how many ran."""
    with Session(engine) as session:
        broadcast = session.get(Broadcast, broadcast_id)
        text = broadcast.text if broadcast is not None else None
    if text is None:
        return 0
    delivered = 0
    while True:
        with Session(engine) as session:
            deliveries = next_deliveries(session, broadcast_id, batch)
        if not deliveries:
            break
        for delivery in deliveries:
            error = None
            try:
                await send(delivery['user_id'], text)
            except Exception as exc:
                error = describe_error(exc)
            with Session(engine) as session, session.begin():
                mark_delivery(session, delivery['id'], error is None, error)
            delivered += 1
            if pause:
                await asyncio.sleep(pause)
    with Session(engine) as session, session.begin():
        finish_broadcast_if_done(session, broadcast_id)
    return delivered


async def deliver_reminders(send, engine, limit=BATCH, now=None):
    """Turn due settings into rows, then send up to limit reminders; returns how many ran."""
    with Session(engine) as session, session.begin():
        release_stuck(session, now, STUCK_AFTER)
        enqueue_due(session, now)
    delivered = 0
    while delivered < limit:
        with Session(engine) as session, session.begin():
            job = claim_reminder(session, now)
        if job is None:
            break
        error = None
        try:
            await send(job['user_id'], REMINDER_TEXT)
        except Exception as exc:
            error = describe_error(exc)
        with Session(engine) as session, session.begin():
            finish_reminder(session, job['id'], error is None, error)
        delivered += 1
    return delivered


async def run_broadcast_job(send, engine, broadcast_id, batch=BATCH, pause=PAUSE):
    """Run one broadcast job: the send itself plus the job's own outcome."""
    with Session(engine) as session, session.begin():
        claimed = claim_broadcast_by_id(session, broadcast_id)
    if claimed is None:
        with Session(engine) as session:
            status = session.get(Broadcast, broadcast_id)
            finished = status is not None and status.status in ('done', 'cancelled')
        return finished
    await deliver_broadcast(send, engine, broadcast_id, batch=batch, pause=pause)
    return True


def adopt_orphan_broadcasts(session, now=None):
    """Queue a job for a broadcast that is waiting with no open job (older rows)."""
    from .jobs import enqueue as make_job
    from .models import Job

    rows = session.scalars(select(Broadcast).where(Broadcast.status == 'queued').order_by(Broadcast.id).limit(20)).all()
    added = 0
    for broadcast in rows:
        existing = session.scalar(select(Job).where(Job.kind == 'broadcast', Job.ref_id == broadcast.id, Job.status.in_(('queued', 'running'))))
        if existing is None:
            make_job(session, 'broadcast', broadcast.id, now)
            added += 1
    return added


async def work(bot, engine, interval=INTERVAL, batch=BATCH, pause=PAUSE, reminder_interval=REMINDER_INTERVAL):
    """Drain the job queue; reminders keep their own timetable."""
    async def send(user_id, text):
        await bot.send_message(user_id, text)

    reminders = asyncio.create_task(reminder_loop(send, engine, reminder_interval, batch))
    try:
        while True:
            with Session(engine) as session, session.begin():
                release_expired(session)
                release_sending(session, after_minutes=BROADCAST_STUCK_MINUTES)
                adopt_orphan_broadcasts(session)
            with Session(engine) as session, session.begin():
                job = claim(session, 'broadcast')
            if job is None:
                await asyncio.sleep(interval)
                continue
            ok, error = False, None
            try:
                ok = await run_broadcast_job(send, engine, job['ref_id'], batch=batch, pause=pause)
            except Exception as exc:
                error = describe_error(exc)
                logging.exception('broadcast job %s failed', job['id'])
            with Session(engine) as session, session.begin():
                finish(session, job['id'], ok, error)
            logging.info('broadcast job %s %s', job['id'], 'done' if ok else 'retrying')
    finally:
        reminders.cancel()
        await asyncio.gather(reminders, return_exceptions=True)


async def reminder_loop(send, engine, interval=REMINDER_INTERVAL, limit=BATCH):
    while True:
        try:
            sent = await deliver_reminders(send, engine, limit=limit)
            if sent:
                logging.info('%s reminders sent', sent)
        except Exception:
            logging.exception('reminder round failed')
        await asyncio.sleep(interval)


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(os.environ['BOT_TOKEN'])
    engine = create_engine(os.environ['DATABASE_URL'], pool_pre_ping=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(name, stop.set)
        except NotImplementedError:
            pass
    task = asyncio.create_task(work(bot, engine))
    try:
        await stop.wait()
    finally:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
        await bot.session.close()
        engine.dispose()


if __name__ == '__main__':
    asyncio.run(main())
