import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from fastapi.responses import PlainTextResponse
from report import build_markdown

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

import database as db
from worker import worker_loop

load_dotenv()
API_KEY = os.getenv("API_KEY")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(db.init_db)
    task = asyncio.create_task(worker_loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def verify_api_key(x_api_key: str):
    if x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")


@app.get("/")
def root():
    return {"status": "AI Code Review Pipeline running"}


@app.post("/review")
async def trigger_review(payload: dict, x_api_key: str = Header(...)):
    verify_api_key(x_api_key)
    pr_url = payload.get("pr_url")
    if not pr_url:
        return {"error": "pr_url is required"}
    if "github.com" not in pr_url or "/pull/" not in pr_url:
        return {"error": "Invalid GitHub PR URL. Format: https://github.com/owner/repo/pull/123"}
    pr_id = hashlib.md5(pr_url.encode()).hexdigest()[:8]
    try:
        job_id, created = await asyncio.to_thread(db.enqueue_job, pr_url, pr_id)
    except Exception as e:
        return {"error": f"Failed to enqueue review: {str(e)}"}
    return {
        "status": "Review started" if created else "Review already in progress",
        "pr_url": pr_url, "pr_id": pr_id, "job_id": job_id,
    }


@app.get("/history")
def history(x_api_key: str = Header(...)):
    verify_api_key(x_api_key)
    try:
        return db.get_all_reviews()
    except Exception as e:
        return {"error": str(e)}


@app.get("/history/{pr_id}")
def history_by_pr(pr_id: str, x_api_key: str = Header(...)):
    verify_api_key(x_api_key)
    try:
        return db.get_reviews_by_pr(pr_id)
    except Exception as e:
        return {"error": str(e)}

@app.get("/export/{pr_id}")
def export_report(pr_id: str, x_api_key: str = Header(...)):
    verify_api_key(x_api_key)
    reviews = db.get_reviews_by_pr(pr_id)
    if not reviews:
        raise HTTPException(status_code=404, detail="No reviews for this PR")
    md = build_markdown(reviews[0]["pr_url"], reviews)
    return PlainTextResponse(
        md,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="review-{pr_id}.md"'},
    )


@app.websocket("/ws/{pr_id}")
async def websocket_endpoint(websocket: WebSocket, pr_id: str):
    await websocket.accept()
    last_id, last_status = 0, None
    try:
        while True:
            # read status BEFORE reviews so a "done" job never has unsent rows
            job = await asyncio.to_thread(db.get_latest_job, pr_id)
            if job:
                rows = await asyncio.to_thread(db.get_job_reviews_after, job["id"], last_id)
                for rid, review in rows:
                    await websocket.send_json(review)
                    last_id = rid
                if job["status"] in ("done", "failed"):
                    msg = {"done": True, "pr_id": pr_id}
                    if job["status"] == "failed":
                        msg["error"] = job["error"]
                    await websocket.send_json(msg)
                    await websocket.close()
                    return
                if job["status"] == "waiting_quota" and last_status != "waiting_quota":
                    await websocket.send_json({
                        "status": "waiting_quota",
                        "resume_at": job["run_after"].isoformat(),
                    })
                last_status = job["status"]
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"WebSocket error: {e}")