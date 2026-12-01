"""Brings the database up to date, and nothing else.

    python -m app.migrate

This is what a hosted deployment runs before each new version starts (the
Render pre-deploy step). It adds new tables, columns, indexes, roles,
permissions, settings and accounts in the chart, exactly as the seed does on
the counter computer, and it never removes or rewrites anything.

Unlike the seed, it never creates an owner account and never prints a
password: deploy logs are kept by the hosting company and read by more people
than the owners. The first owner on a new hosted database is made once, by
hand, from the service's shell with python -m app.seed <email>, where the
temporary password is shown only to the person running it.
"""
from app.seed import seed


def main() -> None:
    seed(create_owner=False)
    print("Database is up to date.")


if __name__ == "__main__":
    main()
