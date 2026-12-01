from pathlib import Path


def test_powershell_scripts_are_ascii_or_utf8_with_bom():
    root = Path(__file__).resolve().parents[1]
    scripts = list((root / "scripts").rglob("*.ps1"))
    assert scripts
    for script in scripts:
        raw = script.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            raw.decode("utf-8-sig")
        else:
            raw.decode("ascii")  # Windows PowerShell 5.1 otherwise uses ANSI.
