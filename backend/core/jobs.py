import os
import uuid
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from backend.core.agent import run_pipeline
from backend.core.storage import save_note

# In-memory store: {job_id: {status, progress, result, transcript, language, source_file, error, created_at}}
JOBS = {}
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="notes-worker")
_JOB_SLOTS = threading.BoundedSemaphore(10)


class JobQueueFull(Exception):
    """Raised when the two workers and bounded waiting queue are full."""


def _run_queued_job(*args):
    try:
        _process_job(*args)
    finally:
        _JOB_SLOTS.release()


def create_job() -> str:
    """Initializes a new job in the memory store and returns its UUID."""
    job_id = str(uuid.uuid4())
    JOBS[job_id] = {
        "status": "queued",
        "progress": "Job queued...",
        "result": None,
        "transcript": None,
        "segments": [],
        "language": "en",
        "source_file": None,
        "error": None,
        "created_at": datetime.now().isoformat()
    }
    return job_id

def get_job(job_id: str) -> dict:
    """Retrieves job details by ID."""
    return JOBS.get(job_id)

def _process_job(job_id: str, file_path: str, text_input: str, mode: str, original_filename: str, on_complete_cb=None):
    """Worker function that runs inside a background thread."""
    try:
        # Step 1: Obtain Transcript (Audio vs Text)
        if file_path:
            JOBS[job_id]["status"] = "transcribing"
            JOBS[job_id]["progress"] = "Transcribing audio with Whisper..."
            from backend.core.transcriber import transcribe
            trans_res = transcribe(file_path)
            transcript = trans_res["text"]
            JOBS[job_id]["segments"] = [
                {"start": segment["start"], "end": segment["end"], "text": segment["text"].strip()}
                for segment in trans_res.get("segments", []) if segment["text"].strip()
            ]
            JOBS[job_id]["language"] = trans_res.get("language", "unknown")
        else:
            transcript = text_input.strip()
            JOBS[job_id]["language"] = "en"

        JOBS[job_id]["transcript"] = transcript
        JOBS[job_id]["source_file"] = original_filename or "pasted_text"

        # Step 2: Edge Case - Very short transcript (< 30 words)
        word_count = len(transcript.split())
        if word_count < 30:
            short_res = {
                "title": "Short Transcript Notice",
                "mode": mode if mode in ["meeting", "class"] else "meeting",
                "summary": (
                    f"The provided transcript is very short ({word_count} words). "
                    "Please provide a recording or text with at least 30 words for full AI note generation. "
                    f"Raw content: \"{transcript}\""
                ),
                "notes": [{"heading": "Raw Input", "points": [transcript]}],
                "action_items": [],
                "decisions": [],
                "open_questions": [],
                "key_terms": [],
                "revision_questions": []
            }
            short_res["transcript_segments"] = JOBS[job_id]["segments"]
            JOBS[job_id]["result"] = short_res

            save_note(
                note_id=job_id,
                title=short_res["title"],
                mode=short_res["mode"],
                source_file=original_filename or "pasted_text",
                transcript=transcript,
                result_json=short_res
            )

            JOBS[job_id]["status"] = "done"
            JOBS[job_id]["progress"] = "Completed (Transcript too short for full analysis)."
            if on_complete_cb:
                on_complete_cb(job_id, JOBS[job_id])
            return

        # Step 3: Run Agent Pipeline (Detect Mode + Chunk + Map-Reduce)
        JOBS[job_id]["status"] = "summarizing"
        
        def update_progress(msg: str):
            JOBS[job_id]["progress"] = msg

        result = run_pipeline(transcript, mode=mode, progress_cb=update_progress)

        result["transcript_segments"] = JOBS[job_id]["segments"]
        JOBS[job_id]["result"] = result
        
        # A job is complete only once its result has been persisted.
        save_note(
            note_id=job_id,
            title=result.get("title", "Untitled"),
            mode=result["mode"],
            source_file=original_filename or "pasted_text",
            transcript=transcript,
            result_json=result
        )

        JOBS[job_id]["status"] = "done"
        JOBS[job_id]["progress"] = "Done!"

        if on_complete_cb:
            on_complete_cb(job_id, JOBS[job_id])

    except Exception as e:
        JOBS[job_id]["status"] = "failed"
        JOBS[job_id]["error"] = str(e)
        JOBS[job_id]["progress"] = "Failed."
        
    finally:
        # Always delete the temporary audio file after processing
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError:
                pass

def start_job(file_path: str = None, text_input: str = None, mode: str = "auto", original_filename: str = None, on_complete_cb=None) -> str:
    """Admit at most ten jobs, processed by two background workers."""
    if not _JOB_SLOTS.acquire(blocking=False):
        if file_path:
            try:
                os.remove(file_path)
            except OSError:
                pass
        raise JobQueueFull("The processing queue is full. Please try again shortly.")
    job_id = create_job()
    try:
        _EXECUTOR.submit(
            _run_queued_job,
            job_id, file_path, text_input, mode, original_filename, on_complete_cb
        )
    except Exception:
        _JOB_SLOTS.release()
        JOBS.pop(job_id, None)
        if file_path:
            try:
                os.remove(file_path)
            except OSError:
                pass
        raise
    return job_id
