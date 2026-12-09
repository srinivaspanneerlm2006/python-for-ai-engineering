"""HTTP layer: one router module per topic. Routers only do HTTP work:
read the request, call a service, choose the status code.

    system.py        GET /health, GET /categories       (no login needed)
    auth.py          /auth/register, /auth/token, /auth/me
    transactions.py  /transactions          CRUD + filters, sorting, paging
    budgets.py       /budgets/{month}/...    spending limits
    reports.py       /summary               the monthly summary
    problems.py      every error -> one JSON shape (RFC 9457)
    deps.py          Depends(): hands each route the service it needs
"""
