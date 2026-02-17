import asyncio
from database import init_db, add_test_data

async def main():
    print("🚀 Создаю базу данных...")
    await init_db()
    print("✅ База готова!")
    await add_test_data()
    print("🎉 Данные добавлены!")

asyncio.run(main())
