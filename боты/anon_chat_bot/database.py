import sqlite3
import logging
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta
import hashlib
import time
import threading

logger = logging.getLogger(__name__)
db_lock = threading.Lock()

class Database:
    def __init__(self, db_path: str = None):
        """Инициализация базы данных"""
        import os
        
        if db_path is None:
            # Путь к общей БД в корневой папке
            current_dir = os.path.dirname(os.path.abspath(__file__))
            
            # Поднимаемся на уровень выше (в корневую папку)
            root_dir = os.path.dirname(current_dir)
            self.db_path = os.path.join(root_dir, 'shared_anon_chat.db')
        else:
            self.db_path = db_path
        
        # Нормализуем путь
        self.db_path = os.path.normpath(self.db_path)
        
        print(f"📁 [Анонимный чат] Database путь: {self.db_path}")
        self.init_database()
    
    def enable_wal_mode(self):
        """Включаем WAL режим для SQLite для поддержки многопоточности"""
        try:
            with sqlite3.connect(self.db_path, check_same_thread=False, timeout=30) as conn:
                cursor = conn.cursor()
                
                # Включаем WAL режим
                cursor.execute('PRAGMA journal_mode=WAL')
                result = cursor.fetchone()
                logger.info(f"WAL режим активирован: {result[0]}")
                
                # Оптимизируем настройки для многопоточности
                cursor.execute('PRAGMA synchronous=NORMAL')
                cursor.execute('PRAGMA busy_timeout=5000')  # 5 секунд таймаут
                cursor.execute('PRAGMA cache_size=10000')   # Кэш 10MB
                cursor.execute('PRAGMA foreign_keys=ON')
                
                conn.commit()
                logger.info("✅ База данных настроена для многопоточного доступа")
        except Exception as e:
            logger.error(f"❌ Ошибка при настройке WAL режима: {e}")
    
    def init_database(self):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                # Таблица пользователей анонимного чата
                cursor.execute('''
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
                
                # Таблица активных чатов анонимного чата
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS active_chats (
                        user1_id INTEGER,
                        user2_id INTEGER,
                        started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (user1_id, user2_id)
                    )
                ''')
                
                # Таблица жалоб
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS reports (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        reporter_id INTEGER,
                        reported_user_id INTEGER,
                        reason TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                
                # Таблица статистики
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS statistics (
                        user_id INTEGER PRIMARY KEY,
                        chats_started INTEGER DEFAULT 0,
                        messages_sent INTEGER DEFAULT 0,
                        total_chat_time INTEGER DEFAULT 0
                    )
                ''')
                
                # ============ ТАБЛИЦЫ ДЛЯ ТАЙНОГО САНТЫ ============
                
                # Таблица для чатов Санты - ОБЩАЯ для обоих ботов
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS santa_chats (
                        chat_secret_code TEXT PRIMARY KEY,
                        user1_id INTEGER,
                        user2_id INTEGER,
                        wish_id INTEGER,
                        wish_description TEXT,
                        is_active BOOLEAN DEFAULT TRUE,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                
                # Таблица сообщений чатов Санты
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS santa_chat_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chat_secret_code TEXT,
                        sender_id INTEGER,
                        message TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY (chat_secret_code) REFERENCES santa_chats(chat_secret_code)
                    )
                ''')
                
                # Таблица желаний Тайного Санты
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS santa_wishes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER,
                        username TEXT,
                        gender TEXT,
                        price_range TEXT,
                        image_url TEXT,
                        link TEXT,
                        description TEXT,
                        is_active INTEGER DEFAULT 0,
                        is_moderated INTEGER DEFAULT 0,
                        executor_id INTEGER,
                        is_confirmed INTEGER DEFAULT 0,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                
                # Таблица статистики пользователей Тайного Санты
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS santa_user_stats (
                        user_id INTEGER PRIMARY KEY,
                        username TEXT,
                        wishes_fulfilled INTEGER DEFAULT 0,
                        wishes_received INTEGER DEFAULT 0,
                        rating INTEGER DEFAULT 100,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                
                # Таблица ссылок для шаринга
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS santa_share_links (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER,
                        share_code TEXT UNIQUE,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                
                # Таблица отчетов Тайного Санты
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS santa_reports (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        wish_id INTEGER,
                        reporter_id INTEGER,
                        reporter_username TEXT,
                        reason TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                
                # ============ ИНДЕКСЫ ============
                
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_chats_secret ON santa_chats(chat_secret_code)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_chats_users ON santa_chats(user1_id, user2_id)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_chats_active ON santa_chats(is_active)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_users_last_active ON users(last_active)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_wishes_user ON santa_wishes(user_id)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_wishes_executor ON santa_wishes(executor_id)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_wishes_active ON santa_wishes(is_active)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_wishes_moderated ON santa_wishes(is_moderated)')
                
                conn.commit()
                logger.info("✅ База данных успешно инициализирована с интеграцией Тайного Санты")
                
        except Exception as e:
            logger.error(f"❌ Ошибка инициализации базы данных: {e}", exc_info=True)
            raise
    
    # ============ ОСНОВНЫЕ ФУНКЦИИ АНОНИМНОГО ЧАТА ============
    
    def add_user(self, user_id: int, username: str, first_name: str, last_name: str = ""):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT OR REPLACE INTO users 
                    (user_id, username, first_name, last_name, last_active) 
                    VALUES (?, ?, ?, ?, ?)
                ''', (user_id, username, first_name, last_name, datetime.now()))
                
                # Также создаем запись в статистике Санты, если её нет
                cursor.execute('''
                    INSERT OR IGNORE INTO santa_user_stats (user_id, username) 
                    VALUES (?, ?)
                ''', (user_id, username))
                
                conn.commit()
                logger.debug(f"Добавлен пользователь: {user_id}")
        except Exception as e:
            logger.error(f"Ошибка добавления пользователя: {e}")
    
    def update_user_gender(self, user_id: int, gender: str, search_gender: str):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    UPDATE users 
                    SET gender = ?, search_gender = ?, last_active = ?
                    WHERE user_id = ?
                ''', (gender, search_gender, datetime.now(), user_id))
                conn.commit()
                logger.debug(f"Обновлен пол пользователя {user_id}: {gender}, поиск: {search_gender}")
        except Exception as e:
            logger.error(f"Ошибка обновления пола пользователя: {e}")
    
    def update_user_last_active(self, user_id: int):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    UPDATE users 
                    SET last_active = ?
                    WHERE user_id = ?
                ''', (datetime.now(), user_id))
                conn.commit()
        except Exception as e:
            logger.error(f"Ошибка обновления активности пользователя: {e}")
    
    def get_user_data(self, user_id: int) -> Optional[Dict]:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT user_id, username, gender, search_gender 
                    FROM users WHERE user_id = ?
                ''', (user_id,))
                
                result = cursor.fetchone()
                if result:
                    return {
                        'user_id': result[0],
                        'username': result[1],
                        'gender': result[2],
                        'search_gender': result[3]
                    }
                return None
        except Exception as e:
            logger.error(f"Ошибка получения данных пользователя: {e}")
            return None

    def get_user_gender(self, user_id: int) -> Optional[Dict]:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT gender, search_gender FROM users 
                    WHERE user_id = ?
                ''', (user_id,))
                
                result = cursor.fetchone()
                if result:
                    return {
                        'gender': result[0],
                        'search_gender': result[1]
                    }
                return None
        except Exception as e:
            logger.error(f"Ошибка получения пола пользователя: {e}")
            return None
    
    def get_waiting_users(self, exclude_user_id: int = None) -> List[Tuple]:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                query = '''
                    SELECT user_id, gender, search_gender 
                    FROM users 
                    WHERE last_active > ? AND is_banned = FALSE
                '''
                params = [datetime.now() - timedelta(minutes=5)]
                
                if exclude_user_id:
                    query += ' AND user_id != ?'
                    params.append(exclude_user_id)
                
                cursor.execute(query, params)
                results = cursor.fetchall()
                return results
        except Exception as e:
            logger.error(f"Ошибка получения ожидающих пользователей: {e}")
            return []
    
    def create_chat(self, user1_id: int, user2_id: int):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO active_chats (user1_id, user2_id) 
                    VALUES (?, ?)
                ''', (user1_id, user2_id))
                
                # Обновляем статистику
                cursor.execute('''
                    INSERT OR REPLACE INTO statistics (user_id, chats_started, messages_sent)
                    VALUES (?, COALESCE((SELECT chats_started FROM statistics WHERE user_id = ?), 0) + 1, 
                    COALESCE((SELECT messages_sent FROM statistics WHERE user_id = ?), 0))
                ''', (user1_id, user1_id, user1_id))
                
                cursor.execute('''
                    INSERT OR REPLACE INTO statistics (user_id, chats_started, messages_sent)
                    VALUES (?, COALESCE((SELECT chats_started FROM statistics WHERE user_id = ?), 0) + 1, 
                    COALESCE((SELECT messages_sent FROM statistics WHERE user_id = ?), 0))
                ''', (user2_id, user2_id, user2_id))
                
                conn.commit()
                logger.info(f"Создан чат между {user1_id} и {user2_id}")
        except Exception as e:
            logger.error(f"Ошибка создания чата: {e}")
    
    def get_chat_partner(self, user_id: int) -> Optional[int]:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT user1_id, user2_id FROM active_chats 
                    WHERE user1_id = ? OR user2_id = ?
                ''', (user_id, user_id))
                
                result = cursor.fetchone()
                if result:
                    return result[1] if result[0] == user_id else result[0]
                return None
        except Exception as e:
            logger.error(f"Ошибка получения собеседника: {e}")
            return None
    
    def delete_chat(self, user1_id: int, user2_id: int):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    DELETE FROM active_chats 
                    WHERE (user1_id = ? AND user2_id = ?) 
                    OR (user1_id = ? AND user2_id = ?)
                ''', (user1_id, user2_id, user2_id, user1_id))
                conn.commit()
                logger.debug(f"Удален чат между {user1_id} и {user2_id}")
        except Exception as e:
            logger.error(f"Ошибка удаления чат: {e}")
    
    def add_report(self, reporter_id: int, reported_user_id: int, reason: str):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO reports (reporter_id, reported_user_id, reason)
                    VALUES (?, ?, ?)
                ''', (reporter_id, reported_user_id, reason))
                conn.commit()
                logger.info(f"Добавлена жалоба от {reporter_id} на {reported_user_id}")
        except Exception as e:
            logger.error(f"Ошибка добавления жалобы: {e}")
    
    def get_user_stats(self, user_id: int) -> Dict:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT chats_started, messages_sent, total_chat_time 
                    FROM statistics WHERE user_id = ?
                ''', (user_id,))
                
                result = cursor.fetchone()
                if result:
                    return {
                        'chats_started': result[0],
                        'messages_sent': result[1],
                        'total_chat_time': result[2]
                    }
                return {'chats_started': 0, 'messages_sent': 0, 'total_chat_time': 0}
        except Exception as e:
            logger.error(f"Ошибка получения статистики пользователя: {e}")
            return {'chats_started': 0, 'messages_sent': 0, 'total_chat_time': 0}

    def update_message_stats(self, user_id: int):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT OR REPLACE INTO statistics (user_id, messages_sent, chats_started)
                    VALUES (?, 
                    COALESCE((SELECT messages_sent FROM statistics WHERE user_id = ?), 0) + 1,
                    COALESCE((SELECT chats_started FROM statistics WHERE user_id = ?), 0))
                ''', (user_id, user_id, user_id))
                conn.commit()
        except Exception as e:
            logger.error(f"Ошибка обновления статистики сообщений: {e}")

    def get_total_users(self) -> int:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT COUNT(*) FROM users')
                return cursor.fetchone()[0]
        except Exception as e:
            logger.error(f"Ошибка получения количества пользователей: {e}")
            return 0

    def get_active_chats_count(self) -> int:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT COUNT(*) FROM active_chats')
                return cursor.fetchone()[0]
        except Exception as e:
            logger.error(f"Ошибка получения количества активных чатов: {e}")
            return 0

    def get_total_reports(self) -> int:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT COUNT(*) FROM reports')
                return cursor.fetchone()[0]
        except Exception as e:
            logger.error(f"Ошибка получения количества жалоб: {e}")
            return 0

    def get_all_users(self) -> List[int]:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT user_id FROM users WHERE is_banned = FALSE')
                results = cursor.fetchall()
                return [row[0] for row in results]
        except Exception as e:
            logger.error(f"Ошибка получения списка пользователей: {e}")
            return []
    
    def get_active_users(self, days: int = 30) -> List[int]:
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT user_id FROM users 
                    WHERE last_active > ? AND is_banned = FALSE
                ''', (datetime.now() - timedelta(days=days),))
                results = cursor.fetchall()
                return [row[0] for row in results]
        except Exception as e:
            logger.error(f"Ошибка получения активных пользователей: {e}")
            return []
    
    # ============ ФУНКЦИИ ДЛЯ ТАЙНОГО САНТЫ ============
    
    def create_santa_chat(self, chat_secret_code: str, user1_id: int, user2_id: int, wish_id: int = None, wish_description: str = ""):
        """Создание чата Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                # Проверяем, не существует ли уже чат с таким кодом
                cursor.execute('SELECT * FROM santa_chats WHERE chat_secret_code = ?', (chat_secret_code,))
                existing_chat = cursor.fetchone()
                
                if existing_chat:
                    logger.info(f"Чат с кодом {chat_secret_code} уже существует")
                    return True
                
                cursor.execute('''
                    INSERT INTO santa_chats 
                    (chat_secret_code, user1_id, user2_id, wish_id, wish_description, is_active) 
                    VALUES (?, ?, ?, ?, ?, 1)
                ''', (chat_secret_code, user1_id, user2_id, wish_id, wish_description))
                
                conn.commit()
                logger.info(f"✅ Создан чат Санты: код={chat_secret_code}, пользователи={user1_id},{user2_id}, желание={wish_id}")
                return True
        except Exception as e:
            logger.error(f"❌ Ошибка создания чата Санты: {e}", exc_info=True)
            return False
    
    def get_santa_chat(self, chat_secret_code: str) -> Optional[Dict]:
        """Получение информации о чате Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT chat_secret_code, user1_id, user2_id, wish_id, wish_description, is_active, created_at 
                    FROM santa_chats WHERE chat_secret_code = ?
                ''', (chat_secret_code,))
                
                result = cursor.fetchone()
                
                if result:
                    return {
                        'chat_secret_code': result[0],
                        'user1_id': result[1],
                        'user2_id': result[2],
                        'wish_id': result[3],
                        'wish_description': result[4],
                        'is_active': bool(result[5]),
                        'created_at': result[6]
                    }
                return None
        except Exception as e:
            logger.error(f"Ошибка получения чата Санты: {e}")
            return None
    
    def get_user_santa_chats(self, user_id: int) -> List[Dict]:
        """Получение всех чатов Санты пользователя"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT chat_secret_code, user1_id, user2_id, wish_id, wish_description, created_at 
                    FROM santa_chats 
                    WHERE (user1_id = ? OR user2_id = ?) AND is_active = 1
                    ORDER BY created_at DESC
                ''', (user_id, user_id))
                
                results = cursor.fetchall()
                chats = []
                for row in results:
                    chats.append({
                        'chat_secret_code': row[0],
                        'user1_id': row[1],
                        'user2_id': row[2],
                        'wish_id': row[3],
                        'wish_description': row[4],
                        'created_at': row[5]
                    })
                return chats
        except Exception as e:
            logger.error(f"Ошибка получения чатов Санты пользователя: {e}")
            return []
    
    def update_santa_chat_status(self, chat_secret_code: str, is_active: bool):
        """Обновление статуса чата Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    UPDATE santa_chats 
                    SET is_active = ? 
                    WHERE chat_secret_code = ?
                ''', (is_active, chat_secret_code))
                conn.commit()
                logger.info(f"Обновлен статус чата {chat_secret_code} на is_active={is_active}")
                return True
        except Exception as e:
            logger.error(f"Ошибка обновления статуса чата Санты: {e}")
            return False
    
    def add_santa_chat_message(self, chat_secret_code: str, sender_id: int, message: str):
        """Добавление сообщения в чат Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO santa_chat_messages (chat_secret_code, sender_id, message)
                    VALUES (?, ?, ?)
                ''', (chat_secret_code, sender_id, message))
                conn.commit()
                return True
        except Exception as e:
            logger.error(f"Ошибка добавления сообщения в чат Санты: {e}")
            return False
    
    def get_santa_chat_messages(self, chat_secret_code: str, limit: int = 50) -> List[Dict]:
        """Получение сообщений чата Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT sender_id, message, created_at 
                    FROM santa_chat_messages 
                    WHERE chat_secret_code = ? 
                    ORDER BY created_at ASC 
                    LIMIT ?
                ''', (chat_secret_code, limit))
                
                results = cursor.fetchall()
                messages = []
                for row in results:
                    messages.append({
                        'sender_id': row[0],
                        'message': row[1],
                        'created_at': row[2]
                    })
                return messages
        except Exception as e:
            logger.error(f"Ошибка получения сообщений чата Санты: {e}")
            return []
    
    # ============ ФУНКЦИИ ДЛЯ ЖЕЛАНИЙ ТАЙНОГО САНТЫ ============
    
    def save_wish_to_db(self, user_id: int, username: str, wish_data: dict) -> int:
        """Сохранение желания в базу данных"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                cursor.execute('''
                    INSERT INTO santa_wishes (user_id, username, gender, price_range, image_url, link, description, is_active, is_moderated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)
                ''', (user_id, username, 
                      wish_data.get('wish_gender', ''),
                      wish_data.get('wish_price', ''),
                      wish_data.get('wish_photo', ''),
                      wish_data.get('wish_link', ''),
                      wish_data.get('wish_description', '')))
                
                wish_id = cursor.lastrowid
                
                # Создаем запись в статистике пользователя, если её нет
                cursor.execute('''
                    INSERT OR IGNORE INTO santa_user_stats (user_id, username) 
                    VALUES (?, ?)
                ''', (user_id, username))
                
                conn.commit()
                logger.info(f"Сохранено желание #{wish_id} для пользователя {user_id}")
                return wish_id
        except Exception as e:
            logger.error(f"Ошибка при сохранении желания: {e}", exc_info=True)
            raise e
    
    def get_user_santa_stats(self, user_id: int, username: str = None) -> Optional[tuple]:
        """Получение статистики пользователя Тайного Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                cursor.execute('SELECT * FROM santa_user_stats WHERE user_id = ?', (user_id,))
                stats = cursor.fetchone()
                
                if not stats:
                    if username:
                        cursor.execute('INSERT INTO santa_user_stats (user_id, username) VALUES (?, ?)', (user_id, username))
                    else:
                        cursor.execute('INSERT INTO santa_user_stats (user_id) VALUES (?)', (user_id,))
                    conn.commit()
                    
                    cursor.execute('SELECT * FROM santa_user_stats WHERE user_id = ?', (user_id,))
                    stats = cursor.fetchone()
                
                return stats
        except Exception as e:
            logger.error(f"Ошибка при получении статистики: {e}")
            return None
    
    def get_random_wish(self, gender: str, price_range: str, user_id: int):
        """Получение случайного желания по критериям"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                cursor.execute('''
                    SELECT w.*, us.wishes_fulfilled, us.wishes_received, us.rating 
                    FROM santa_wishes w
                    LEFT JOIN santa_user_stats us ON w.user_id = us.user_id
                    WHERE w.gender = ? AND w.price_range = ? AND w.is_active = 1 
                    AND w.is_moderated = 1 AND w.executor_id IS NULL AND w.user_id != ?
                ''', (gender, price_range, user_id))
                
                wishes = cursor.fetchall()
                
                if not wishes:
                    return None
                
                import random
                return random.choice(wishes)
        except Exception as e:
            logger.error(f"Ошибка при получении случайного желания: {e}")
            return None
    
    def update_wish_executor(self, wish_id: int, executor_id: int):
        """Обновление исполнителя желания"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    UPDATE santa_wishes 
                    SET executor_id = ? 
                    WHERE id = ?
                ''', (executor_id, wish_id))
                conn.commit()
                logger.info(f"Обновлен исполнитель желания #{wish_id}: {executor_id}")
                return True
        except Exception as e:
            logger.error(f"Ошибка обновления исполнителя желания: {e}")
            return False
    
    def get_wish(self, wish_id: int):
        """Получение желания по ID"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT * FROM santa_wishes WHERE id = ?', (wish_id,))
                return cursor.fetchone()
        except Exception as e:
            logger.error(f"Ошибка получения желания: {e}")
            return None
    
    def update_user_santa_rating(self, user_id: int, change: int):
        """Обновление рейтинга пользователя Тайного Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                cursor.execute('''
                    UPDATE santa_user_stats 
                    SET rating = rating + ?, updated_at = CURRENT_TIMESTAMP 
                    WHERE user_id = ?
                ''', (change, user_id))
                
                cursor.execute('''
                    UPDATE santa_user_stats 
                    SET rating = CASE 
                        WHEN rating < 0 THEN 0
                        WHEN rating > 200 THEN 200
                        ELSE rating
                    END
                    WHERE user_id = ?
                ''', (user_id,))
                
                conn.commit()
                logger.debug(f"Обновлен рейтинг пользователя {user_id}: изменение {change}")
                return True
        except Exception as e:
            logger.error(f"Ошибка при обновлении рейтинга: {e}")
            return False
    
    def update_wish_confirmation(self, wish_id: int, is_confirmed: bool):
        """Подтверждение получения подарка"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                cursor.execute('SELECT * FROM santa_wishes WHERE id = ?', (wish_id,))
                wish = cursor.fetchone()
                
                if not wish:
                    logger.warning(f"Желание #{wish_id} не найдено")
                    return False
                
                wish_id, user_id, username, gender, price_range, image_url, link, description, is_active, is_moderated, executor_id, is_confirmed_old, created_at = wish
                
                if is_confirmed:
                    cursor.execute('UPDATE santa_wishes SET is_confirmed = 1 WHERE id = ?', (wish_id,))
                    
                    cursor.execute('''
                        UPDATE santa_user_stats 
                        SET wishes_fulfilled = wishes_fulfilled + 1, updated_at = CURRENT_TIMESTAMP 
                        WHERE user_id = ?
                    ''', (executor_id,))
                    
                    cursor.execute('''
                        UPDATE santa_user_stats 
                        SET wishes_received = wishes_received + 1, updated_at = CURRENT_TIMESTAMP 
                        WHERE user_id = ?
                    ''', (user_id,))
                    
                    conn.commit()
                    logger.info(f"Подтверждено получение подарка для желания #{wish_id}")
                    return True
                else:
                    cursor.execute('UPDATE santa_wishes SET executor_id = NULL WHERE id = ?', (wish_id,))
                    conn.commit()
                    logger.info(f"Отменено исполнение желания #{wish_id}")
                    return True
                    
        except Exception as e:
            logger.error(f"Ошибка подтверждения желания: {e}")
            return False
    
    def generate_secret_code(self, wish_id: int, santa_user_id: int, receiver_user_id: int) -> str:
        """Генерация уникального секретного кода для чата"""
        code_string = f"{wish_id}_{santa_user_id}_{receiver_user_id}_{time.time()}"
        return hashlib.md5(code_string.encode()).hexdigest()[:12]
    
    # ============ ДОПОЛНИТЕЛЬНЫЕ ФУНКЦИИ ДЛЯ ТАЙНОГО САНТЫ ============
    
    def get_user_wishes(self, user_id: int) -> List[tuple]:
        """Получение всех желаний пользователя"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT * FROM santa_wishes WHERE user_id = ? ORDER BY created_at DESC', (user_id,))
                return cursor.fetchall()
        except Exception as e:
            logger.error(f"Ошибка получения желаний пользователя: {e}")
            return []
    
    def get_executed_wishes(self, user_id: int) -> List[tuple]:
        """Получение желаний, исполненных пользователем"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT * FROM santa_wishes WHERE executor_id = ? AND is_confirmed = 0', (user_id,))
                return cursor.fetchall()
        except Exception as e:
            logger.error(f"Ошибка получения исполненных желаний: {e}")
            return []
    
    def cancel_wish_execution(self, wish_id: int):
        """Отмена исполнения желания"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('UPDATE santa_wishes SET executor_id = NULL WHERE id = ?', (wish_id,))
                conn.commit()
                logger.info(f"Отменено исполнение желания #{wish_id}")
                return True
        except Exception as e:
            logger.error(f"Ошибка отмены исполнения желания: {e}")
            return False
    
    def get_moderation_queue(self) -> List[tuple]:
        """Получение очереди на модерацию"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT * FROM santa_wishes WHERE is_moderated = 0 ORDER BY created_at ASC')
                return cursor.fetchall()
        except Exception as e:
            logger.error(f"Ошибка получения очереди модерации: {e}")
            return []
    
    def approve_wish(self, wish_id: int):
        """Одобрение желания модератором"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('UPDATE santa_wishes SET is_active = 1, is_moderated = 1 WHERE id = ?', (wish_id,))
                conn.commit()
                logger.info(f"Одобрено желание #{wish_id}")
                return True
        except Exception as e:
            logger.error(f"Ошибка одобрения желания: {e}")
            return False
    
    def reject_wish(self, wish_id: int):
        """Отклонение желания модератором"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('DELETE FROM santa_wishes WHERE id = ?', (wish_id,))
                conn.commit()
                logger.info(f"Отклонено желание #{wish_id}")
                return True
        except Exception as e:
            logger.error(f"Ошибка отклонения желания: {e}")
            return False
    
    def add_santa_report(self, wish_id: int, reporter_id: int, reporter_username: str, reason: str):
        """Добавление жалобы на желание"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO santa_reports (wish_id, reporter_id, reporter_username, reason)
                    VALUES (?, ?, ?, ?)
                ''', (wish_id, reporter_id, reporter_username, reason))
                conn.commit()
                logger.info(f"Добавлена жалоба на желание #{wish_id} от {reporter_username}")
                return True
        except Exception as e:
            logger.error(f"Ошибка добавления жалобы: {e}")
            return False
    
    def get_wish_reports(self, wish_id: int) -> List[tuple]:
        """Получение жалоб на желание"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT * FROM santa_reports WHERE wish_id = ?', (wish_id,))
                return cursor.fetchall()
        except Exception as e:
            logger.error(f"Ошибка получения жалоб на желание: {e}")
            return []
    
    def deactivate_wish(self, wish_id: int):
        """Деактивация желания (например, после 3 жалоб)"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('UPDATE santa_wishes SET is_active = 0 WHERE id = ?', (wish_id,))
                conn.commit()
                logger.info(f"Деактивировано желание #{wish_id}")
                return True
        except Exception as e:
            logger.error(f"Ошибка деактивации желания: {e}")
            return False
    
    def generate_share_code(self, user_id: int) -> str:
        """Генерация кода для шаринга списка желаний"""
        code = hashlib.md5(f"{user_id}_{time.time()}".encode()).hexdigest()[:8]
        
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('INSERT OR REPLACE INTO santa_share_links (user_id, share_code) VALUES (?, ?)', (user_id, code))
                conn.commit()
                logger.debug(f"Сгенерирован код шаринга для пользователя {user_id}: {code}")
                return code
        except Exception as e:
            logger.error(f"Ошибка при генерации кода шаринга: {e}")
            return f"share_{user_id}"
    
    def get_user_by_share_code(self, share_code: str):
        """Получение пользователя по коду шаринга"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT user_id FROM santa_share_links WHERE share_code = ?', (share_code,))
                result = cursor.fetchone()
                return result[0] if result else None
        except Exception as e:
            logger.error(f"Ошибка получения пользователя по коду шаринга: {e}")
            return None
    
    # ============ АДМИНИСТРАТИВНЫЕ ФУНКЦИИ ============
    
    def get_all_santa_users(self) -> List[int]:
        """Получение всех пользователей Тайного Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT DISTINCT user_id FROM santa_user_stats')
                results = cursor.fetchall()
                return [row[0] for row in results]
        except Exception as e:
            logger.error(f"Ошибка получения пользователей Тайного Санты: {e}")
            return []
    
    def get_santa_stats_summary(self) -> Dict:
        """Получение сводной статистики Тайного Санты"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                cursor.execute('SELECT COUNT(*) FROM santa_user_stats')
                total_users = cursor.fetchone()[0]
                
                cursor.execute('SELECT COUNT(*) FROM santa_wishes')
                total_wishes = cursor.fetchone()[0]
                
                cursor.execute('SELECT COUNT(*) FROM santa_wishes WHERE is_active = 1 AND is_moderated = 1')
                active_wishes = cursor.fetchone()[0]
                
                cursor.execute('SELECT COUNT(*) FROM santa_wishes WHERE executor_id IS NOT NULL')
                executed_wishes = cursor.fetchone()[0]
                
                cursor.execute('SELECT COUNT(*) FROM santa_wishes WHERE is_confirmed = 1')
                confirmed_wishes = cursor.fetchone()[0]
                
                cursor.execute('SELECT COUNT(*) FROM santa_chats WHERE is_active = 1')
                active_chats = cursor.fetchone()[0]
                
                return {
                    'total_users': total_users,
                    'total_wishes': total_wishes,
                    'active_wishes': active_wishes,
                    'executed_wishes': executed_wishes,
                    'confirmed_wishes': confirmed_wishes,
                    'active_chats': active_chats
                }
        except Exception as e:
            logger.error(f"Ошибка получения сводной статистики: {e}")
            return {}
    
    def cleanup_old_data(self, days: int = 30):
        """Очистка старых данных"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                # Удаляем неактивные чаты старше N дней
                cursor.execute('''
                    DELETE FROM santa_chats 
                    WHERE is_active = 0 AND created_at < datetime('now', ?)
                ''', (f'-{days} days',))
                
                # Удаляем старые сообщения чатов
                cursor.execute('''
                    DELETE FROM santa_chat_messages 
                    WHERE created_at < datetime('now', ?)
                ''', (f'-{days*2} days',))
                
                conn.commit()
                logger.info(f"Выполнена очистка данных старше {days} дней")
                return True
        except Exception as e:
            logger.error(f"Ошибка очистки старых данных: {e}")
            return False

# Глобальный экземпляр базы данных для использования в обоих ботах
shared_db = Database()

# Функция для получения общего экземпляра
def get_shared_database():
    return shared_db