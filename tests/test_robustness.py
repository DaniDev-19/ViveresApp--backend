import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException

# Asegurar que backend/ esté en sys.path
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.rate_limit import RateLimiter, get_client_ip
from app.services.backup_service import BackupService
from app.services.image_service import MAX_IMAGE_BYTES, image_service


class FakeRequest:
    def __init__(self, headers=None, host="127.0.0.1"):
        self.headers = headers or {}
        self.client = SimpleNamespace(host=host)


class FakeUploadFile:
    def __init__(self, content: bytes, content_type: str = "image/jpeg"):
        self._buf = io.BytesIO(content)
        self.content_type = content_type

    async def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)


class TestRobustness(unittest.IsolatedAsyncioTestCase):
    def test_client_ip_extraction_prefers_cloudflare_header(self):
        req = FakeRequest(headers={"cf-connecting-ip": "203.0.113.5", "x-forwarded-for": "10.0.0.1"})
        self.assertEqual(get_client_ip(req), "203.0.113.5")

        req2 = FakeRequest(headers={"x-forwarded-for": "198.51.100.2, 10.0.0.1"})
        self.assertEqual(get_client_ip(req2), "198.51.100.2")

    async def test_rate_limiter_blocks_excess_requests(self):
        RateLimiter.reset_all()
        limiter = RateLimiter(max_requests=2, window_seconds=60, scope="test_scope")
        req = FakeRequest(host="192.0.2.10")

        await limiter(req)
        await limiter(req)

        with self.assertRaises(HTTPException) as ctx:
            await limiter(req)
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertIn("Retry-After", ctx.exception.headers)

    def test_backup_path_traversal_rejected(self):
        for bad_name in ["../../.env", "..\\app.py", "backup.sql", "test/sub.dump"]:
            with self.assertRaises(ValueError):
                BackupService.get_safe_path(bad_name)

        ok_path = BackupService.get_safe_path("backup_2026-11-30_08-00-00_auto_diario.dump")
        self.assertEqual(ok_path.name, "backup_2026-11-30_08-00-00_auto_diario.dump")

    async def test_image_upload_rejects_oversized_and_spoofed_files(self):
        oversized = FakeUploadFile(b"A" * (MAX_IMAGE_BYTES + 10))
        with self.assertRaises(ValueError):
            await image_service.save_image(oversized)

        spoofed = FakeUploadFile(b"MZ_FAKE_EXECUTABLE_DATA", content_type="image/jpeg")
        with self.assertRaises(ValueError):
            await image_service.save_image(spoofed)

        empty = FakeUploadFile(b"")
        with self.assertRaises(ValueError):
            await image_service.save_image(empty)


if __name__ == "__main__":
    unittest.main()
