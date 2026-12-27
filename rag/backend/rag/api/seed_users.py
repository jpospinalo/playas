"""Carga las cuentas de prueba faltantes desde la imagen del backend."""

import asyncio
from pathlib import Path

from rag.api.database import engine

SEED_FILE = Path(__file__).resolve().parents[1] / "seed_users.sql"


async def seed_users() -> None:
    statement = SEED_FILE.read_text(encoding="utf-8")
    try:
        async with engine.begin() as connection:
            await connection.exec_driver_sql("SET LOCAL lock_timeout = '10s'")
            await connection.exec_driver_sql("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE")
            await connection.exec_driver_sql(statement)
    finally:
        await engine.dispose()


def main() -> int:
    try:
        asyncio.run(seed_users())
    except Exception as error:
        # Los errores de SQL pueden incluir la sentencia y sus valores.
        print(f"No se completó la carga de cuentas de prueba ({type(error).__name__}).")
        return 1
    print("ATLAS_TEST_USERS_READY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
