"""
Security & Input/File Validation Utilities.
Provides:
- Safe HTML sanitization (allowlist-based via BeautifulSoup) to prevent XSS
- Regex escaping to prevent MongoDB ReDoS / regex injection
- Strict multi-format file validation (extension, magic bytes, real byte size)
- Safe path resolution preventing path traversal
"""

import os
import re
import uuid
from urllib.parse import urlparse
from bs4 import BeautifulSoup
from werkzeug.utils import secure_filename

ALLOWED_HTML_TAGS = {
    "p", "br", "b", "strong", "i", "em", "u", "s", "strike",
    "ul", "ol", "li", "blockquote", "h4", "h5", "h6", "hr", "a", "span"
}

ALLOWED_HTML_ATTRS = {
    "a": {"href", "title", "target", "rel"},
    "span": {"class"}
}

SAFE_URL_PREFIXES = ("http://", "https://", "/")

ALLOWED_APP_DOC_EXTENSIONS = {"pdf", "docx", "doc", "xlsx", "xls", "png", "jpg", "jpeg", "txt"}
ALLOWED_NEWS_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
ALLOWED_NEWS_DOC_EXTENSIONS = {"pdf", "docx", "doc", "xlsx", "xls", "png", "jpg", "jpeg", "txt"}


def is_safe_redirect_url(target, request_host_url=None):
    """
    Validates redirect destinations against Open Redirect / Phishing attacks.
    Allows only same-origin URLs or safe single-slash relative paths (blocks '//', '\\', javascript:, etc.).
    """
    if not target or not isinstance(target, str):
        return False
    cleaned = target.strip()
    if any(ch in cleaned for ch in ("\r", "\n", "\t", "\\")):
        return False
    parsed = urlparse(cleaned)
    if not parsed.scheme and not parsed.netloc:
        return cleaned.startswith("/") and not cleaned.startswith("//")
    if request_host_url and parsed.scheme in ("http", "https"):
        host_parsed = urlparse(request_host_url)
        return parsed.netloc == host_parsed.netloc
    return False


def safe_redirect_target(target, fallback, request_host_url=None):
    """Returns `target` only if it passes same-origin open-redirect validation; else `fallback`."""
    if is_safe_redirect_url(target, request_host_url=request_host_url):
        return target.strip()
    return fallback


def escape_regex(text):
    """Safely escapes user input before embedding inside a MongoDB $regex."""
    if not text or not isinstance(text, str):
        return ""
    return re.escape(text.strip()[:120])


def sanitize_html(raw_html):
    """
    Sanitizes submitted HTML content using an explicit allowlist of tags and attributes.
    Strips <script>, <iframe>, <style>, <object>, <embed>, inline JS event handlers (on*),
    and dangerous javascript:/data:/vbscript: URIs.
    """
    if not raw_html or not isinstance(raw_html, str):
        return ""

    # Normalize plain newlines if text has no HTML block tags
    text = raw_html.strip()
    soup = BeautifulSoup(text, "html.parser")

    # Completely decompose dangerous container tags and their inner contents
    for dangerous in soup.find_all(["script", "style", "iframe", "object", "embed", "form", "input", "meta", "link", "svg"]):
        dangerous.decompose()

    for tag in list(soup.find_all(True)):
        tag_name = tag.name.lower()
        if tag_name not in ALLOWED_HTML_TAGS:
            tag.unwrap()
            continue

        # Filter attributes cleanly
        allowed_attrs = ALLOWED_HTML_ATTRS.get(tag_name, set())
        new_attrs = {}
        for attr_name, attr_val in list(tag.attrs.items()):
            lower_attr = attr_name.lower()
            if lower_attr.startswith("on"):
                continue
            if lower_attr not in allowed_attrs:
                continue

            if tag_name == "a" and lower_attr == "href":
                href = re.sub(r"[\x00-\x20\x7f]+", "", str(attr_val)).strip()
                lower_href = href.lower()
                if lower_href.startswith("//") or not any(lower_href.startswith(prefix) for prefix in SAFE_URL_PREFIXES):
                    continue
                new_attrs["href"] = href
                new_attrs["rel"] = "noopener noreferrer"
                new_attrs["target"] = "_blank"
            elif lower_attr == "class":
                # Allow only benign Bootstrap spacing/text classes
                if isinstance(attr_val, list):
                    safe_classes = [c for c in attr_val if re.match(r"^[a-zA-Z0-9_\-]+$", c)]
                    if safe_classes:
                        new_attrs["class"] = " ".join(safe_classes)
                elif isinstance(attr_val, str) and re.match(r"^[a-zA-Z0-9_\-\s]+$", attr_val):
                    new_attrs["class"] = attr_val
            else:
                new_attrs[lower_attr] = str(attr_val)

        tag.attrs = new_attrs

    return str(soup).strip()


def validate_magic_bytes(header_bytes, ext):
    """
    Validates file header magic bytes / signatures against the declared extension
    so disguised executables or scripts cannot pass extension-only checks.
    """
    ext = ext.lower()
    if ext == "pdf":
        return header_bytes.startswith(b"%PDF-")
    if ext == "png":
        return header_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpg", "jpeg"):
        return header_bytes.startswith(b"\xff\xd8\xff")
    if ext == "webp":
        return header_bytes.startswith(b"RIFF") and b"WEBP" in header_bytes[:16]
    if ext in ("docx", "xlsx"):
        # OOXML files are ZIP containers; reject empty or script-tagged files
        return header_bytes.startswith(b"PK\x03\x04") or header_bytes.startswith(b"PK\x05\x06")
    if ext in ("doc", "xls"):
        # Legacy MS Office OLE2 Compound Document or RTF/XML-saved doc
        return (
            header_bytes.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
            or header_bytes.startswith(b"{\\rtf")
            or header_bytes.startswith(b"PK\x03\x04")
        )
    if ext == "txt":
        # Reject binary null bytes and executable PE/ELF headers
        if b"\x00" in header_bytes or header_bytes.startswith(b"MZ") or header_bytes.startswith(b"\x7fELF"):
            return False
        try:
            header_bytes.decode("utf-8")
            return True
        except UnicodeDecodeError:
            return True  # allow latin-1 text if no null bytes
    return False


def validate_and_save_upload(file_storage, upload_dir, allowed_extensions, max_size_bytes, uploader_id=None, uploader_name=None):
    """
    Securely validates and stores an uploaded file:
    1. Checks extension against allowlist.
    2. Reads header & size to validate magic bytes and file size limit.
    3. Sanitizes filename and generates a unique UUID prefix.
    4. Prevents path traversal using realpath verification.
    Returns: (success: bool, metadata_dict or None, error_message or None)
    """
    if not file_storage or not file_storage.filename or not file_storage.filename.strip():
        return False, None, "Empty filename."

    raw_name = file_storage.filename.strip()
    if "." not in raw_name:
        return False, None, f"File '{raw_name}' is missing a valid extension."

    ext = raw_name.rsplit(".", 1)[1].lower()
    if ext not in allowed_extensions:
        return False, None, f"File '{raw_name}' has an unsupported extension (.{ext})."

    safe_orig = secure_filename(raw_name)
    if not safe_orig:
        safe_orig = f"file.{ext}"

    # Read stream to inspect magic bytes and exact size safely
    stream = file_storage.stream
    try:
        stream.seek(0)
    except Exception:
        pass
    content = stream.read(max_size_bytes + 1)
    file_size = len(content)

    if file_size == 0:
        return False, None, f"File '{safe_orig}' is empty (0 bytes)."
    if file_size > max_size_bytes:
        max_mb = round(max_size_bytes / (1024 * 1024), 1)
        return False, None, f"File '{safe_orig}' exceeds the maximum allowed size of {max_mb} MB."

    if not validate_magic_bytes(content[:64], ext):
        return False, None, f"File '{safe_orig}' failed content signature verification for .{ext} format."

    os.makedirs(upload_dir, exist_ok=True)
    unique_name = f"{uuid.uuid4().hex[:12]}_{safe_orig}"
    real_dir = os.path.realpath(upload_dir)
    save_path = os.path.realpath(os.path.join(real_dir, unique_name))

    if not save_path.startswith(real_dir + os.sep):
        return False, None, "Invalid file storage path."

    with open(save_path, "wb") as fp:
        fp.write(content)

    from datetime import datetime, timezone
    meta = {
        "filename": unique_name,
        "original_name": safe_orig,
        "file_type": ext,
        "file_size": file_size,
        "uploader_id": uploader_id,
        "uploader_name": uploader_name or "",
        "uploaded_at": datetime.now(timezone.utc)
    }
    return True, meta, None


def safe_resolve_upload_path(upload_dir, filename):
    """Safely resolves a stored filename inside upload_dir, blocking path traversal."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    if os.path.basename(filename) != filename:
        return None
    real_dir = os.path.realpath(upload_dir)
    target = os.path.realpath(os.path.join(real_dir, filename))
    if not target.startswith(real_dir + os.sep):
        return None
    if not os.path.isfile(target):
        return None
    return filename
