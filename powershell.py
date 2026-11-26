"""
powershell.py - a tiny helper for asking Windows questions.

Windows keeps most of its information (event logs, hardware details, settings)
behind PowerShell commands. run_powershell() runs a script, and the script
prints its answer as JSON, which Python turns into lists and dictionaries.
"""

import base64
import json
import subprocess


def run_powershell(script: str, timeout: int = 180):
    """Run a PowerShell script and return its JSON output as Python data."""
    # Print UTF-8 so Polish characters (ą, ę, ł...) come through intact,
    # and hide progress bars so they don't end up in the output.
    script = (
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false\n"
        "$ProgressPreference = 'SilentlyContinue'\n" + script
    )
    # Sending the script "encoded" avoids problems with quotes and newlines.
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,  # don't flash a black window
        timeout=timeout,
    )
    output = result.stdout.strip().lstrip("﻿")
    if not output:
        error = result.stderr.strip()
        raise RuntimeError(error.splitlines()[0] if error else "PowerShell returned nothing")
    return json.loads(output)


def as_list(value):
    """PowerShell sometimes returns one item instead of a list - fix that."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]
