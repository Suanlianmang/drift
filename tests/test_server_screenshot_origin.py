"""t-010: Origin check on screenshot upload."""

from drift import paths
from drift.db import entities as entities_db
from drift.db import variants as variants_db
from tests.serverutil import ServerCase

_BOUNDARY = "XBOUNDARYX"
_MULTIPART = (
    f"--{_BOUNDARY}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.png\"\r\n"
    f"Content-Type: image/png\r\n\r\nPNGDATA\r\n--{_BOUNDARY}--\r\n"
).encode()
_CT = {"Content-Type": f"multipart/form-data; boundary={_BOUNDARY}"}


class ScreenshotOrigin(ServerCase):
    def setUp(self) -> None:
        super().setUp()
        screen = entities_db.create_entity("screen", "home")
        self.variant = variants_db.create_variant("screen", screen["id"], "a.html")
        self.path = f"/variants/screen/{self.variant['id']}/screenshot"
        self.shot = paths.SCREENSHOTS_DIR / f"screen_variant_{self.variant['id']}.png"

    def _stored(self):
        from drift.db import get_db
        conn = get_db()
        try:
            return conn.execute("SELECT screenshot FROM screen_variants WHERE id = ?",
                                (self.variant["id"],)).fetchone()[0]
        finally:
            conn.close()

    def test_mismatched_origin_rejected_and_legit_uploads_still_work(self):
        # Cross-site page must not write files or touch DB via upload; no-Origin/same-origin still 200.
        before = self._stored()
        status, payload = self.request("POST", self.path, headers={**_CT, "Origin": "http://evil.example"},
                                       body=_MULTIPART)
        self.assertEqual(status, 403)
        self.assertIn(b"cross-origin request rejected", payload)
        self.assertFalse(self.shot.exists())
        self.assertEqual(self._stored(), before)
        # Legit uploads (curl/CLI, same-origin UI) keep working afterwards.
        status, _ = self.request("POST", self.path, headers=_CT, body=_MULTIPART)
        self.assertEqual(status, 200)
        self.shot.unlink()
        origin = {**_CT, "Origin": f"http://127.0.0.1:{self.port}"}
        status, _ = self.request("POST", self.path, headers=origin, body=_MULTIPART)
        self.assertEqual(status, 200)
        self.assertTrue(self.shot.exists())
