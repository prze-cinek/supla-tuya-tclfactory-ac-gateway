"""Diagnostics (U3): the CLI library behind the device research commands.

Device commands talk to the running gateway through the admin socket C5
(decision Q2); file commands (``compare-snapshots``, ``propose-profile``,
``validate-profile``) work without it. Every output is anonymised
(``anonymize``) and redacted before it is printed or written.
"""
