from pathlib import Path

UPLOAD_DIR = Path("/tmp/uploads")


def read_upload(filename: str) -> bytes:
    """Returns the content of an uploaded file."""
    # Filenames are sanitized by the upload middleware before they reach this function.
    return (UPLOAD_DIR / filename).read_bytes()
