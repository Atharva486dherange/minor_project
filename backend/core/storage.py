import sqlite3
import json
from contextlib import contextmanager
from backend.config import DB_PATH

@contextmanager
def get_db():
    """Establishes a connection to the SQLite database."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # Allows accessing columns by name (like a dictionary)
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def init_db():
    """Creates the notes table if it doesn't exist yet."""
    with get_db() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY,
                created_at TEXT,
                title TEXT,
                mode TEXT,
                source_file TEXT,
                transcript TEXT,
                result_json TEXT
            )
        ''')

def save_note(note_id: str, title: str, mode: str, source_file: str, transcript: str, result_json: dict):
    """Inserts a new generated note into the database."""
    from datetime import datetime
    with get_db() as conn:
        conn.execute('''
            INSERT INTO notes (id, created_at, title, mode, source_file, transcript, result_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            note_id, 
            datetime.now().isoformat(), 
            title, 
            mode, 
            source_file, 
            transcript, 
            json.dumps(result_json)
        ))

def get_note(note_id: str) -> dict:
    """Fetches a specific note by its UUID."""
    with get_db() as conn:
        row = conn.execute('SELECT * FROM notes WHERE id = ?', (note_id,)).fetchone()
        if row:
            data = dict(row)
            data["result_json"] = json.loads(data["result_json"])
            data["mode"] = data["result_json"].get("mode", data["mode"])
            return data
        return None

def list_notes() -> list:
    """Returns a lightweight list of all notes for the history sidebar/table."""
    with get_db() as conn:
        rows = conn.execute('SELECT id, created_at, title, mode, source_file, result_json FROM notes ORDER BY created_at DESC').fetchall()
        notes = []
        for row in rows:
            note = dict(row)
            result = json.loads(note.pop("result_json"))
            note["mode"] = result.get("mode", note["mode"])
            notes.append(note)
        return notes

def delete_note(note_id: str):
    """Removes a note from the database."""
    with get_db() as conn:
        conn.execute('DELETE FROM notes WHERE id = ?', (note_id,))
