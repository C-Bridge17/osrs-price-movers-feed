import io
import unittest

from PIL import Image

from scripts.update_feed import history_mover, image_sprite


class FakeResponse:
    def __init__(self, payload=None, content=b""):
        self.status_code = 200
        self._payload = payload
        self.content = content

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class FakeClient:
    def __init__(self, response):
        self.response = response

    def get(self, url, params=None):
        return self.response


class FeedTests(unittest.TestCase):
    def test_history_mover_computes_change_from_24_hour_baseline(self):
        start = 1_800_000_000
        rows = []
        for hour in range(25):
            price = 100 if hour == 0 else 110 if hour == 24 else 105
            rows.append({
                "timestamp": start + hour * 3600,
                "avgHighPrice": price + 1,
                "avgLowPrice": price - 1,
            })
        candidate = {
            "id": "123",
            "name": "Test item",
            "icon": "Test item.png",
            "turnover": 1000,
        }

        result = history_mover(
            FakeClient(FakeResponse({"data": rows})),
            candidate,
        )

        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["change"], 10.0)
        self.assertEqual(result["price"], 110)
        self.assertEqual(len(result["chart"]), 25)

    def test_image_sprite_preserves_transparency_and_pixel_grid(self):
        image = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
        for x in range(2, 6):
            for y in range(2, 6):
                image.putpixel((x, y), (235, 180, 45, 255))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")

        result = image_sprite(
            FakeClient(FakeResponse(content=buffer.getvalue())),
            "Test item.png",
        )

        rows = result["sprite"].splitlines()
        self.assertEqual(len(rows), 12)
        self.assertTrue(all(len(row) == 12 for row in rows))
        self.assertIn(".", "".join(rows))
        self.assertTrue(result["palette"])


if __name__ == "__main__":
    unittest.main()
