"""校验单个正向 JPEG；先检查实际头部尺寸，再进行有像素上限的完整解码。"""

from io import BytesIO
import struct

from PIL import Image, UnidentifiedImageError

from eyeguide.domain.identity import IdentityError


def validate_jpeg(
    data: bytes, width: int, height: int, max_width: int, max_height: int, max_pixels: int
) -> None:
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise IdentityError("BAD_FRAME", "需要完整的单个 JPEG 图像")
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format != "JPEG":
                raise IdentityError("BAD_FRAME", "图像格式必须为 JPEG")
            actual_width, actual_height = image.size
            if (actual_width <= 0 or actual_height <= 0 or actual_width > max_width
                    or actual_height > max_height or actual_width * actual_height > max_pixels):
                raise IdentityError("FRAME_TOO_LARGE", "实际图像尺寸超出限制")
            if (width, height) != image.size:
                raise IdentityError("BAD_FRAME", "声明尺寸与实际图像不一致")
            if image.getexif().get(274, 1) != 1:
                raise IdentityError("BAD_FRAME", "图像须先旋转为正向")
            # JPEG 的 verify 不替代完整像素解码；load 会拒绝截断的扫描数据。
            image.load()
    except Image.DecompressionBombError as error:
        raise IdentityError("FRAME_TOO_LARGE", "实际图像尺寸超出限制") from error
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, struct.error) as error:
        raise IdentityError("BAD_FRAME", "图像无法完整解码") from error
