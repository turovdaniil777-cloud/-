import sqlite3
import os

def merge_databases():
    print("🔄 ОБЪЕДИНЕНИЕ БАЗ ДАННЫХ")
    print("=" * 50)
    
    # Пути к БД
    santa_db_path = "anon_chat.db"  # БД от санты
    anon_db_path = "anon_chat/anon_chat.db"  # БД от анонимного чата
    
    final_db_path = "shared_anon_chat.db"  # Общая БД
    
    # Проверяем существование файлов
    santa_exists = os.path.exists(santa_db_path)
    anon_exists = os.path.exists(anon_db_path)
    
    print(f"🔍 Санта БД ({santa_db_path}): {'✅ найдена' if santa_exists else '❌ не найдена'}")
    print(f"🔍 Анонимный чат БД ({anon_db_path}): {'✅ найдена' if anon_exists else '❌ не найдена'}")
    
    if not santa_exists and not anon_exists:
        print("❌ Нет ни одной БД для объединения!")
        return
    
    try:
        # Создаем новую общую БД
        conn_shared = sqlite3.connect(final_db_path)
        cursor_shared = conn_shared.cursor()
        
        # 1. Копируем таблицы из БД Санты (если есть)
        if santa_exists:
            print("\n📥 Копируем таблицы из БД Санты...")
            conn_santa = sqlite3.connect(santa_db_path)
            conn_santa.backup(conn_shared)
            conn_santa.close()
            print("✅ Таблицы Санты скопированы")
        
        # 2. Копируем таблицу users из БД анонимного чата (если есть)
        if anon_exists:
            print("\n📥 Копируем таблицу users из БД анонимного чата...")
            conn_anon = sqlite3.connect(anon_db_path)
            cursor_anon = conn_anon.cursor()
            
            # Проверяем, есть ли таблица users
            cursor_anon.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
            if cursor_anon.fetchone():
                # Получаем структуру таблицы users
                cursor_anon.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'")
                create_table_sql = cursor_anon.fetchone()[0]
                
                # Создаем таблицу в общей БД (если еще не создана)
                cursor_shared.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
                if not cursor_shared.fetchone():
                    cursor_shared.execute(create_table_sql)
                    print("✅ Таблица users создана")
                
                # Копируем данные
                cursor_anon.execute("SELECT * FROM users")
                users_data = cursor_anon.fetchall()
                
                for user in users_data:
                    try:
                        cursor_shared.execute('''
                            INSERT OR REPLACE INTO users 
                            (user_id, username, first_name, last_name, gender, search_gender, created_at, last_active, is_banned)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ''', user)
                    except:
                        # Если структура не совпадает, создаем новую
                        cursor_shared.execute('''
                            INSERT OR REPLACE INTO users 
                            (user_id, username, first_name, last_name, created_at, last_active)
                            VALUES (?, ?, ?, ?, ?, ?)
                        ''', (user[0], user[1], user[2], user[3] if len(user) > 3 else "", 
                              user[6] if len(user) > 6 else "CURRENT_TIMESTAMP",
                              user[7] if len(user) > 7 else "CURRENT_TIMESTAMP"))
                
                conn_shared.commit()
                print(f"✅ Данные users скопированы: {len(users_data)} записей")
            else:
                print("ℹ️ Таблица users не найдена в БД анонимного чата")
            
            conn_anon.close()
        
        # 3. Создаем недостающие таблицы для анонимного чата
        print("\n🔧 Создаем недостающие таблицы...")
        
        # Таблица users (если не создана)
        cursor_shared.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                gender TEXT,
                search_gender TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_banned BOOLEAN DEFAULT FALSE
            )
        ''')
        
        # Таблица active_chats
        cursor_shared.execute('''
            CREATE TABLE IF NOT EXISTS active_chats (
                user1_id INTEGER,
                user2_id INTEGER,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user1_id, user2_id)
            )
        ''')
        
        # Таблица reports
        cursor_shared.execute('''
            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reporter_id INTEGER,
                reported_user_id INTEGER,
                reason TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Таблица statistics
        cursor_shared.execute('''
            CREATE TABLE IF NOT EXISTS statistics (
                user_id INTEGER PRIMARY KEY,
                chats_started INTEGER DEFAULT 0,
                messages_sent INTEGER DEFAULT 0,
                total_chat_time INTEGER DEFAULT 0
            )
        ''')
        
        conn_shared.commit()
        
        # Показываем результат
        cursor_shared.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor_shared.fetchall()]
        
        print(f"\n✅ ОБЩАЯ БД СОЗДАНА: {final_db_path}")
        print(f"📊 Таблиц в общей БД: {len(tables)}")
        print("📋 Список таблиц:", ", ".join(sorted(tables)))
        
        conn_shared.close()
        
        print("\n" + "=" * 50)
        print("🎯 ДАЛЬНЕЙШИЕ ДЕЙСТВИЯ:")
        print("1. Теперь нужно настроить оба бота на использование shared_anon_chat.db")
        print("2. Замените пути к БД в обоих ботах")
        print("3. Удалите старые БД после тестирования")
        print("=" * 50)
        
    except Exception as e:
        print(f"❌ Ошибка при объединении БД: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    merge_databases()