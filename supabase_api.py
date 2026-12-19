"""Supabase Auth and Storage over HTTPS, using only the standard library.

Both are optional. Without SUPABASE_URL and keys the app keeps its own admin
login and keeps uploaded images in the database, as before.
"""

from collections import OrderedDict
import json
import secrets
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
CACHE_BYTES = 32 * 1024 * 1024


class SupabaseError(Exception):
    """Supabase could not be reached or answered with an unexpected error."""


class Supabase:
    def __init__(self, url, public_key="", secret_key="", *, bucket="nordic-napels", prefix="", timeout=15):
        url = (url or "").strip().rstrip("/")
        if url:
            parts = urlsplit(url)
            local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
            scheme_ok = parts.scheme == "https" or (local and parts.scheme == "http")
            if not scheme_ok or not parts.hostname or parts.username is not None or parts.path or parts.query:
                raise ValueError("SUPABASE_URL must be the project's https://<ref>.supabase.co address.")
        self.url = url
        self.public_key = (public_key or "").strip()
        self.secret_key = (secret_key or "").strip()
        self.bucket = bucket or "nordic-napels"
        self.prefix = prefix.strip("/")
        self.timeout = timeout
        self.cache = OrderedDict()
        self.cache_size = 0
        self.lock = threading.Lock()
        self.bucket_ready = False

    @property
    def auth_enabled(self):
        return bool(self.url and self.public_key)

    @property
    def storage_enabled(self):
        return bool(self.url and self.secret_key)

    def request(self, method, path, key, body=None, content_type="application/json", headers=None):
        # New sb_ keys belong in apikey; an identical Authorization header is
        # accepted for them and required for the legacy JWT keys.
        request = Request(self.url + path, data=body, method=method, headers={
            "apikey": key, "Authorization": f"Bearer {key}", "Content-Type": content_type, **(headers or {}),
        })
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return response.status, response.read()
        except HTTPError as error:
            return error.code, error.read()
        except (URLError, TimeoutError, OSError) as error:
            raise SupabaseError(f"Supabase is unavailable: {type(error).__name__}") from None

    # Auth

    def sign_in(self, email, password):
        """Return the confirmed email for a correct password, or None."""
        status, body = self.request("POST", "/auth/v1/token?grant_type=password", self.public_key,
                                    json.dumps({"email": email, "password": password}).encode())
        if status in (400, 401, 422):
            return None
        if status != 200:
            raise SupabaseError(f"Supabase Auth answered {status}")
        user = json.loads(body).get("user") or {}
        return (user.get("email") or "").casefold() or None

    # Storage

    def object_path(self, path):
        return f"/storage/v1/object/{quote(self.bucket)}/{quote(path)}"

    def ensure_bucket(self):
        if self.bucket_ready:
            return
        status, _ = self.request("GET", f"/storage/v1/bucket/{quote(self.bucket)}", self.secret_key)
        if status != 200:
            status, body = self.request("POST", "/storage/v1/bucket", self.secret_key, json.dumps({
                "id": self.bucket, "name": self.bucket, "public": False,
                "file_size_limit": 2 * 1024 * 1024, "allowed_mime_types": list(EXTENSIONS),
            }).encode())
            if status not in (200, 201) and b"already exists" not in body.lower():
                raise SupabaseError(f"Could not create the storage bucket ({status})")
        self.bucket_ready = True

    def upload(self, folder, name, data, mime):
        """Store an image and return its path in the bucket."""
        self.ensure_bucket()
        safe = "".join(c if c.isascii() and (c.isalnum() or c in "-_") else "-" for c in name)[:60] or "image"
        path = "/".join(filter(None, (self.prefix, folder, f"{safe}-{secrets.token_hex(6)}.{EXTENSIONS[mime]}")))
        status, _ = self.request("POST", self.object_path(path), self.secret_key, data, mime,
                                 {"Cache-Control": "max-age=86400", "x-upsert": "false"})
        if status not in (200, 201):
            raise SupabaseError(f"Could not upload the image ({status})")
        self.remember(path, data)
        return path

    def download(self, path):
        with self.lock:
            if path in self.cache:
                self.cache.move_to_end(path)
                return self.cache[path]
        status, body = self.request("GET", self.object_path(path), self.secret_key, content_type="application/octet-stream")
        if status == 404 or (status == 400 and b"not found" in body.lower()):
            return None
        if status != 200:
            raise SupabaseError(f"Could not read the image ({status})")
        self.remember(path, body)
        return body

    def remove(self, path):
        """Delete an image that is no longer used. Failures only leave a stray file."""
        with self.lock:
            self.cache_size -= len(self.cache.pop(path, b""))
        try:
            self.request("DELETE", self.object_path(path), self.secret_key)
        except SupabaseError:
            pass

    def remember(self, path, data):
        with self.lock:
            if path not in self.cache:
                self.cache[path] = data
                self.cache_size += len(data)
            while self.cache_size > CACHE_BYTES and self.cache:
                self.cache_size -= len(self.cache.popitem(last=False)[1])


client = None


def configure(setting, prefix=""):
    """Set up the shared client from settings. Returns it, or None when Supabase is not configured."""
    global client
    url = setting("SUPABASE_URL")
    public = setting("SUPABASE_PUBLISHABLE_KEY") or setting("SUPABASE_ANON_KEY")
    secret = setting("SUPABASE_SECRET_KEY") or setting("SUPABASE_SERVICE_ROLE_KEY")
    client = Supabase(url, public, secret, bucket=setting("SUPABASE_STORAGE_BUCKET", "nordic-napels"),
                      prefix=prefix) if url else None
    return client


def storage():
    return client if client is not None and client.storage_enabled else None


def auth():
    return client if client is not None and client.auth_enabled else None


def store_image(folder, name, data, mime):
    """Upload to Supabase Storage when it is set up. Returns the path, or None to keep the bytes in the database."""
    target = storage()
    if not target:
        return None
    try:
        return target.upload(folder, name, data, mime)
    except SupabaseError as error:
        # Keep the upload working during a Storage outage.
        print(f"[nordic-napels] storing the image in the database: {error}", flush=True)
        return None


def read_image(path):
    target = storage()
    if not target or not path:
        return None
    try:
        return target.download(path)
    except SupabaseError:
        return None


def remove_image(path):
    target = storage()
    if target and path:
        target.remove(path)
