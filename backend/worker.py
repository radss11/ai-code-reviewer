import asyncio

import database as db
from ai_client import (MOCK_LLM, QuotaExhausted, cache_key, fallback, make_batches,
                       prepare_files, stream_batch)
from github_client import fetch_pr_files

POLL_SECONDS = 2


async def process_job(job: dict):
    files = prepare_files(await fetch_pr_files(job["pr_url"]))
    done = await asyncio.to_thread(db.saved_filenames, job["id"])   # resume support
    todo = [f for f in files if f["filename"] not in done]
    print(f"Job {job['id']}: {len(files)} reviewable files, {len(todo)} to do")

    keys = {f["filename"]: cache_key(f["filename"], f["patch"]) for f in todo}
    # mock mode never reads or writes the cache, so mock text can't leak into real runs
    cached = {} if MOCK_LLM else await asyncio.to_thread(db.cache_get, list(keys.values()))

    # 1. Cache hits cost zero requests
    pending = []
    for f in todo:
        hit = cached.get(keys[f["filename"]])
        if hit:
            await asyncio.to_thread(db.save_review, job["pr_url"], job["pr_id"], hit, job["id"])
        else:
            pending.append(f)

    # 2. Everything else goes to the model, streamed file by file
    for batch in make_batches(pending):
        got = set()
        async for name, res in stream_batch(batch):
            if name in got:
                continue
            got.add(name)
            if not MOCK_LLM:
                await asyncio.to_thread(db.cache_put, keys[name], res)
            await asyncio.to_thread(db.save_review, job["pr_url"], job["pr_id"], res, job["id"])

        # files the model skipped or returned unparseable
        for f in batch:
            if f["filename"] not in got:
                await asyncio.to_thread(db.save_review, job["pr_url"], job["pr_id"],
                                        fallback(f["filename"]), job["id"])

    await asyncio.to_thread(db.set_job_status, job["id"], "done")


async def worker_loop():
    await asyncio.to_thread(db.requeue_stale_jobs)
    while True:
        try:
            job = await asyncio.to_thread(db.claim_job)
            if not job:
                await asyncio.sleep(POLL_SECONDS)
                continue
            try:
                await process_job(job)
            except QuotaExhausted as e:
                await asyncio.to_thread(db.set_job_status, job["id"],
                                        "waiting_quota", None, e.resume_at)
                print(f"Job {job['id']} waiting for quota until {e.resume_at}")
            except Exception as e:
                await asyncio.to_thread(db.set_job_status, job["id"], "failed", str(e))
                print(f"Job {job['id']} failed: {e}")
        except Exception as e:  # DB hiccup: don't kill the loop
            print(f"Worker loop error: {e}")
            await asyncio.sleep(5)