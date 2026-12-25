"""Check host MIME inference for the exact prepared attachment. Never sends mail."""
import argparse
import hashlib
import json
import mimetypes
import os
from pathlib import Path

MIME = "application/vnd.ms-powerpoint.presentation.macroEnabled.12"


def register_user_mime():
    """Repair the per-user media type only; leave file associations unchanged."""
    if os.name != "nt":
        return False
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Classes\.pptm", 0,
                           winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Content Type", 0, winreg.REG_SZ, MIME)
    mimetypes.init()
    return True


def check(manifest):
    record = json.loads(Path(manifest).read_text(encoding="utf-8-sig"))
    if record.get("schema") != "cm21-digest-attachment/1":
        raise ValueError("Unknown attachment manifest")
    if record.get("mime_type", "").lower() != MIME.lower():
        raise ValueError("Prepared MIME is not PPTM")
    attachment = Path(record["attachment_path"])
    if attachment.suffix.lower() != ".pptm":
        raise ValueError("Attachment must retain its .pptm filename")
    data = attachment.read_bytes()
    expected = record["content"]
    if hashlib.sha256(data).hexdigest() != expected["sha256"] or len(data) != expected["bytes"]:
        raise ValueError("Attachment bytes differ from the approved manifest")
    inferred, encoding = mimetypes.guess_type(str(attachment))
    if not inferred or inferred.lower() != MIME.lower() or encoding:
        raise ValueError("Host cannot infer PPTM MIME; preserve pending and do not send")
    return {"status": "pass", "mime_type": MIME,
            "attachment_files": [str(attachment)], "sha256": expected["sha256"],
            "bytes": len(data), "raw_sent_verification_required": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--register-user-mime", action="store_true")
    args = parser.parse_args()
    if args.register_user_mime:
        register_user_mime()
    print(json.dumps(check(args.manifest)))


if __name__ == "__main__":
    main()
