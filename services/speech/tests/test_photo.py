"""The photo quality check, on the data pack's three test images and a few
made here. No network: the model call isn't tested."""
import io
from pathlib import Path

import pytest
from PIL import Image, ImageFilter

from app import photo

IMAGES = Path(__file__).resolve().parents[3] / "data-pack" / "images" / "quality_tests"


def check(path: Path) -> str | None:
    return photo.problem(photo.measure(photo.open_image(path.read_bytes())))


def jpeg(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "JPEG")
    return out.getvalue()


def test_data_pack_images():
    assert check(IMAGES / "leaf_clear_synthetic.jpg") is None
    assert check(IMAGES / "leaf_too_dark.jpg") == "dark"
    assert check(IMAGES / "leaf_blurry.jpg") == "blurry"


def test_dark_is_reported_before_blurry():
    # a dark photo also has no edges; "too dark" is the advice that helps
    stats = photo.measure(photo.open_image((IMAGES / "leaf_too_dark.jpg").read_bytes()))
    assert stats["sharpness"] < photo.BLURRY_BELOW and photo.problem(stats) == "dark"


def test_washed_out_photo():
    assert photo.problem(photo.measure(Image.new("RGB", (400, 300), (250, 250, 250)))) == "bright"


def test_blurring_a_clear_photo_makes_it_blurry():
    img = photo.open_image((IMAGES / "leaf_clear_synthetic.jpg").read_bytes())
    assert photo.problem(photo.measure(img.filter(ImageFilter.GaussianBlur(8)))) == "blurry"


def test_not_a_photo():
    with pytest.raises(photo.NotAPhoto):
        photo.open_image(b"%PDF-1.4 not an image")


def test_copy_for_the_model_is_small_and_has_no_exif():
    big = Image.new("RGB", (4000, 3000), (60, 140, 60))
    exif = Image.Exif()
    exif[0x8825] = {2: (18, 0, 0)}          # GPS info
    raw = io.BytesIO()
    big.save(raw, "JPEG", exif=exif)
    sent = Image.open(io.BytesIO(photo.for_model(photo.open_image(raw.getvalue()))))
    assert max(sent.size) == photo.SEND_SIDE
    assert not sent.getexif()


def test_phone_rotation_is_applied():
    img = Image.new("RGB", (400, 200), (60, 140, 60))
    exif = Image.Exif()
    exif[0x0112] = 6                        # taken with the phone held upright
    raw = io.BytesIO()
    img.save(raw, "JPEG", exif=exif)
    assert photo.open_image(raw.getvalue()).size == (200, 400)
