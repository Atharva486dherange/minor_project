import sys
import uuid
import json
import io
from pathlib import Path
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from werkzeug.exceptions import RequestEntityTooLarge, HTTPException

# Ensure project root is on sys.path so 'python backend/app.py' resolves imports cleanly
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.config import UPLOAD_DIR
from backend.core.jobs import start_job, get_job, JobQueueFull
from backend.core.quiz import generate_quiz
from backend.core.llm_client import LLMError
from backend.core.docs import extract_text_from_file, ask_document_question, DocError
from backend.core.storage import init_db, list_notes, get_note, delete_note
from backend.core.exporter import to_markdown, to_pdf
from backend.core.youtube import extract_youtube_id, fetch_youtube_transcript, YouTubeError
from backend.core.writing import (
    paraphrase_text,
    detect_ai_text,
    humanize_text,
    check_grammar_text,
    translate_text,
    WritingError
)

app = Flask(__name__)
CORS(app)  # Allows HTML frontend to communicate with Flask from any origin

# Initialize SQLite database
init_db()

# Upload rules: Max 50 MB
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024
ALLOWED_EXTENSIONS = {'.mp3', '.wav', '.m4a', '.mp4', '.txt', '.pdf'}

@app.errorhandler(RequestEntityTooLarge)
def handle_file_too_large(e):
    return jsonify({"error": "File is too large. Maximum allowed size is 50 MB."}), 413

@app.errorhandler(JobQueueFull)
def handle_queue_full(e):
    return jsonify({"error": str(e)}), 503, {"Retry-After": "5"}

@app.errorhandler(Exception)
def handle_unexpected_error(e):
    if isinstance(e, HTTPException):
        return jsonify({"error": e.description}), e.code
    return jsonify({"error": f"Internal server error: {str(e)}"}), 500

@app.route('/')
def serve_index():
    return send_file(ROOT_DIR / 'frontend' / 'index.html')

@app.route('/style.css')
def serve_style():
    return send_file(ROOT_DIR / 'frontend' / 'style.css', mimetype='text/css')

@app.route('/quiz.js')
def serve_quiz_script():
    return send_file(ROOT_DIR / 'frontend' / 'quiz.js', mimetype='text/javascript')

@app.route('/workspace.js')
def serve_workspace_script():
    return send_file(ROOT_DIR / 'frontend' / 'workspace.js', mimetype='text/javascript')

@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({"status": "ok", "message": "Backend is running!"}), 200

# ----------------- Notes Agent Jobs API -----------------

@app.route('/api/jobs', methods=['POST'])
def create_job_route():
    mode = request.form.get('mode', 'auto').lower()
    if mode not in {'auto', 'meeting', 'class'}:
        return jsonify({"error": "Invalid mode. Choose 'auto', 'meeting', or 'class'."}), 400

    # Case 1: File uploaded (Audio or Document)
    if 'file' in request.files and request.files['file'].filename != '':
        file = request.files['file']
        orig_filename = file.filename
        ext = Path(orig_filename).suffix.lower()

        if ext not in ALLOWED_EXTENSIONS:
            return jsonify({
                "error": f"Unsupported file extension '{ext}'. Allowed: mp3, wav, m4a, mp4, txt, pdf."
            }), 400

        # Save to temp file with random UUID name
        temp_filename = f"{uuid.uuid4()}{ext}"
        save_path = UPLOAD_DIR / temp_filename
        file.save(str(save_path))

        if save_path.stat().st_size == 0:
            save_path.unlink(missing_ok=True)
            return jsonify({"error": "Uploaded file is empty (0 bytes)."}), 400

        # If it's a document file (.pdf or .txt), extract text directly
        if ext in {'.pdf', '.txt'}:
            try:
                extracted_text = extract_text_from_file(str(save_path))
                save_path.unlink(missing_ok=True)
                job_id = start_job(
                    text_input=extracted_text,
                    mode=mode,
                    original_filename=orig_filename
                )
                return jsonify({"job_id": job_id, "type": "document"}), 202
            except DocError as e:
                save_path.unlink(missing_ok=True)
                return jsonify({"error": str(e)}), 400

        # Audio / Video file: process with Whisper
        job_id = start_job(
            file_path=str(save_path),
            mode=mode,
            original_filename=orig_filename
        )
        return jsonify({"job_id": job_id, "type": "audio"}), 202

    # Case 2: Pasted text transcript / link text
    text_input = request.form.get('text', '').strip()
    if text_input:
        # Check if the input is a YouTube URL or Video ID
        yt_id = extract_youtube_id(text_input)
        if yt_id and ('youtube.com' in text_input or 'youtu.be' in text_input or len(text_input) == 11):
            try:
                yt_transcript = fetch_youtube_transcript(yt_id)
                job_id = start_job(
                    text_input=yt_transcript,
                    mode=mode,
                    original_filename=f"YouTube: {yt_id}"
                )
                return jsonify({"job_id": job_id, "type": "youtube"}), 202
            except YouTubeError as yt_err:
                return jsonify({"error": str(yt_err)}), 400

        job_id = start_job(
            text_input=text_input,
            mode=mode,
            original_filename="pasted_text.txt"
        )
        return jsonify({"job_id": job_id, "type": "text"}), 202

    return jsonify({"error": "Please provide either a media file, document, or text."}), 400

@app.route('/api/jobs/<job_id>', methods=['GET'])
def get_job_route(job_id):
    job = get_job(job_id)
    if not job:
        return jsonify({"error": "Job not found."}), 404

    response = {
        "status": job["status"],
        "progress": job["progress"],
        "job_id": job_id
    }
    if job["status"] in {"summarizing", "done", "failed"} and job.get("transcript") is not None:
        response["transcript"] = job["transcript"]
        response["segments"] = job.get("segments", [])
    if job["status"] == "done":
        response["result"] = job["result"]
        response["language"] = job["language"]
        response["source_file"] = job.get("source_file", "")
    elif job["status"] == "failed":
        response["error"] = job["error"]

    return jsonify(response), 200

# ----------------- History & Storage API -----------------

@app.route('/api/history', methods=['GET'])
def get_history_route():
    try:
        return jsonify(list_notes()), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/history/<note_id>', methods=['GET'])
def get_single_history_route(note_id):
    note = get_note(note_id)
    if not note:
        return jsonify({"error": "Note not found."}), 404

    return jsonify({
        "status": "done",
        "job_id": note["id"],
        "title": note["title"],
        "mode": note["mode"],
        "source_file": note["source_file"],
        "created_at": note["created_at"],
        "result": note["result_json"],
        "transcript": note["transcript"],
        "language": "en"
    }), 200

@app.route('/api/history/<note_id>', methods=['DELETE'])
def delete_history_route(note_id):
    try:
        delete_note(note_id)
        return jsonify({"status": "deleted", "id": note_id}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ----------------- Exporter API (PDF & Markdown) -----------------

@app.route('/api/export/<note_id>', methods=['GET'])
def export_note_route(note_id):
    fmt = request.args.get('format', 'md').lower()
    note = get_note(note_id)
    if not note:
        return jsonify({"error": "Note not found."}), 404

    result_data = note["result_json"]
    safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in note.get("title", "notes")[:30])

    if fmt == 'pdf':
        try:
            pdf_bytes = to_pdf(result_data)
            return send_file(
                io.BytesIO(pdf_bytes),
                mimetype='application/pdf',
                as_attachment=True,
                download_name=f"{safe_title}_{note_id[:8]}.pdf"
            )
        except Exception as e:
            return jsonify({"error": f"PDF export failed: {str(e)}"}), 500
    else:
        md_text = to_markdown(result_data)
        return send_file(
            io.BytesIO(md_text.encode('utf-8')),
            mimetype='text/markdown',
            as_attachment=True,
            download_name=f"{safe_title}_{note_id[:8]}.md"
        )

# ----------------- Document Q&A / Ask Your Doc API -----------------

@app.route('/api/docs/qa', methods=['POST'])
def doc_qa_route():
    data = request.get_json(silent=True) or request.form
    doc_text = data.get('document_text', '').strip()
    question = data.get('question', '').strip()

    if not doc_text or not question:
        return jsonify({"error": "Both 'document_text' and 'question' are required."}), 400

    try:
        answer = ask_document_question(doc_text, question)
        return jsonify({"answer": answer}), 200
    except DocError as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/docs/quiz', methods=['POST'])
def document_quiz_route():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Please send a JSON object."}), 400
    document_text = data.get('document_text', '')
    topic = data.get('topic', '')
    difficulty = data.get('difficulty', 'medium')
    count = data.get('count', 5)
    if not all(isinstance(value, str) for value in [document_text, topic, difficulty]):
        return jsonify({"error": "Document, topic, and difficulty must be text."}), 400
    if len(document_text) > 500000 or len(topic) > 1000:
        return jsonify({"error": "Document or topic is too long."}), 400
    if not document_text.strip() and not topic.strip():
        return jsonify({"error": "Provide document text or an exam topic."}), 400
    if type(count) is not int or not 1 <= count <= 10 or difficulty not in {'easy', 'medium', 'hard'}:
        return jsonify({"error": "Choose 1–10 questions and easy, medium, or hard difficulty."}), 400
    try:
        return jsonify(generate_quiz(document_text, topic, count, difficulty)), 200
    except LLMError:
        app.logger.exception("Quiz generation service failed")
        return jsonify({"error": "The AI service could not create a quiz. Please try again."}), 502
    except ValueError as error:
        return jsonify({"error": str(error)}), 422


# ----------------- ZeroGPT / AI Writing Suite API -----------------

@app.route('/api/writing/paraphrase', methods=['POST'])
def paraphrase_route():
    data = request.get_json(silent=True) or request.form
    text = data.get('text', '').strip()
    tone = data.get('tone', 'Standard')
    thinking = bool(data.get('thinking', False))

    if not text:
        return jsonify({"error": "Please provide text to paraphrase."}), 400

    try:
        result = paraphrase_text(text, tone=tone, thinking=thinking)
        return jsonify(result), 200
    except WritingError as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/writing/detect', methods=['POST'])
def detect_ai_route():
    data = request.get_json(silent=True) or request.form
    text = data.get('text', '').strip()

    if not text:
        return jsonify({"error": "Please provide text to analyze."}), 400

    try:
        result = detect_ai_text(text)
        return jsonify(result), 200
    except WritingError as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/writing/humanize', methods=['POST'])
def humanize_route():
    data = request.get_json(silent=True) or request.form
    text = data.get('text', '').strip()

    if not text:
        return jsonify({"error": "Please provide text to humanize."}), 400

    try:
        result = humanize_text(text)
        return jsonify(result), 200
    except WritingError as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/writing/grammar', methods=['POST'])
def grammar_route():
    data = request.get_json(silent=True) or request.form
    text = data.get('text', '').strip()

    if not text:
        return jsonify({"error": "Please provide text to check."}), 400

    try:
        result = check_grammar_text(text)
        return jsonify(result), 200
    except WritingError as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/writing/translate', methods=['POST'])
def translate_route():
    data = request.get_json(silent=True) or request.form
    text = data.get('text', '').strip()
    target_lang = data.get('target_language', 'Spanish')

    if not text:
        return jsonify({"error": "Please provide text to translate."}), 400

    try:
        result = translate_text(text, target_language=target_lang)
        return jsonify(result), 200
    except WritingError as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)
