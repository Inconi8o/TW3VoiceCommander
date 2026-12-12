"""Write THIRD_PARTY_LICENSES.txt for dist/TW3VC from the build venv's installed packages and Python itself.

Run with the build venv: .venv-build\\Scripts\\python.exe -I packaging\\collect_licenses.py <output file>
"""
import glob
import importlib.metadata as md
import os
import sys

PACKAGES = ["vosk", "sounddevice", "numpy", "cffi", "pycparser", "requests", "urllib3", "idna", "certifi",
            "charset-normalizer", "tqdm", "srt", "websockets", "colorama", "pyinstaller"]
EXTRA = {
    "Vosk speech recognition (vosk 0.3.45)": "Apache License 2.0. Copyright Alpha Cephei Inc.\n"
        "https://github.com/alphacep/vosk-api  Full licence text: see 'Apache License 2.0 (full text)' below.",
    "Vosk English model (vosk-model-small-en-us-0.15)": "Apache License 2.0. Copyright Alpha Cephei Inc.\n"
        "https://alphacephei.com/vosk/models  Full licence text: see 'Apache License 2.0 (full text)' below.",
    "PortAudio (bundled with sounddevice)": "MIT-style licence.\nPortAudio Portable Real-Time Audio Library\n"
        "Copyright (c) 1999-2011 Ross Bencina, Phil Burk\nPermission is hereby granted, free of charge, to any person "
        "obtaining a copy of this software and associated documentation files (the \"Software\"), to deal in the "
        "Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, "
        "distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is "
        "furnished to do so, subject to the following conditions: The above copyright notice and this permission "
        "notice shall be included in all copies or substantial portions of the Software.\nTHE SOFTWARE IS PROVIDED "
        "\"AS IS\", WITHOUT WARRANTY OF ANY KIND.",
    "OpenSSL 1.1 (bundled with Python)": "OpenSSL License / SSLeay License. https://www.openssl.org/source/license.html",
    "Microsoft Visual C++ runtime (VCRUNTIME140)": "Redistributable under the Microsoft Visual Studio licence terms.",
}


def license_text(dist):
    files = [f for f in (dist.files or []) if any(k in f.name.upper() for k in ("LICENSE", "LICENCE", "COPYING",
                                                                                   "NOTICE", "AUTHORS"))]
    out = []
    for f in files:
        try:
            out.append("--- %s ---\n%s" % (f.name, open(f.locate(), encoding="utf-8", errors="replace").read().strip()))
        except OSError:
            pass
    if not out:
        meta = dist.metadata
        out.append("Licence: %s" % (meta.get("License-Expression") or meta.get("License") or
                                    ", ".join(c for c in meta.get_all("Classifier") or [] if "License" in c)))
    return "\n\n".join(out)


def main(path):
    parts = ["THIRD-PARTY SOFTWARE IN TW3VC.exe\n=================================\n"
             "TW3VC.exe bundles the following free software. Their licences follow.\n"]
    parts.append("Python %d.%d - Python Software Foundation License\n%s" % (
        sys.version_info[0], sys.version_info[1],
        open(os.path.join(sys.base_prefix, "LICENSE.txt"), encoding="utf-8", errors="replace").read().strip()
        if os.path.exists(os.path.join(sys.base_prefix, "LICENSE.txt")) else "https://docs.python.org/3/license.html"))
    for name in PACKAGES:
        try:
            d = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        parts.append("%s %s\n%s" % (d.metadata["Name"], d.version, license_text(d)))
    for k, v in EXTRA.items():
        parts.append("%s\n%s" % (k, v))
    apache = [f for f in (md.distribution("requests").files or []) if f.name.upper().startswith("LICENSE")]
    text = open(apache[0].locate(), encoding="utf-8", errors="replace").read().strip() if apache else ""
    if "Apache License" not in text:
        sys.exit("no Apache 2.0 text found to include")
    parts.append("Apache License 2.0 (full text)\n" + text)
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(("\n\n" + "=" * 78 + "\n").join(parts) + "\n")
    print("wrote %s (%d entries)" % (path, len(parts) - 1))


if __name__ == "__main__":
    main(sys.argv[1])
