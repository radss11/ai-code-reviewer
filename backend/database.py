import os
from contextlib import contextmanager

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")
ACTIVE = "('queued','running','waiting_quota')"


@contextmanager
def db():
    conn = psycopg2.connect(DATABASE_URL)
    try:
        with conn:  # commit on success, rollback on error
            with conn.cursor() as cur:
                yield cur
    finally:
        conn.close()


def init_db():
    with db() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS reviews (
                id SERIAL PRIMARY KEY,
                pr_url TEXT NOT NULL,
                pr_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                summary TEXT,
                verdict TEXT,
                issues JSONB,
                created_at TIMESTAMP DEFAULT NOW()
            )""")
        cur.execute("ALTER TABLE reviews ADD COLUMN IF NOT EXISTS job_id BIGINT")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id BIGSERIAL PRIMARY KEY,
                pr_url TEXT NOT NULL,
                pr_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                attempts INT NOT NULL DEFAULT 0,
                error TEXT,
                run_after TIMESTAMPTZ NOT NULL DEFAULT now(),
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )""")
        cur.execute("CREATE INDEX IF NOT EXISTS jobs_claim_idx ON jobs (status, run_after)")
        cur.execute(f"""
            CREATE UNIQUE INDEX IF NOT EXISTS jobs_one_active_per_pr
            ON jobs (pr_id) WHERE status IN {ACTIVE}""")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS review_cache (
                key TEXT PRIMARY KEY,
                result JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )""")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS quota_usage (
                day DATE PRIMARY KEY,
                used INT NOT NULL DEFAULT 0
            )""")
    print("Database initialized")


# ---------- jobs ----------
def enqueue_job(pr_url: str, pr_id: str):
    """Returns (job_id, created). One active job per PR."""
    with db() as cur:
        cur.execute(f"""
            INSERT INTO jobs (pr_url, pr_id) VALUES (%s, %s)
            ON CONFLICT (pr_id) WHERE status IN {ACTIVE} DO NOTHING
            RETURNING id""", (pr_url, pr_id))
        row = cur.fetchone()
        if row:
            return row[0], True
        cur.execute(f"""
            SELECT id FROM jobs WHERE pr_id = %s AND status IN {ACTIVE}
            ORDER BY id DESC LIMIT 1""", (pr_id,))
        return cur.fetchone()[0], False


def claim_job():
    with db() as cur:
        cur.execute("""
            UPDATE jobs SET status='running', attempts=attempts+1, updated_at=now()
            WHERE id = (
                SELECT id FROM jobs
                WHERE status IN ('queued','waiting_quota') AND run_after <= now()
                ORDER BY run_after, id
                FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING id, pr_url, pr_id""")
        row = cur.fetchone()
    return {"id": row[0], "pr_url": row[1], "pr_id": row[2]} if row else None


def set_job_status(job_id, status, error=None, run_after=None):
    with db() as cur:
        cur.execute("""
            UPDATE jobs SET status=%s, error=%s,
                run_after=COALESCE(%s, run_after), updated_at=now()
            WHERE id=%s""", (status, error, run_after, job_id))


def requeue_stale_jobs():
    with db() as cur:
        cur.execute("UPDATE jobs SET status='queued' WHERE status='running'")


def get_latest_job(pr_id: str):
    with db() as cur:
        cur.execute("""
            SELECT id, status, error, run_after FROM jobs
            WHERE pr_id=%s ORDER BY id DESC LIMIT 1""", (pr_id,))
        r = cur.fetchone()
    if not r:
        return None
    return {"id": r[0], "status": r[1], "error": r[2], "run_after": r[3]}


# ---------- reviews ----------
def save_review(pr_url: str, pr_id: str, review: dict, job_id: int | None = None):
    with db() as cur:
        cur.execute("""
            INSERT INTO reviews (pr_url, pr_id, filename, summary, verdict, issues, job_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""", (
            pr_url, pr_id, review.get("filename"), review.get("summary"),
            review.get("verdict"), psycopg2.extras.Json(review.get("issues", [])), job_id))


def saved_filenames(job_id: int) -> set:
    with db() as cur:
        cur.execute("SELECT filename FROM reviews WHERE job_id=%s", (job_id,))
        return {r[0] for r in cur.fetchall()}


def get_job_reviews_after(job_id: int, last_id: int):
    with db() as cur:
        cur.execute("""
            SELECT id, filename, summary, issues, verdict FROM reviews
            WHERE job_id=%s AND id>%s ORDER BY id""", (job_id, last_id))
        rows = cur.fetchall()
    return [(r[0], {"filename": r[1], "summary": r[2], "issues": r[3], "verdict": r[4]})
            for r in rows]


def _rows_to_dicts(rows):
    return [{
        "pr_url": r[0], "pr_id": r[1], "filename": r[2], "summary": r[3],
        "verdict": r[4], "issues": r[5], "created_at": r[6].isoformat()
    } for r in rows]


def get_all_reviews():
    """Latest run per PR only (not every historical run)."""
    with db() as cur:
        cur.execute("""
            SELECT r.pr_url, r.pr_id, r.filename, r.summary, r.verdict, r.issues, r.created_at
            FROM reviews r
            WHERE r.job_id IS NOT DISTINCT FROM (
                SELECT MAX(job_id) FROM reviews WHERE pr_id = r.pr_id)
            ORDER BY r.created_at DESC, r.id DESC""")
        return _rows_to_dicts(cur.fetchall())


def get_reviews_by_pr(pr_id: str):
    """Reviews from the most recent run of this PR."""
    with db() as cur:
        cur.execute("""
            SELECT pr_url, pr_id, filename, summary, verdict, issues, created_at
            FROM reviews
            WHERE pr_id = %s
              AND job_id IS NOT DISTINCT FROM (
                  SELECT MAX(job_id) FROM reviews WHERE pr_id = %s)
            ORDER BY id""", (pr_id, pr_id))
        return _rows_to_dicts(cur.fetchall())


# ---------- cache ----------
def cache_get(keys: list) -> dict:
    if not keys:
        return {}
    with db() as cur:
        cur.execute("SELECT key, result FROM review_cache WHERE key = ANY(%s)", (keys,))
        return {k: v for k, v in cur.fetchall()}


def cache_put(key: str, result: dict):
    with db() as cur:
        cur.execute("""
            INSERT INTO review_cache (key, result) VALUES (%s, %s)
            ON CONFLICT (key) DO NOTHING""", (key, psycopg2.extras.Json(result)))


# ---------- quota ----------
def try_consume_quota(day, limit: int) -> bool:
    with db() as cur:
        cur.execute("""
            INSERT INTO quota_usage (day, used) VALUES (%s, 1)
            ON CONFLICT (day) DO UPDATE SET used = quota_usage.used + 1
            WHERE quota_usage.used < %s
            RETURNING used""", (day, limit))
        return cur.fetchone() is not None


def mark_quota_exhausted(day, limit: int):
    with db() as cur:
        cur.execute("""
            INSERT INTO quota_usage (day, used) VALUES (%s, %s)
            ON CONFLICT (day) DO UPDATE SET used = GREATEST(quota_usage.used, %s)""",
                    (day, limit, limit))