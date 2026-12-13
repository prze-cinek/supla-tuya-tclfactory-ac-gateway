"""Local web panel of the gateway (unit U7, contract C4).

The panel runs in the ``gateway run`` process on the same asyncio loop as
the core and talks to it only through C7 (``PanelCore``), never through the
admin socket (C5). Module layout: ``nfr-design/logical-components.md`` § 1.
``PanelService`` and ``take_panel_password`` are exported here once they
exist (plan Steps 6 and 8).
"""
