"""Local pixel conversion and verified metadata writing."""
import json
import os
import re
import shutil
import subprocess
import unicodedata
import warnings
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageCms, ImageOps, features

EXT = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
EXIF_HELP = ("Для чтения и записи метаданных установите ExifTool. В Windows распакуйте комплект, "
             "переименуйте exiftool(-k).exe в exiftool.exe, сохраните рядом папку exiftool_files "
             "и добавьте каталог в PATH либо задайте COCE_ECHO_EXIFTOOL полным путём к программе.")


def executable():
    return shutil.which(os.getenv("COCE_ECHO_EXIFTOOL") or "exiftool")


def filename(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 100 or value != value.strip()
            or not re.fullmatch(r"[\w -]+", value) or len(value.encode("utf-8")) > 240
            or not any(c.isalnum() for c in value)
            or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", value, re.I)):
        raise ValueError("Имя без расширения должно содержать до 100 букв, цифр, пробелов, дефисов или подчёркиваний и подходить для Windows.")
    return value


def suggest(description, brand, city, keywords, fallback):
    words = []
    for part in [description, brand, city, *keywords]:
        for word in re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", part).casefold()):
            if word not in words:
                words.append(word)
    name = "-".join(words)[:95].encode("utf-8")[:235].decode("utf-8", errors="ignore").rstrip("-") or fallback
    try:
        return filename(name)
    except ValueError:
        return filename("photo-" + name)


def options(settings):
    if settings.get("format") not in EXT:
        raise ValueError("Выберите JPEG, PNG или WebP.")
    for key, limit in (("width", 12000), ("height", 12000), ("quality", 100)):
        if type(settings.get(key)) is not int or not 1 <= settings[key] <= limit:
            raise ValueError("Проверьте размер и качество профиля.")
    if settings["format"] == "WEBP" and not features.check("webp"):
        raise ValueError("В установленном Pillow отсутствует поддержка WebP.")


def _pixels(raw):
    if not raw or len(raw) > 40 * 1024 * 1024:
        raise ValueError("Размер файла должен быть от 1 байта до 40 МиБ.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw), formats=list(EXT)) as verify:
                if verify.width * verify.height > 40_000_000 or getattr(verify, "n_frames", 1) != 1:
                    raise ValueError("Поддерживаются статичные фотографии до 40 мегапикселей.")
                verify.verify()
            with Image.open(BytesIO(raw), formats=list(EXT)) as image:
                fmt = image.format
                icc = image.info.get("icc_profile")
                pixels = ImageOps.exif_transpose(image)
                alpha = pixels.convert("RGBA").getchannel("A") if pixels.has_transparency_data else None
                if icc:
                    source = ImageCms.ImageCmsProfile(BytesIO(icc))
                    if pixels.mode not in ("RGB", "CMYK", "LAB", "L"):
                        pixels = pixels.convert("L" if pixels.mode == "LA" else "RGB")
                    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
                    pixels = ImageCms.profileToProfile(pixels, source, profile, outputMode="RGB")
                    icc = profile.tobytes()
                else:
                    pixels = pixels.convert("RGB")
                if alpha is not None:
                    pixels.putalpha(alpha)
                pixels.info.clear()
                return fmt, pixels, icc
    except (OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning,
            ImageCms.PyCMSError) as exc:
        raise ValueError("Не удалось прочитать изображение или его цветовой профиль.") from exc


def identify(raw):
    fmt, image, _ = _pixels(raw)
    width, height = image.size
    image.thumbnail((240, 240), Image.Resampling.LANCZOS)
    out = BytesIO()
    image.save(out, "PNG")
    return fmt, width, height, out.getvalue()


def render(raw, settings):
    options(settings)
    _, pixels, icc = _pixels(raw)
    pixels.thumbnail((settings["width"], settings["height"]), Image.Resampling.LANCZOS)
    fmt, quality = settings["format"], settings["quality"]
    if fmt == "JPEG" and pixels.mode == "RGBA":
        background = Image.new("RGB", pixels.size, "white")
        background.paste(pixels, mask=pixels.getchannel("A"))
        pixels = background
    params = {"compress_level": round(quality * 9 / 100)} if fmt == "PNG" else {"quality": quality}
    if icc:
        params["icc_profile"] = icc
    out = BytesIO()
    pixels.save(out, fmt, **params)
    return out.getvalue()


def _run(directory, args):
    tool = executable()
    if not tool:
        raise ValueError(EXIF_HELP)
    try:
        result = subprocess.run([tool, "-config", "", "-charset", "UTF8", *args], cwd=directory,
                                capture_output=True, timeout=45, stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("ExifTool не запустился или превысил таймаут. " + EXIF_HELP) from error
    if result.returncode:
        raise ValueError("ExifTool: " + result.stderr.decode("utf-8", errors="replace")[:600])
    return result.stdout


def _read(directory, name):
    output = _run(directory, ["-json", "-G1", "-s", "-api", "StructFormat=JSONQ", name])
    rows = json.loads(output)
    return {key: value for key, value in rows[0].items() if ":" in key and not key.startswith(("System:", "ExifTool:"))}


def inspect_metadata(raw, fmt):
    with TemporaryDirectory() as tmp:
        name = "image." + EXT[fmt]
        Path(tmp, name).write_bytes(raw)
        return _read(tmp, name)


def _tags(details, fmt):
    tags = {}
    for key, xmp, exif, iptc, limit in (
        ("title","Title","XPTitle","ObjectName",64), ("description","Description","XPComment","Caption-Abstract",2000),
        ("creator","Creator","XPAuthor","By-line",32), ("copyright","Rights",None,"CopyrightNotice",128),
        ("keywords","Subject","XPKeywords","Keywords",64),
    ):
        value = details.get(key)
        if not value:
            continue
        values = value if isinstance(value, list) else [value]
        tags["XMP-dc:"+xmp] = values if key in ("creator","keywords") else value
        if exif:
            tags["IFD0:"+exif] = "; ".join(values)
        if fmt == "JPEG" and all(len(v.encode("utf-8")) <= limit for v in values):
            tags["IPTC:"+iptc] = value
    return tags


def process_image(raw, settings, details):
    out = render(raw, settings)
    fmt = settings["format"]
    with TemporaryDirectory() as tmp:
        name = "result." + EXT[fmt]
        path = Path(tmp, name)
        path.write_bytes(out)
        tags = _tags(details, fmt)
        if tags:
            assignment = {**tags, "SourceFile": name}
            if any(key.startswith("IPTC:") for key in tags):
                assignment["IPTC:CodedCharacterSet"] = "UTF8"
            Path(tmp, "metadata.json").write_text(json.dumps([assignment], ensure_ascii=False), encoding="utf-8")
            _run(tmp, ["-overwrite_original", "-charset", "IPTC=UTF8", "-json=metadata.json", name])
        actual = _read(tmp, name)
        for key, expected in tags.items():
            value = actual.get(key)
            if isinstance(expected, list) and isinstance(value, str):
                value = [value]
            if value != expected:
                raise ValueError(f"Проверка записи {key} не пройдена.")
        sensitive = {"DateTimeOriginal", "CameraSerialNumber", "BodySerialNumber", "OwnerName", "CameraOwnerName"}
        if any("GPS" in key or key.split(":")[-1] in sensitive for key in actual):
            raise ValueError("Проверка удаления чувствительных метаданных не пройдена.")
        return path.read_bytes(), {key: actual[key] for key in tags}
