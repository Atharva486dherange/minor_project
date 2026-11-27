import os
import threading
import torch
import whisper
import warnings
from backend.config import WHISPER_MODEL

# Suppress FP16 CPU warning from whisper
warnings.filterwarnings("ignore", message="FP16 is not supported on CPU; using FP32 instead")

# Lazy global singleton instance
_whisper_model = None
_model_lock = threading.Lock()
_transcription_lock = threading.Lock()

class TranscriptionError(Exception):
    """Custom exception raised when audio transcription fails."""
    pass

def get_whisper_model():
    """Loads the Whisper model into memory once and reuses the instance."""
    global _whisper_model
    with _model_lock:
        if _whisper_model is None:
            try:
                _whisper_model = whisper.load_model(WHISPER_MODEL)
            except Exception as e:
                raise TranscriptionError(f"Failed to load Whisper model '{WHISPER_MODEL}': {str(e)}")
    return _whisper_model

def transcribe(audio_path: str) -> dict:
    """
    Transcribes an audio file into text using OpenAI Whisper.
    
    Args:
        audio_path (str): Path to the audio file (mp3, wav, m4a, mp4).
        
    Returns:
        dict: {
            "text": str,
            "segments": list,
            "language": str
        }
        
    Raises:
        TranscriptionError: If the file is missing, empty, unreadable, or contains no speech.
    """
    if not os.path.exists(audio_path):
        raise TranscriptionError(f"Audio file not found at path: {audio_path}")
        
    if os.path.getsize(audio_path) == 0:
        raise TranscriptionError("The provided audio file is empty (0 bytes).")
        
    model = get_whisper_model()
    
    # Use FP16 only if a CUDA-capable GPU is available; use FP32 on CPU
    use_fp16 = torch.cuda.is_available()
    
    try:
        with _transcription_lock:
            result = model.transcribe(audio_path, fp16=use_fp16)
    except Exception as e:
        raise TranscriptionError(f"Whisper failed to process audio: {str(e)}")
        
    clean_text = result.get("text", "").strip()
    if not clean_text:
        raise TranscriptionError("No audible speech could be detected in this recording.")
        
    return {
        "text": clean_text,
        "segments": result.get("segments", []),
        "language": result.get("language", "unknown")
    }
