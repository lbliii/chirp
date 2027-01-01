Routes may return ``StreamingResponse`` or ``FileResponse``. Negotiation passes those public response objects through instead of raising ``TypeError``.
