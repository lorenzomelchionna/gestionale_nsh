"""
Set a staff account's password.

The password is read from a hidden prompt, never from argv or an env var, so it
does not end up in shell history, process listings or CI logs.

Usage (from backend/; PYTHONPATH=. lets the script import `app`):
    PYTHONPATH=. DATABASE_URL=postgresql://... python scripts/set_admin_password.py [email]

Defaults to admin@newstylair.it when no email is given.
"""
import asyncio
import getpass
import os
import sys

import asyncpg

from app.utils.auth import hash_password_sync

MIN_LENGTH = 12


async def aggiorna(conn: asyncpg.Connection, email: str, password_hash: str):
    """Password nuova e tutti scollegati, telefoni e browser: si usa anche dopo
    un furto, e le sessioni si rinnovano da sole senza richiederla."""
    async with conn.transaction():
        row = await conn.fetchrow(
            "UPDATE users SET password_hash = $2, versione_sessioni = versione_sessioni + 1 "
            "WHERE email = lower($1) RETURNING id, role",
            email, password_hash,
        )
        if not row:
            return None, 0
        chiuse = await conn.fetch(
            "UPDATE sessioni_app SET chiusa_il = now(), motivo_chiusura = 'password_cambiata', "
            "push_canale = NULL, push_indirizzo = NULL, push_chiavi = NULL, "
            "push_iscritto_il = NULL WHERE user_id = $1 AND chiusa_il IS NULL RETURNING id",
            row["id"],
        )
    return row, len(chiuse)


async def main() -> int:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL non impostata", file=sys.stderr)
        return 1
    url = url.replace("postgresql+asyncpg://", "postgresql://")

    email = sys.argv[1] if len(sys.argv) > 1 else "admin@newstylair.it"

    password = getpass.getpass(f"Nuova password per {email}: ")
    if len(password) < MIN_LENGTH:
        print(f"Troppo corta: almeno {MIN_LENGTH} caratteri.", file=sys.stderr)
        return 1
    if password != getpass.getpass("Ripeti la password: "):
        print("Le password non coincidono.", file=sys.stderr)
        return 1

    conn = await asyncpg.connect(url)
    try:
        row, chiuse = await aggiorna(conn, email, hash_password_sync(password))
    finally:
        await conn.close()

    if not row:
        print(f"Nessun utente con email {email}", file=sys.stderr)
        return 1
    print(f"✓ Password aggiornata per {email} (id={row['id']}, {row['role']})")
    print(f"  Telefoni scollegati dall'app: {chiuse}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
