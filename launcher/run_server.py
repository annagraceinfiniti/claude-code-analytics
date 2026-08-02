"""Start the analyser. A file, not a `py -c` one-liner.

The launcher used:
    Start-Process py -ArgumentList '-c', 'from ... import api; api()'
PowerShell re-quotes that argument on the way to the process, the semicolon and
spaces get mangled, and the server silently never started while the script
happily reported "Starting the server...". A file has nothing to quote.
"""
from claude_code_analytics.cli import api

if __name__ == "__main__":
    api()
