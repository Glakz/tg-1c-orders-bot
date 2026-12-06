"""Модуль сжатия, нормализации и кодирования фото договоров в Base64."""

import asyncio
import base64
from io import BytesIO
from PIL import Image, ImageOps

MAX_INPUT_BYTES = 15 * 1024 * 1024  # Лимит входящего файла: 15 МБ
MAX_SIDE_PX = 1280
JPEG_QUALITY = 82
Image.MAX_IMAGE_PIXELS = 40_000_000  # Защита от decompression bomb


def _process_image_sync(raw_bytes: bytes) -> tuple[str, str]:
    """Синхронно сжимает изображение до 1280px, конвертирует в JPEG и кодирует в Base64."""
    if len(raw_bytes) > MAX_INPUT_BYTES:
        raise ValueError("Размер файла превышает допустимый лимит 15 МБ")

    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")

            img.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX), Image.Resampling.LANCZOS)

            output_buffer = BytesIO()
            img.save(output_buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            jpeg_bytes = output_buffer.getvalue()
    except Exception as exc:
        raise ValueError(f"Не удалось обработать изображение: {exc}") from exc

    encoded_base64 = base64.b64encode(jpeg_bytes).decode("ascii")
    return encoded_base64, "jpg"


async def prepare_photo_for_onec(raw_bytes: bytes) -> tuple[str, str]:
    """Асинхронно подготавливает изображение в отдельном потоке, не блокируя event loop."""
    return await asyncio.to_thread(_process_image_sync, raw_bytes)
