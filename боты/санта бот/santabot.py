import logging
import sqlite3
import re
import random
import threading
import hashlib
import time
import os
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
import asyncio
db_path = os.getenv('DATABASE_PATH', 'anon_chat.db')
from telegram.error import NetworkError, RetryAfter, TimedOut, BadRequest, Forbidden
import functools
import os
from dotenv import load_dotenv

# Загрузка переменных окружения
load_dotenv()

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

ADMIN_ID = int(os.getenv('ADMIN_ID', 1510929755))
ANON_CHAT_BOT_USERNAME = os.getenv('ANON_CHAT_BOT_USERNAME', 'ProAnonkaChatbot')

db_lock = threading.Lock()
broadcast_state = {}

def enable_wal_mode():
    """Включаем WAL режим для SQLite для поддержки многопоточности"""
    try:
        db_path = os.getenv('DATABASE_PATH', 'anon_chat.db')
        conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
        cursor = conn.cursor()
        
        # Включаем WAL режим
        cursor.execute('PRAGMA journal_mode=WAL')
        result = cursor.fetchone()
        logger.info(f"WAL режим: {result[0]}")
        
        # Настраиваем для лучшей производительности
        cursor.execute('PRAGMA synchronous=NORMAL')
        cursor.execute('PRAGMA cache_size=10000')
        cursor.execute('PRAGMA busy_timeout=5000')  # 5 секунд таймаут
        
        conn.close()
        logger.info("✅ WAL режим активирован для базы данных")
        return True
    except Exception as e:
        logger.error(f"Ошибка при включении WAL режима: {e}")
        return False

def retry_on_network_error(func):
    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        max_retries = 3
        for attempt in range(max_retries):
            try:
                return await func(*args, **kwargs)
            except (NetworkError, TimedOut) as e:
                if attempt == max_retries - 1:
                    logger.warning(f"Network error after {max_retries} attempts: {e}")
                    return
                wait_time = 2 ** attempt
                logger.warning(f"Network error, attempt {attempt + 1}/{max_retries}. Retrying in {wait_time}s: {e}")
                await asyncio.sleep(wait_time)
            except RetryAfter as e:
                wait_time = e.retry_after
                logger.warning(f"Rate limited, waiting {wait_time}s: {e}")
                await asyncio.sleep(wait_time)
            except BadRequest as e:
                if "Message is not modified" in str(e) or "Message text is empty" in str(e) or "There is no text in the message to edit" in str(e):
                    logger.debug(f"Ignoring message edit error: {e}")
                    return
                else:
                    logger.warning(f"Bad request error: {e}")
                    return
            except Exception as e:
                logger.warning(f"Unexpected error in {func.__name__}: {e}")
                if attempt == max_retries - 1:
                    return
        return None
    return wrapper

def init_db():
    try:
        # Используем ту же базу данных, что и в bot.py
        db_path = os.getenv('DATABASE_PATH', 'anon_chat.db')
        conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
        cursor = conn.cursor()
        
        # Проверяем существование таблиц и создаем если их нет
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
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS santa_share_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                share_code TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Проверяем таблицу santa_chats (должна быть создана в database.py)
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
        
        # Создаем индексы для оптимизации
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_chats_secret ON santa_chats(chat_secret_code)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_chats_users ON santa_chats(user1_id, user2_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_wishes_user ON santa_wishes(user_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_wishes_executor ON santa_wishes(executor_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_wishes_active ON santa_wishes(is_active)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_santa_wishes_moderated ON santa_wishes(is_moderated)')
        
        conn.commit()
        conn.close()
        logger.info("🎄 База данных успешно инициализирована")
        
    except Exception as e:
        logger.error(f"❄️ Ошибка при инициализации БД: {e}", exc_info=True)

def get_db_connection():
    """Получение соединения с БД для ОБОИХ ботов"""
    try:
        # Используем общую БД в корневой папке
        import os
        current_dir = os.path.dirname(os.path.abspath(__file__))
        
        # Поднимаемся на уровень выше (в корневую папку)
        root_dir = os.path.dirname(current_dir)
        db_path = os.path.join(root_dir, 'shared_anon_chat.db')
        
        # Нормализуем путь
        db_path = os.path.normpath(db_path)
        
        print(f"📁 [Санта] Подключаемся к БД: {db_path}")
        
        # Подключаемся с включенным WAL режимом
        conn = sqlite3.connect(
            db_path,
            check_same_thread=False,
            timeout=30.0,
            isolation_level=None
        )
        
        # Настраиваем соединение
        cursor = conn.cursor()
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.execute('PRAGMA synchronous=NORMAL')
        cursor.execute('PRAGMA busy_timeout=5000')
        cursor.execute('PRAGMA cache_size=10000')
        cursor.execute('PRAGMA foreign_keys=ON')
        
        return conn
        
    except Exception as e:
        print(f"❌ [Санта] Ошибка подключения к БД: {e}")
        raise

def create_santa_chat_fixed(wish_id: int, santa_user_id: int, receiver_user_id: int) -> str:
    """Создание чата Санты БЕЗ обращения к таблице users"""
    logger.info(f"Создание чата: wish_id={wish_id}, santa={santa_user_id}, receiver={receiver_user_id}")
    
    max_retries = 3
    for attempt in range(max_retries):
        try:
            # Генерируем уникальный 12-символьный код
            secret_code = hashlib.md5(f"{wish_id}_{santa_user_id}_{receiver_user_id}_{time.time()}".encode()).hexdigest()[:12]
            logger.info(f"Попытка {attempt+1}/{max_retries}: Код: {secret_code}")
            
            conn = get_db_connection()
            cursor = conn.cursor()
            
            # Начинаем транзакцию
            cursor.execute('BEGIN IMMEDIATE')
            
            # 1. Получаем описание желания
            cursor.execute('SELECT description FROM santa_wishes WHERE id = ?', (wish_id,))
            wish_result = cursor.fetchone()
            
            if not wish_result:
                logger.error(f"Желание #{wish_id} не найдено")
                conn.rollback()
                conn.close()
                return None
            
            wish_description = wish_result[0]
            
            # 2. Проверяем, существует ли уже активный чат
            cursor.execute('''
                SELECT chat_secret_code FROM santa_chats 
                WHERE wish_id = ? AND is_active = 1
            ''', (wish_id,))
            existing_chat = cursor.fetchone()
            
            if existing_chat:
                logger.info(f"Активный чат уже существует: {existing_chat[0]}")
                conn.commit()
                conn.close()
                return existing_chat[0]
            
            # 3. Проверяем текущего исполнителя
            cursor.execute('SELECT executor_id FROM santa_wishes WHERE id = ?', (wish_id,))
            current_executor = cursor.fetchone()
            
            if current_executor and current_executor[0] is not None:
                if current_executor[0] != santa_user_id:
                    # Исполнитель - другой пользователь
                    logger.warning(f"Желание #{wish_id} уже выбрал ДРУГОЙ: {current_executor[0]}")
                    conn.rollback()
                    conn.close()
                    return None
                else:
                    # Исполнитель - это текущий пользователь (предыдущая попытка не завершилась)
                    logger.info(f"Вы уже исполнитель желания #{wish_id}")
            
            # 4. Обновляем исполнителя (если еще не обновлено)
            cursor.execute('UPDATE santa_wishes SET executor_id = ? WHERE id = ?', 
                          (santa_user_id, wish_id))
            
            # 5. Создаем новый чат
            cursor.execute('''
                INSERT INTO santa_chats 
                (chat_secret_code, wish_id, user1_id, user2_id, wish_description)
                VALUES (?, ?, ?, ?, ?)
            ''', (secret_code, wish_id, santa_user_id, receiver_user_id, wish_description))
            
            # 6. Коммитим транзакцию
            conn.commit()
            conn.close()
            
            logger.info(f"✅ Чат создан успешно! Код: {secret_code}")
            return secret_code
            
        except sqlite3.OperationalError as e:
            logger.error(f"Попытка {attempt+1} не удалась: {e}")
            
            if 'conn' in locals():
                try:
                    conn.rollback()
                    conn.close()
                except:
                    pass
            
            if "locked" in str(e) and attempt < max_retries - 1:
                wait_time = 0.5 * (attempt + 1)
                logger.info(f"База заблокирована, жду {wait_time} секунд...")
                time.sleep(wait_time)
                continue
            
            return None
            
        except Exception as e:
            logger.error(f"Критическая ошибка: {e}", exc_info=True)
            
            if 'conn' in locals():
                try:
                    conn.rollback()
                    conn.close()
                except:
                    pass
            
            return None
    
    logger.error(f"Не удалось создать чат после {max_retries} попыток")
    return None

def add_santa_chat_message(secret_code: str, sender_id: int, message: str):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO santa_chat_messages (chat_secret_code, sender_id, message)
            VALUES (?, ?, ?)
        ''', (secret_code, sender_id, message))
        
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        logger.error(f"❄️ Ошибка при добавлении сообщения в чат Санты: {e}")
        return False

def get_santa_chat_messages(secret_code: str, limit: int = 50):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT sender_id, message, created_at 
            FROM santa_chat_messages 
            WHERE chat_secret_code = ? 
            ORDER BY created_at ASC 
            LIMIT ?
        ''', (secret_code, limit))
        
        results = cursor.fetchall()
        messages = []
        for row in results:
            messages.append({
                'sender_id': row[0],
                'message': row[1],
                'created_at': row[2]
            })
        
        conn.close()
        return messages
    except Exception as e:
        logger.error(f"❄️ Ошибка при получении сообщений чата Санты: {e}")
        return []

def get_user_santa_chats(user_id: int):
    """Получение всех чатов Санты пользователя"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT sc.*, w.description
            FROM santa_chats sc
            LEFT JOIN santa_wishes w ON sc.wish_id = w.id
            WHERE (sc.user1_id = ? OR sc.user2_id = ?) 
            AND sc.is_active = 1
            ORDER BY sc.created_at DESC
        ''', (user_id, user_id))
        
        results = cursor.fetchall()
        chats = []
        
        for row in results:
            chat_secret_code, user1_id, user2_id, wish_id, wish_description, is_active, created_at, description = row
            chats.append({
                'chat_secret_code': chat_secret_code,
                'user1_id': user1_id,
                'user2_id': user2_id,
                'wish_id': wish_id,
                'wish_description': wish_description,
                'is_active': bool(is_active),
                'created_at': created_at,
                'description': description
            })
        
        conn.close()
        return chats
    except Exception as e:
        logger.error(f"❄️ Ошибка при получении чатов Санты пользователя: {e}")
        return []

def update_santa_chat_status(secret_code: str, is_active: bool):
    """Обновление статуса чата Санты"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE santa_chats 
            SET is_active = ? 
            WHERE chat_secret_code = ?
        ''', (is_active, secret_code))
        
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        logger.error(f"❄️ Ошибка при обновлении статуса чата Санты: {e}")
        return False

def save_wish_to_db(user_id, username, wish_data):
    """Сохранение желания в базу данных"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO santa_wishes (user_id, username, gender, price_range, image_url, link, description, is_active, is_moderated)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)
        ''', (user_id, username, 
              wish_data['wish_gender'],
              wish_data['wish_price'],
              wish_data['wish_photo'],
              wish_data['wish_link'],
              wish_data['wish_description']))
        
        wish_id = cursor.lastrowid
        
        cursor.execute('SELECT * FROM santa_user_stats WHERE user_id = ?', (user_id,))
        stats = cursor.fetchone()
        
        if not stats:
            cursor.execute('INSERT INTO santa_user_stats (user_id, username) VALUES (?, ?)', (user_id, username))
        
        conn.commit()
        conn.close()
        
        return wish_id
    except sqlite3.OperationalError as e:
        if "locked" in str(e):
            time.sleep(0.5)
            return save_wish_to_db(user_id, username, wish_data)
        else:
            raise e
    except Exception as e:
        logger.error(f"🎅 Ошибка при сохранении желания: {e}")
        raise e

def get_user_stats(user_id, username=None):
    try:
        conn = get_db_connection()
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
        
        conn.close()
        return stats
    except Exception as e:
        logger.error(f"🎄 Ошибка при получении статистики: {e}")
        return None

def update_user_rating(user_id, change):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('UPDATE santa_user_stats SET rating = rating + ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?', (change, user_id))
        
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
        conn.close()
    except Exception as e:
        logger.error(f"🌟 Ошибка при обновлении рейтинга: {e}")

def generate_share_code(user_id):
    code = hashlib.md5(f"{user_id}_{time.time()}".encode()).hexdigest()[:8]
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('INSERT OR REPLACE INTO santa_share_links (user_id, share_code) VALUES (?, ?)', (user_id, code))
        
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"✨ Ошибка при генерации кода шаринга: {e}")
    
    return code

def check_moderation_queue():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT COUNT(*) FROM santa_wishes WHERE is_moderated = 0')
        count = cursor.fetchone()[0]
        
        conn.close()
        return count
    except Exception as e:
        logger.error(f"🎁 Ошибка при проверке модерации: {e}")
        return 0

def get_next_moderation_wish():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM santa_wishes WHERE is_moderated = 0 ORDER BY created_at ASC LIMIT 1')
        
        wish = cursor.fetchone()
        conn.close()
        return wish
    except Exception as e:
        logger.error(f"❄️ Ошибка при получении объявления на модерации: {e}")
        return None

def update_wish_moderation(wish_id, is_approved):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        if is_approved:
            cursor.execute('UPDATE santa_wishes SET is_active = 1, is_moderated = 1 WHERE id = ?', (wish_id,))
        else:
            cursor.execute('DELETE FROM santa_wishes WHERE id = ?', (wish_id,))
        
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"🎅 Ошибка при обновлении статуса модерации: {e}")

def get_random_wish(gender, price_range, user_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
    SELECT w.*, us.wishes_fulfilled, us.wishes_received
    FROM santa_wishes w
    LEFT JOIN santa_user_stats us ON w.user_id = us.user_id
    WHERE w.gender = ? AND w.price_range = ? AND w.is_active = 1 
    AND w.is_moderated = 1 AND w.executor_id IS NULL AND w.user_id != ?
''', (gender, price_range, user_id))
        
        wishes = cursor.fetchall()
        conn.close()
        
        if not wishes:
            return None
        
        return random.choice(wishes)
    except Exception as e:
        logger.error(f"✨ Ошибка при получении случайного желания: {e}")
        return None

@retry_on_network_error
async def safe_edit_message(query, text, reply_markup=None, parse_mode='Markdown'):
    try:
        if text and text.strip():
            await query.edit_message_text(
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode
            )
            return True
        else:
            logger.warning("Попытка редактирования сообщения с пустым текстом")
            return True
    except BadRequest as e:
        if "Message is not modified" in str(e) or "Message text is empty" in str(e) or "There is no text in the message to edit" in str(e):
            return True
        elif "Message can't be edited" in str(e):
            # Не удалось отредактировать сообщение с фото, отправляем новое
            await query.message.reply_text(
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode
            )
            return True
        else:
            logger.warning(f"Ошибка при редактировании сообщения: {e}")
            try:
                await query.message.reply_text(
                    text=text,
                    reply_markup=reply_markup,
                    parse_mode=parse_mode
                )
                return True
            except Exception as e2:
                logger.error(f"Не удалось отправить сообщение: {e2}")
                return False
    except Exception as e:
        logger.error(f"Неизвестная ошибка при редактировании: {e}")
        return False

@retry_on_network_error
async def safe_send_message(bot, chat_id, text, reply_markup=None, parse_mode='Markdown'):
    try:
        if text and text.strip():
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode
            )
            return True
        else:
            logger.warning("Попытка отправки сообщения с пустым текстом")
            return False
    except Exception as e:
        logger.error(f"Ошибка при отправке сообщения: {e}")
        return False

@retry_on_network_error
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("🎁 Найти подарок для кого-то", callback_data='give_gift')],
        [InlineKeyboardButton("🌟 Создать список желаний", callback_data='create_wish')],
        [InlineKeyboardButton("📊 Моя статистика", callback_data='my_stats')],
        [InlineKeyboardButton("🔗 Поделиться своим списком", callback_data='share_my_wishes')],
        [InlineKeyboardButton("💬 Мои чаты Санты", callback_data='my_santa_chats_main')],
    ]
    
    if update.effective_user.id == ADMIN_ID:
        keyboard.append([InlineKeyboardButton("📢 Рассылка (админ)", callback_data='admin_broadcast')])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    welcome_text = (
        "🎅 *Добро пожаловать в Тайного Санту!* 🎄\n\n"
        "_Помогаем дарить и получать подарки перед Новым Годом!_\n\n"
        "✨ *Новая функция:*\n"
        "💬 *Секретные анонимные чаты* для координации подарков!\n\n"
        "❄️ Что вы хотите сделать?"
    )
    
    if update.message:
        await update.message.reply_text(
            welcome_text,
            parse_mode='Markdown',
            reply_markup=reply_markup
        )
    else:
        query = update.callback_query
        await query.answer()
        await safe_edit_message(query, welcome_text, reply_markup)

@retry_on_network_error
async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id != ADMIN_ID:
        await update.message.reply_text("❌ Эта функция доступна только администратору!")
        return  # ← Эта строка была с неправильным отступом
    
    keyboard = [
        [
            InlineKeyboardButton("👥 Все пользователи", callback_data="broadcast_all"),
            InlineKeyboardButton("🔥 Активные (30 дней)", callback_data="broadcast_active_30")
        ],
        [
            InlineKeyboardButton("⚡ Активные (7 дней)", callback_data="broadcast_active_7"),
            InlineKeyboardButton("❌ Отмена", callback_data="broadcast_cancel")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        "📢 *РАССЫЛКА СООБЩЕНИЙ*\n\nВыберите аудиторию для рассылки:",
        reply_markup=reply_markup,
        parse_mode='Markdown'
    )

@retry_on_network_error
async def broadcast_command_from_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    if user_id != ADMIN_ID:
        await query.message.reply_text("❌ Эта функция доступна только администратору!")
        return
    
    keyboard = [
        [
            InlineKeyboardButton("👥 Все пользователи", callback_data="broadcast_all"),
            InlineKeyboardButton("🔥 Активные (30 дней)", callback_data="broadcast_active_30")
        ],
        [
            InlineKeyboardButton("⚡ Активные (7 дней)", callback_data="broadcast_active_7"),
            InlineKeyboardButton("❌ Отмена", callback_data="broadcast_cancel")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    text = "📢 *РАССЫЛКА СООБЩЕНИЙ*\n\nВыберите аудиторию для рассылки:"
    await safe_edit_message(query, text, reply_markup)

@retry_on_network_error
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    data = query.data
    
    if data == 'give_gift':
        await show_gender_selection(query, context)
    elif data == 'create_wish':
        await show_wish_gender_selection(query, context)
    elif data == 'my_stats':
        await show_user_stats(query, context)
    elif data == 'share_my_wishes':
        await share_my_wishes(query, context)
    elif data == 'admin_broadcast':
        await broadcast_command_from_button(update, context)
    elif data == 'check_moderation':
        await check_moderation(query, context)
    elif data == 'my_santa_chats_main':
        await my_santa_chats_command_from_query(query, context)
    
    elif data.startswith('moderate_'):
        await handle_moderation(query, context, data)
    
    elif data in ['male', 'female'] and context.user_data.get('creating_wish'):
        await handle_wish_gender_selection(query, context, data)
    elif data in ['male', 'female']:
        await handle_gender_selection(query, context, data)
    
    elif data.startswith('price_') and context.user_data.get('creating_wish'):
        await handle_wish_price_selection(query, context, data)
    elif data.startswith('price_'):
        await handle_price_selection(query, context, data)
    
    elif data.startswith('execute_'):
        await handle_execute_wish(query, context, data)
    elif data.startswith('skip_'):
        await handle_skip_wish(query, context, data)
    elif data.startswith('report_'):
        await handle_report_wish(query, context, data)
    
    elif data.startswith('confirm_') or data.startswith('reject_'):
        await handle_confirmation(query, context, data)
    
    elif data.startswith('back_to_menu'):
        await start(update, context)
    elif data == 'back_to_gender':
        await show_wish_gender_selection(query, context)
    elif data == 'cancel_create':
        context.user_data.clear()
        await start(update, context)
    
    elif data.startswith('report_reason_') or data == 'cancel_report':
        await handle_report_reason(query, context, data)
    
    elif data in ['broadcast_all', 'broadcast_active_30', 'broadcast_active_7', 'broadcast_cancel',
                 'content_text', 'content_photo', 'content_video',
                 'confirm_broadcast', 'cancel_broadcast', 'change_content']:
        await broadcast_handler(update, context)

@retry_on_network_error
async def show_gender_selection(query, context):
    keyboard = [
        [InlineKeyboardButton("🎅 Мужской", callback_data='male')],
        [InlineKeyboardButton("🤶 Женский", callback_data='female')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    text = "🎁 *Для кого ищем подарок?*\n\n_Выберите пол человека, которому хотите сделать подарок:_"
    await safe_edit_message(query, text, reply_markup)

@retry_on_network_error
async def handle_gender_selection(query, context, gender):
    context.user_data['selected_gender'] = gender
    await show_price_selection(query, context)

@retry_on_network_error
async def show_price_selection(query, context):
    keyboard = [
        [InlineKeyboardButton("💰 Бюджетный (1-1000р)", callback_data='price_low')],
        [InlineKeyboardButton("💵 Средний (1000-5000р)", callback_data='price_medium')],
        [InlineKeyboardButton("💎 Премиум (5000р+)", callback_data='price_high')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    text = "💰 *Какой у вас бюджет на подарок?*\n\n_Выберите подходящую ценовую категорию:_"
    await safe_edit_message(query, text, reply_markup)

@retry_on_network_error
async def handle_price_selection(query, context, price_range):
    price_map = {
        'price_low': '1-1000',
        'price_medium': '1000-5000', 
        'price_high': '5000+'
    }
    
    context.user_data['selected_price'] = price_map[price_range]
    await show_available_wishes(query, context)

@retry_on_network_error
async def show_available_wishes(query, context):
    gender = context.user_data.get('selected_gender')
    price_range = context.user_data.get('selected_price')
    user_id = query.from_user.id
    
    if not gender or not price_range:
        text = "❌ *Недостаточно данных*\n\n_Пожалуйста, начните сначала._"
        await safe_edit_message(query, text)
        return
    
    wish_result = get_random_wish(gender, price_range, user_id)
    
    if not wish_result:
        text = (
            "📭 *Нет доступных желаний*\n\n"
            "_В этой категории пока нет списков желаний.\n"
            "Попробуйте выбрать другую категорию или создайте свой список первым!_"
        )
        await safe_edit_message(query, text)
        return
    
    (wish_id, wish_user_id, username, wish_gender, wish_price_range, image_url, link, 
     description, is_active, is_moderated, executor_id, is_confirmed, created_at,
     wishes_fulfilled, wishes_received, rating) = wish_result
    
    context.user_data['current_wish_id'] = wish_id
    
    if rating >= 180:
        trust_level = "🏆 Легенда"
        trust_emoji = "✨✨✨✨✨"
    elif rating >= 150:
        trust_level = "💎 Проверенный"
        trust_emoji = "✨✨✨✨"
    elif rating >= 120:
        trust_level = "👍 Надежный"
        trust_emoji = "✨✨✨"
    elif rating >= 90:
        trust_level = "✅ Активный"
        trust_emoji = "✨✨"
    else:
        trust_level = "🆕 Новый"
        trust_emoji = "✨"
    
    message_text = f"🎁 *Список желаний*\n\n"
message_text += "📋 *Описание:*\n"
message_text += f"_{description}_\n\n" if description else "_Описание отсутствует_\n\n"

if link:
    message_text += f"🔗 *Ссылка на пример:* {link}\n"

message_text += f"👫 *Пол:* {'🎅 Мужской' if wish_gender == 'male' else '🤶 Женский'}\n"
message_text += f"💰 *Бюджет:* {wish_price_range}р\n\n"

message_text += f"🎄 *Статистика получателя:*\n"
message_text += f"🎁 _Исполнил желаний:_ {wishes_fulfilled} | 🎁 _Получил подарков:_ {wishes_received}\n"
    
    keyboard = [
        [
            InlineKeyboardButton("🔍 Искать другое", callback_data=f'skip_{wish_id}'),
            InlineKeyboardButton("⚠️ Пожаловаться", callback_data=f'report_{wish_id}')
        ],
        [
            InlineKeyboardButton("✅ Хочу подарить!", callback_data=f'execute_{wish_id}')
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    try:
        if image_url:
            # Если есть фото, отправляем новое сообщение с фото
            await query.message.reply_photo(
                photo=image_url,
                caption=message_text,
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
        else:
            # Если нет фото, отправляем текстовое сообщение
            await query.message.reply_text(
                message_text,
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
        
        # Пытаемся удалить предыдущее сообщение с кнопками
        try:
            await query.delete_message()
        except Exception as e:
            logger.debug(f"Не удалось удалить сообщение: {e}")
            
    except Exception as e:
        logger.error(f"Error in show_available_wishes: {e}")
        await safe_edit_message(query, message_text, reply_markup)

@retry_on_network_error
async def handle_skip_wish(query, context, data):
    await show_available_wishes(query, context)

@retry_on_network_error
async def handle_report_wish(query, context, data):
    try:
        wish_id = int(data.split('_')[1])
    except:
        await query.answer("❌ Ошибка в данных жалобы", show_alert=True)
        return
    
    context.user_data['reporting_wish_id'] = wish_id
    
    keyboard = [
        [InlineKeyboardButton("🚫 Нарушение правил", callback_data='report_reason_1')],
        [InlineKeyboardButton("💰 Неверная цена", callback_data='report_reason_2')],
        [InlineKeyboardButton("🤔 Подозрительно", callback_data='report_reason_3')],
        [InlineKeyboardButton("📝 Другая причина", callback_data='report_reason_4')],
        [InlineKeyboardButton("↩️ Отмена", callback_data='cancel_report')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    text = "⚠️ *Пожаловаться на список желаний*\n\n_Выберите причину жалобы:_"
    await safe_edit_message(query, text, reply_markup)

@retry_on_network_error
async def handle_report_reason(query, context, data):
    user_id = query.from_user.id
    
    if data == 'cancel_report':
        await show_available_wishes(query, context)
        return
    
    wish_id = context.user_data.get('reporting_wish_id')
    if not wish_id:
        await query.answer("❌ Ошибка: ID желания не найден", show_alert=True)
        return
    
    reason_map = {
        'report_reason_1': 'Нарушение правил',
        'report_reason_2': 'Неверная цена',
        'report_reason_3': 'Подозрительная активность',
        'report_reason_4': 'Другая причина'
    }
    
    reason = reason_map.get(data, 'Другая причина')
    reporter_username = query.from_user.username or query.from_user.first_name
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT id FROM santa_wishes WHERE id = ?', (wish_id,))
        if not cursor.fetchone():
            await query.answer("❌ Желание не найдено", show_alert=True)
            conn.close()
            return
        
        cursor.execute('INSERT INTO santa_reports (wish_id, reporter_id, reporter_username, reason) VALUES (?, ?, ?, ?)',
                      (wish_id, user_id, reporter_username, reason))
        
        cursor.execute('SELECT COUNT(*) FROM santa_reports WHERE wish_id = ?', (wish_id,))
        report_count = cursor.fetchone()[0]
        
        if report_count >= 3:
            cursor.execute('UPDATE santa_wishes SET is_active = 0 WHERE id = ?', (wish_id,))
            
            await safe_send_message(
                context.bot,
                ADMIN_ID,
                f"⚠️ *Желание #{wish_id} отключено после 3 жалоб!*\n\n"
                f"❄️ Последняя причина: {reason}\n"
                f"🎄 Администратору на проверку!"
            )
        
        conn.commit()
        conn.close()
        
        if 'reporting_wish_id' in context.user_data:
            del context.user_data['reporting_wish_id']
        
        text = f"✅ *Жалоба отправлена!*\n\n_Причина:_ {reason}\n\nСпасибо за помощь в поддержании порядка! 🎅"
        
        # Отправляем новое сообщение
        await query.message.reply_text(text, parse_mode='Markdown')
        
        # Пытаемся удалить старое сообщение
        try:
            await query.delete_message()
        except:
            pass
        
        await asyncio.sleep(2)
        await show_available_wishes(query, context)
        
    except Exception as e:
        logger.error(f"❄️ Ошибка при сохранении жалобы: {e}")
        await query.answer(f"❌ Ошибка: {str(e)[:100]}", show_alert=True)

@retry_on_network_error
@retry_on_network_error
async def handle_execute_wish(query, context, data):
    """Исполнение желания - УПРОЩЕННАЯ ВЕРСИЯ"""
    logger.info("=" * 50)
    logger.info("=== НАЧАЛО handle_execute_wish (упрощенная) ===")
    
    try:
        wish_id = int(data.split('_')[1])
        logger.info(f"wish_id: {wish_id}")
    except:
        await query.answer("❌ Неверный ID желания", show_alert=True)
        return
    
    executor_id = query.from_user.id
    executor_username = query.from_user.username or query.from_user.first_name
    
    await query.answer("🔄 Обрабатываем ваш выбор...")
    
    try:
        # 1. Получаем данные о желании
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM santa_wishes WHERE id = ?', (wish_id,))
        wish = cursor.fetchone()
        
        if not wish:
            await query.message.reply_text("❌ *Желание не найдено!*", parse_mode='Markdown')
            conn.close()
            return
        
        (wish_id, wish_user_id, wish_username, gender, price_range, image_url, link, 
         description, is_active, is_moderated, executor_id_old, is_confirmed, created_at) = wish
        
        logger.info(f"Желание #{wish_id}: получатель={wish_user_id}, текущий исполнитель={executor_id_old}")
        
        # 2. Проверяем исполнителя
        if executor_id_old is not None and executor_id_old != executor_id:
            await query.message.reply_text(
                "❌ *Это желание уже выбрал другой Санта!*",
                parse_mode='Markdown'
            )
            conn.close()
            return
        
        # 3. СОЗДАЕМ ЧАТ (используем исправленную функцию)
        logger.info("Создаем чат...")
        secret_code = create_santa_chat_fixed(wish_id, executor_id, wish_user_id)
        
        if not secret_code:
            logger.error("Не удалось создать чат!")
            await query.message.reply_text(
                "❌ *Ошибка при создании чата!*\n\nПопробуйте позже.",
                parse_mode='Markdown'
            )
            return
        
        logger.info(f"✅ Чат создан! Код: {secret_code}")
        
        # 4. ОТПРАВЛЯЕМ УВЕДОМЛЕНИЯ
        
        # 4.1 Получателю
        notification_text = (
            f"🎁 *ВНИМАНИЕ! САНТА НАШЕЛСЯ!* 🎅\n\n"
            f"✨ *Кто-то хочет сделать вам подарок!*\n\n"
            f"🔑 *Секретный код чата:*\n"
            f"`{secret_code}`\n\n"
            f"💬 *Как начать общение:*\n"
            f"1. Перейдите в бота анонимного чата (@ProAnonkaChatbot)\n"
            f"2. Используйте команду: `/start santa_{secret_code}`\n"
            f"3. Или команду: `/santachat {secret_code}`\n\n"
            f"🎄 *Ссылка:* [Открыть чат](https://t.me/ProAnonkaChatbot?start=santa_{secret_code})"
        )
        
        try:
            await context.bot.send_message(
                chat_id=wish_user_id, 
                text=notification_text, 
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Не удалось уведомить получателя: {e}")
        
        # 4.2 Исполнителю
        executor_text = (
            f"✅ *ПОЗДРАВЛЯЕМ! ВЫ СТАЛИ САНТОЙ!* 🎅\n\n"
            f"🎁 Теперь вы дарите подарок пользователю @{wish_username}\n\n"
            f"🔑 *Ваш секретный код чата:*\n"
            f"`{secret_code}`\n\n"
            f"💬 *Как войти в анонимный чат:*\n"
            f"1. Перейдите в бота анонимного чата (@ProAnonkaChatbot)\n"
            f"2. Используйте команду: `/start santa_{secret_code}`\n"
            f"3. Или команду: `/santachat {secret_code}`\n\n"
            f"🎄 *Ссылка:* [Открыть чат](https://t.me/ProAnonkaChatbot?start=santa_{secret_code})"
        )
        
        await query.message.reply_text(executor_text, parse_mode='Markdown')
        
        logger.info("=== УСПЕШНО ЗАВЕРШЕНО ===")
        
    except Exception as e:
        logger.error(f"❌ ОШИБКА в handle_execute_wish: {e}", exc_info=True)
        await query.message.reply_text(
            f"❌ *Произошла ошибка!*\n\nПопробуйте позже.",
            parse_mode='Markdown'
        )
        
        # 9. Отправляем дополнительное сообщение с инструкциями
        instruction_text = (
            f"🎅 *Краткая инструкция:*\n\n"
            f"🔑 *Код чата:* `{secret_code}`\n\n"
            f"💬 *Быстрый старт:*\n"
            f"1. Нажмите на ссылку: [Открыть чат](https://t.me/{ANON_CHAT_BOT_USERNAME}?start=santa_{secret_code})\n"
            f"2. Или используйте команду в @{ANON_CHAT_BOT_USERNAME}:\n"
            f"`/start santa_{secret_code}`\n"
            f"`/santachat {secret_code}`\n\n"
            f"📱 *Чат будет доступен в разделе:*\n"
            f"💬 Мои чаты Санты\n\n"
            f"✨ *Удачи в исполнении желания!*"
        )
        
        try:
            await query.message.reply_text(instruction_text, parse_mode='Markdown')
        except Exception as e:
            logger.error(f"Не удалось отправить инструкции: {e}")
        
        logger.info(f"=== УСПЕШНО ЗАВЕРШЕНО: wish_id={wish_id}, executor={executor_id}, receiver={wish_user_id}, code={secret_code} ===")
        
    except Exception as e:
        logger.error(f"❌ КРИТИЧЕСКАЯ ОШИБКА в handle_execute_wish: {e}", exc_info=True)
        
        # Пытаемся отправить сообщение об ошибке пользователю
        try:
            error_message = (
                f"❌ *Произошла ошибка!*\n\n"
                f"_Подробности:_ {str(e)[:200]}\n\n"
                f"✨ Пожалуйста, попробуйте еще раз или обратитесь в поддержку."
            )
            await query.message.reply_text(error_message, parse_mode='Markdown')
        except Exception as e2:
            logger.error(f"Не удалось отправить сообщение об ошибке: {e2}")

@retry_on_network_error
async def handle_confirmation(query, context, data):
    try:
        action, wish_id_str = data.split('_')
        wish_id = int(wish_id_str)
    except:
        await query.message.reply_text("❌ *Неверные данные*", parse_mode='Markdown')
        return
    
    user_id = query.from_user.id
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM santa_wishes WHERE id = ?', (wish_id,))
        wish = cursor.fetchone()
        
        if not wish:
            await query.message.reply_text("❌ *Желание не найдено*", parse_mode='Markdown')
            conn.close()
            return
        
        (wish_id, wish_user_id, wish_username, gender, price_range, image_url, link, 
         description, is_active, is_moderated, executor_id, is_confirmed, created_at) = wish
        
        if wish_user_id != user_id:
            await query.message.reply_text("❌ *Только владелец желания может подтвердить получение!*", parse_mode='Markdown')
            conn.close()
            return
        
        if is_confirmed:
            await query.message.reply_text("✅ *Получение уже подтверждено!*", parse_mode='Markdown')
            conn.close()
            return
        
        if action == 'confirm':
            cursor.execute('UPDATE santa_wishes SET is_confirmed = 1 WHERE id = ?', (wish_id,))
            
            cursor.execute('UPDATE santa_user_stats SET wishes_fulfilled = wishes_fulfilled + 1, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?', (executor_id,))
            
            cursor.execute('UPDATE santa_user_stats SET wishes_received = wishes_received + 1, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?', (wish_user_id,))
            
            update_user_rating(executor_id, 10)
            
            cursor.execute('SELECT chat_secret_code FROM santa_chats WHERE wish_id = ? AND is_active = 1', (wish_id,))
            chat_result = cursor.fetchone()
            if chat_result:
                secret_code = chat_result[0]
                update_santa_chat_status(secret_code, False)
            
            conn.commit()
            
            notification_text = (
                f"🎉 *ПОДАРОК ПОЛУЧЕН!*\n\n"
                f"🎁 Получатель подтвердил получение вашего подарка!\n\n"
                f"✅ *Ваша статистика обновлена:*\n"
                f"• 🎁 _Исполнено желаний:_ +1\n"
                f"• ⭐ _Рейтинг:_ +10 очков\n\n"
                f"❄️ _Вы сделали кого-то счастливее!_\n"
                f"🎄 Спасибо за вашу щедрость!"
            )
            await safe_send_message(context.bot, executor_id, notification_text)
            
            text = "✅ *Спасибо за подтверждение!*\n\n_Вы помогли Санте завершить его миссию._\n\n🎁 Пусть этот подарок приносит радость!"
            await query.message.reply_text(text, parse_mode='Markdown')
            
        elif action == 'reject':
            cursor.execute('UPDATE santa_wishes SET executor_id = NULL WHERE id = ?', (wish_id,))
            
            update_user_rating(executor_id, -10)
            
            conn.commit()
            
            notification_text = (
                f"❌ *Подарок не дошел...*\n\n"
                f"🎁 Получатель не подтвердил получение подарка.\n\n"
                f"⚠️ *Ваш рейтинг уменьшен на 10 очков.*\n\n"
                f"🎅 _Не отчаивайтесь! Попробуйте снова с другим желанием._"
            )
            await safe_send_message(context.bot, executor_id, notification_text)
            
            text = "❌ *Исполнение отменено.*\n\n_Возможно, подарок еще в пути или возникли проблемы._"
            await query.message.reply_text(text, parse_mode='Markdown')
        
        conn.close()
    except Exception as e:
        logger.error(f"❄️ Ошибка при подтверждении: {e}")
        await query.message.reply_text("❌ *Ошибка при обработке*\n\n_Попробуйте еще раз позже!_", parse_mode='Markdown')

@retry_on_network_error
async def show_wish_gender_selection(query, context):
    context.user_data.clear()
    context.user_data['creating_wish'] = True
    context.user_data['wish_stage'] = 'gender'
    
    keyboard = [
        [InlineKeyboardButton("🎅 Мужской", callback_data='male')],
        [InlineKeyboardButton("🤶 Женский", callback_data='female')],
        [InlineKeyboardButton("↩️ Отмена", callback_data='cancel_create')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    text = (
        "🌟 **Шаг 1: Ваш пол**\n\n"
        "_Выберите ваш пол для подбора подарков:_\n\n"
        "🎅 *Мужской* - для мужчин\n"
        "🤶 *Женский* - для женщин"
    )
    await safe_edit_message(query, text, reply_markup)

@retry_on_network_error
async def handle_wish_gender_selection(query, context, gender):
    context.user_data['wish_gender'] = gender
    context.user_data['wish_stage'] = 'price'
    
    keyboard = [
        [InlineKeyboardButton("💰 Бюджетный (1-1000р)", callback_data='price_low')],
        [InlineKeyboardButton("💵 Средний (1000-5000р)", callback_data='price_medium')],
        [InlineKeyboardButton("💎 Премиум (5000р+)", callback_data='price_high')],
        [InlineKeyboardButton("↩️ Назад", callback_data='back_to_gender')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    text = (
        "💰 **Шаг 2: Бюджет подарка**\n\n"
        "_Какую сумму вы ожидаете на подарок?_\n\n"
        "💰 *Бюджетный* - 1-1000 рублей\n"
        "💵 *Средний* - 1000-5000 рублей\n"
        "💎 *Премиум* - 5000 рублей и больше"
    )
    await safe_edit_message(query, text, reply_markup)

@retry_on_network_error
async def handle_wish_price_selection(query, context, data):
    price_map = {
        'price_low': '1-1000',
        'price_medium': '1000-5000',
        'price_high': '5000+'
    }
    
    context.user_data['wish_price'] = price_map[data]
    context.user_data['wish_stage'] = 'description'
    
    text = (
        "📝 **Шаг 3: Описание желания**\n\n"
        "_Опишите, что бы вы хотели получить в подарок:_\n\n"
        "🎁 *Примеры:*\n"
        "• \"Книга про путешествия\"\n"
        "• \"Теплый свитер\"\n"
        "• \"Набор для творчества\"\n\n"
        "✨ **Отправьте описание текстом:**"
    )
    await safe_edit_message(query, text)

@retry_on_network_error
async def handle_all_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    if user_id in broadcast_state:
        await process_broadcast_content(update, context)
        return
    
    if 'wish_stage' not in context.user_data:
        return
    
    stage = context.user_data['wish_stage']
    
    if stage == 'description':
        if update.message.text:
            description = update.message.text.strip()
            if len(description) < 5:
                await update.message.reply_text(
                    "❌ *Слишком короткое описание!*\n\n_Напишите минимум 5 символов._",
                    parse_mode='Markdown'
                )
                return
            
            context.user_data['wish_description'] = description
            context.user_data['wish_stage'] = 'link'
            
            await update.message.reply_text(
                "✅ *Описание сохранено!*\n\n"
                "🔗 **Шаг 4: Ссылка на пример**\n\n"
                "_Если есть конкретная вещь, которую хотите..._\n\n"
                "🎁 *Пример:* https://example.com/gift\n\n"
                "✨ **Отправьте ссылку (обязательно):**",
                parse_mode='Markdown'
            )
        elif update.message.photo:
            await update.message.reply_text(
                "❌ *Пожалуйста, сначала напишите описание подарка!*\n\n"
                "🎁 **Описание является обязательным полем.**",
                parse_mode='Markdown'
            )
    
    elif stage == 'link':
        if update.message.text:
            text = update.message.text.strip()
            
            if not re.match(r'https?://[^\s]+', text):
                await update.message.reply_text(
                    "❌ *Неверная ссылка!*\n\n"
                    "_Начните с http:// или https://_\n"
                    "🔗 *Ссылка является обязательным полем.*",
                    parse_mode='Markdown'
                )
                return
            
            context.user_data['wish_link'] = text
            context.user_data['wish_stage'] = 'photo'
            
            await update.message.reply_text(
                "✅ *Ссылка сохранена!*\n\n"
                "🖼️ **Шаг 5: Фото подарка**\n\n"
                "_Отправьте фото желаемого подарка (обязательно):_\n\n"
                "✨ **Отправьте фото:**",
                parse_mode='Markdown'
            )
        elif update.message.photo:
            await update.message.reply_text(
                "❌ *Пожалуйста, сначала отправьте ссылку!*\n\n"
                "🔗 **Ссылка является обязательным полем.**",
                parse_mode='Markdown'
            )
    
    elif stage == 'photo':
        if update.message.photo:
            photo = update.message.photo[-1]
            photo_file_id = photo.file_id
            
            context.user_data['wish_photo'] = photo_file_id
            
            if update.message.caption:
                if 'wish_description' in context.user_data:
                    context.user_data['wish_description'] += f"\n\nДополнительно: {update.message.caption}"
            
            await finish_wish_creation(update, context)
            
        elif update.message.text:
            await update.message.reply_text(
                "❌ *Пожалуйста, отправьте фото!*\n\n"
                "🖼️ **Фото является обязательным полем.**\n\n"
                "✨ Отправьте изображение желаемого подарка.",
                parse_mode='Markdown'
            )
            
        elif update.message.text and update.message.text.lower() == '/cancel':
            context.user_data.clear()
            await update.message.reply_text(
                "❌ *Создание отменено.*\n\n_Можете начать заново когда захотите!_",
                parse_mode='Markdown'
            )
            await start(update, context)

async def finish_wish_creation(update, context):
    user_id = update.message.from_user.id
    username = update.message.from_user.username or update.message.from_user.first_name
    
    required_fields = ['wish_gender', 'wish_price', 'wish_description', 'wish_link', 'wish_photo']
    if not all([context.user_data.get(field) for field in required_fields]):
        missing = []
        for key in required_fields:
            if key not in context.user_data or not context.user_data[key]:
                missing.append(key)
        
        await update.message.reply_text(
            f"❌ *Недостаточно данных!*\n\n_Обязательные поля:_ {', '.join(missing)}\n\n✨ Начните заново!",
            parse_mode='Markdown'
        )
        context.user_data.clear()
        return
    
    saving_message = await update.message.reply_text(
        "⏳ *Сохраняем ваше желание...*",
        parse_mode='Markdown'
    )
    
    try:
        wish_id = save_wish_to_db(user_id, username, context.user_data)
        
        try:
            await context.bot.delete_message(
                chat_id=update.message.chat_id,
                message_id=saving_message.message_id
            )
        except:
            pass
        
        success_message = (
            f"✅ *СПИСОК ЖЕЛАНИЙ СОЗДАН!* 🎄\n\n"
            f"🎁 *ID вашего списка:* #{wish_id}\n"
            f"👫 *Ваш пол:* {'🎅 Мужской' if context.user_data['wish_gender'] == 'male' else '🤶 Женский'}\n"
            f"💰 *Бюджет:* {context.user_data['wish_price']}р\n"
            f"📝 *Описание:* {context.user_data['wish_description'][:100]}...\n\n"
            f"⏳ *Список отправлен на проверку!*\n\n"
            f"❄️ _Обычно проверка занимает до 24 часов._\n"
            f"✨ _После проверки ваш список появится для других пользователей!_\n\n"
            f"🎅 *Спасибо, что делитесь своими желаниями!*"
        )
        
        await update.message.reply_text(success_message, parse_mode='Markdown')
        
        try:
            moderation_count = check_moderation_queue()
            
            keyboard = [
                [InlineKeyboardButton("🔍 Проверить новые списки", callback_data='check_moderation')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await context.bot.send_message(
                ADMIN_ID,
                f"📥 *НОВЫЙ СПИСОК ЖЕЛАНИЙ!* ✨\n\n"
                f"🎁 *ID списка:* #{wish_id}\n"
                f"👤 *От:* @{username}\n"
                f"📊 *Ждет проверки:* {moderation_count} списков\n\n"
                f"❄️ _Нажмите кнопку ниже чтобы начать проверку:_",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
        except Exception as e:
            logger.error(f"Не удалось уведомить администратора: {e}")
        
        context.user_data.clear()
        
    except Exception as e:
        logger.error(f"🎅 Ошибка при сохранении: {e}")
        await update.message.reply_text(
            f"❌ *Ошибка при сохранении!*\n\n_Ошибка:_ {str(e)[:100]}\n\n✨ Попробуйте еще раз позже!",
            parse_mode='Markdown'
        )
        context.user_data.clear()

@retry_on_network_error
async def show_user_stats(query, context):
    user_id = query.from_user.id
    username = query.from_user.username or query.from_user.first_name
    
    stats = get_user_stats(user_id, username)
    if stats:
        stats_user_id, stats_username, wishes_fulfilled, wishes_received, rating, created_at, updated_at = stats
        
        if rating >= 180:
            trust_level = "🏆 Легенда"
            trust_emoji = "✨✨✨✨✨"
        elif rating >= 150:
            trust_level = "💎 Проверенный"
            trust_emoji = "✨✨✨✨"
        elif rating >= 120:
            trust_level = "👍 Надежный"
            trust_emoji = "✨✨✨"
        elif rating >= 90:
            trust_level = "✅ Активный"
            trust_emoji = "✨✨"
        else:
            trust_level = "🆕 Новый"
            trust_emoji = "✨"
        
        stats_text = (
    f"📊 *ВАША СТАТИСТИКА* 🎄\n\n"
    f"👤 *Пользователь:* @{username}\n\n"
    f"🎁 *Исполнили желаний:* {wishes_fulfilled}\n"
    f"🎁 *Получили подарков:* {wishes_received}\n\n"
)
        
        if wishes_fulfilled >= 10:
            achievement = "🏆 Вы - *Настоящий Санта!*"
        elif wishes_fulfilled >= 5:
            achievement = "🌟 Вы - *Опытный даритель!*"
        elif wishes_fulfilled >= 1:
            achievement = "✨ Вы делаете других счастливее!"
        else:
            achievement = "🎯 Исполните первое желание!"
        
        stats_text += f"{achievement}\n\n"
        
        if wishes_received > wishes_fulfilled:
            advice = "🎅 *Совет:* Попробуйте и сами стать дарителем!"
        elif wishes_fulfilled > wishes_received:
            advice = "❄️ *Спасибо* за вашу щедрость!"
        else:
            advice = "✨ *Баланс* дара и получения идеален!"
        
        stats_text += f"{advice}\n\n"
        stats_text += f"📅 *Последнее обновление:* {updated_at[:10] if updated_at else 'недавно'}"
        
        keyboard = [[InlineKeyboardButton("↩️ Главное меню", callback_data='back_to_menu')]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await safe_edit_message(query, stats_text, reply_markup)

@retry_on_network_error
async def share_my_wishes(query, context):
    user_id = query.from_user.id
    username = query.from_user.username or query.from_user.first_name
    
    share_code = generate_share_code(user_id)
    share_command = f"/viewlist {share_code}"
    
    share_text = (
        f"🔗 *ПОДЕЛИТЬСЯ СПИСКОМ ЖЕЛАНИЙ* ✨\n\n"
        f"_Отправьте эту команду друзьям:_\n\n"
        f"`{share_command}`\n\n"
        f"🎄 **Что произойдет:**\n"
        f"1. Друг использует команду\n"
        f"2. Увидит ваш список желаний\n"
        f"3. Сможет выбрать подарок прямо из списка!\n\n"
        f"❄️ _Идеально для друзей и семьи!_"
    )
    
    keyboard = [[InlineKeyboardButton("↩️ Главное меню", callback_data='back_to_menu')]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await safe_edit_message(query, share_text, reply_markup)

@retry_on_network_error
async def check_moderation(query, context):
    if query.from_user.id != ADMIN_ID:
        await query.answer("Эта функция доступна только администратору!", show_alert=True)
        return
    
    wish = get_next_moderation_wish()
    
    if not wish:
        text = "✅ *Все списки проверены!* ✨\n\n_Новых списков на проверке нет._ 🎄"
        await safe_edit_message(query, text)
        return
    
    (wish_id, user_id, username, gender, price_range, image_url, link, 
     description, is_active, is_moderated, executor_id, is_confirmed, created_at) = wish
    
    moderation_text = (
        f"🔍 *СПИСОК НА ПРОВЕРКЕ* 🎅\n\n"
        f"🎁 *ID списка:* #{wish_id}\n"
        f"👤 *Автор:* @{username}\n"
        f"👫 *Пол:* {'🎅 Мужской' if gender == 'male' else '🤶 Женский'}\n"
        f"💰 *Бюджет:* {price_range}р\n"
        f"📝 *Описание:* {description}\n"
    )
    
    if link:
        moderation_text += f"🔗 *Ссылка:* {link}\n\n"
    else:
        moderation_text += "\n"
    
    moderation_text += "❄️ *Проверьте этот список:*"
    
    keyboard = [
        [
            InlineKeyboardButton("✅ Одобрить", callback_data=f'moderate_approve_{wish_id}'),
            InlineKeyboardButton("❌ Отклонить", callback_data=f'moderate_reject_{wish_id}')
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    try:
        if image_url:
            await query.message.reply_photo(
                photo=image_url,
                caption=moderation_text,
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            try:
                await query.delete_message()
            except:
                pass
        else:
            await safe_edit_message(query, moderation_text, reply_markup)
    except Exception as e:
        logger.error(f"Error in check_moderation: {e}")
        await safe_edit_message(query, moderation_text, reply_markup)

@retry_on_network_error
async def handle_moderation(query, context, data):
    if query.from_user.id != ADMIN_ID:
        await query.answer("Эта функция доступна только администратору!", show_alert=True)
        return
    
    try:
        parts = data.split('_')
        action = parts[1]
        wish_id = int(parts[2])
    except:
        text = "❌ *Неверные данные модерации*"
        await safe_edit_message(query, text)
        return
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM santa_wishes WHERE id = ?', (wish_id,))
        wish = cursor.fetchone()
        
        if not wish:
            text = "❌ *Список не найден*"
            await safe_edit_message(query, text)
            conn.close()
            return
        
        (wish_id, user_id, username, gender, price_range, image_url, link, 
         description, is_active, is_moderated, executor_id, is_confirmed, created_at) = wish
        
        if action == 'approve':
            update_wish_moderation(wish_id, True)
            
            notification_text = (
                f"✅ *ВАШ СПИСОК ОДОБРЕН!* 🎄\n\n"
                f"🎅 _Администратор проверил ваш список._\n\n"
                f"🌠 *Теперь ваш список виден другим:*\n"
                f"• {description}\n"
                f"• {price_range}р\n\n"
                f"❄️ _Желаем, чтобы ваш подарок нашелся быстро!_"
            )
            await safe_send_message(context.bot, user_id, notification_text)
            
            text = f"✅ *Список #{wish_id} от @{username} одобрен!*\n\n_Еще один список добавлен в каталог!_ 🎁"
            
            try:
                await query.delete_message()
            except:
                pass
            
            await query.message.reply_text(text, parse_mode='Markdown')
            
            await asyncio.sleep(0.5)
            await check_moderation(query, context)
            
        elif action == 'reject':
            update_wish_moderation(wish_id, False)
            
            notification_text = (
                f"❌ *ВАШ СПИСОК НЕ ПРОШЕЛ ПРОВЕРКУ* 🎅\n\n"
                f"_Администратор отклонил ваш список._\n\n"
                f"⚠️ *Причина:* нарушение правил сервиса.\n\n"
                f"✨ *Вы можете создать новый список, соблюдая правила.*"
            )
            await safe_send_message(context.bot, user_id, notification_text)
            
            text = f"❌ *Список #{wish_id} от @{username} отклонен!*\n\n_Удален из каталога._ ❄️"
            
            try:
                await query.delete_message()
            except:
                pass
            
            await query.message.reply_text(text, parse_mode='Markdown')
            
            await asyncio.sleep(0.5)
            await check_moderation(query, context)
        
        conn.close()
    except Exception as e:
        logger.error(f"🎅 Ошибка при модерации: {e}")
        text = "❌ *Ошибка при обработке*"
        await safe_edit_message(query, text)

@retry_on_network_error
async def my_wishes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM santa_wishes WHERE user_id = ? AND is_active != 2 ORDER BY created_at DESC', (user_id,))
        wishes = cursor.fetchall()
        conn.close()
    
        if not wishes:
            await update.message.reply_text(
                "📭 *У вас нет списков желаний*\n\n"
                "_Создайте свой первый список желаний!_ ✨\n\n"
                "🎄 Нажмите \"🌟 Создать список желаний\" в главном меню!",
                parse_mode='Markdown'
            )
            return
        
        await update.message.reply_text(
            "📜 *ВАШИ СПИСКИ ЖЕЛАНИЙ* 🎄\n\n_Все ваши созданные списки:_",
            parse_mode='Markdown'
        )
        
        for wish in wishes:
            wish_id, user_id, username, gender, price_range, image_url, link, description, is_active, is_moderated, executor_id, is_confirmed, created_at = wish
            
            if is_active == 0:
                status = "⏳ На проверке"
                status_emoji = "🔍"
            elif is_active == 1 and not executor_id:
                status = "✨ Ищет Санту"
                status_emoji = "🎁"
            elif is_active == 1 and executor_id and not is_confirmed:
                status = "❄️ В процессе"
                status_emoji = "⏳"
            elif is_active == 1 and is_confirmed:
                status = "✅ Исполнено"
                status_emoji = "✅"
            elif is_active == 2:
                status = "❌ Отклонено"
                status_emoji = "🚫"
            else:
                status = "❓ Неизвестно"
                status_emoji = "❓"
            
            message_text = f"{status_emoji} *Список #{wish_id}*\n"
            if description:
                message_text += f"📝 _{description[:50]}..._\n"
            message_text += f"👫 _Пол:_ {'🎅 Мужской' if gender == 'male' else '🤶 Женский'}\n"
            message_text += f"💰 _Бюджет:_ {price_range}р\n"
            message_text += f"🎄 _Статус:_ {status}\n"
            message_text += "_---_"
            
            await update.message.reply_text(message_text, parse_mode='Markdown')
    except Exception as e:
        logger.error(f"🎅 Ошибка при получении желаний: {e}")
        await update.message.reply_text(
            "❌ *Ошибка при загрузке*\n\n_Не удалось загрузить ваши списки._\n\n✨ Попробуйте позже! 🎄",
            parse_mode='Markdown'
        )

@retry_on_network_error
async def cancel_gift(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT w.* FROM santa_wishes w WHERE w.executor_id = ? AND w.is_confirmed = 0', (user_id,))
        executed_wishes = cursor.fetchall()
        
        if not executed_wishes:
            await update.message.reply_text(
                "📭 *У вас нет активных обязательств!*\n\n"
                "_Вы не выбрали ни одного списка для исполнения._\n\n"
                "✨ Найдите список в каталоге и станьте Сантой! 🎁",
                parse_mode='Markdown'
            )
            conn.close()
            return
        
        for wish in executed_wishes:
            wish_id = wish[0]
            cursor.execute('UPDATE santa_wishes SET executor_id = NULL WHERE id = ?', (wish_id,))
        
        conn.commit()
        conn.close()
    
        await update.message.reply_text(
            f"✅ *Отменено {len(executed_wishes)} обязательств!*\n\n"
            f"🎅 _Теперь эти списки снова ищут Санту._\n\n"
            f"❄️ Вы можете выбрать другой список когда захотите!",
            parse_mode='Markdown'
        )
    except Exception as e:
        logger.error(f"🎄 Ошибка при отмене: {e}")
        await update.message.reply_text(
            "❌ *Ошибка при обработке*\n\n_Не удалось отменить обязательства._\n\n✨ Попробуйте позже! 🎅",
            parse_mode='Markdown'
        )

@retry_on_network_error
async def my_santa_chats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    
    try:
        chats = get_user_santa_chats(user_id)
        
        if not chats:
            keyboard = [
                [InlineKeyboardButton("🎁 Найти подарок", callback_data='give_gift')],
                [InlineKeyboardButton("🌟 Создать список", callback_data='create_wish')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await update.message.reply_text(
                "📭 *У вас нет активных чатов Санты.*\n\n"
                "Чат создается автоматически когда:\n"
                "• Вы выбираете чей-то список желаний\n"
                "• Кто-то выбирает ваш список\n\n"
                "✨ Создайте список или найдите подарок!",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
            return
        
        await update.message.reply_text(
            f"🎅 *ВАШИ АКТИВНЫЕ ЧАТЫ САНТЫ* ({len(chats)})\n\n",
            parse_mode='Markdown'
        )
        
        for chat in chats:
            if user_id == chat['user1_id']:
                user_role = "🎅 Санта"
                partner_role = "🎁 Получатель"
                partner_id = chat['user2_id']
            else:
                user_role = "🎁 Получатель"
                partner_role = "🎅 Санта"
                partner_id = chat['user1_id']
            
            chat_info = (
                f"*{user_role}*\n"
                f"👤 {partner_role}\n"
                f"📝 Описание: {chat['description'][:50] if chat['description'] else 'Без описания'}...\n"
                f"🔑 Код чата (12 символов): `{chat['chat_secret_code']}`\n"
                f"📅 Создан: {chat['created_at'][:10] if chat['created_at'] else 'Недавно'}\n"
                f"💬 Команда для входа: `/santachat {chat['chat_secret_code']}`\n"
            )
            
            await update.message.reply_text(chat_info, parse_mode='Markdown')
            
    except Exception as e:
        logger.error(f"🎅 Ошибка при получении чатов: {e}")
        await update.message.reply_text(
            "❌ *Ошибка при загрузке чатов*\n\nПопробуйте позже!",
            parse_mode='Markdown'
        )

@retry_on_network_error
async def my_santa_chats_command_from_query(query, context):
    user_id = query.from_user.id
    
    try:
        chats = get_user_santa_chats(user_id)
        
        if not chats:
            keyboard = [
                [InlineKeyboardButton("🎁 Найти подарок", callback_data='give_gift')],
                [InlineKeyboardButton("🌟 Создать список", callback_data='create_wish')],
                [InlineKeyboardButton("↩️ Назад", callback_data='back_to_menu')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await safe_edit_message(query, 
                "📭 *У вас нет активных чатов Санты.*\n\n"
                "Чат создается автоматически когда вы выбираете подарок или кто-то выбирает ваш список.",
                reply_markup
            )
            return
        
        text = f"🎅 *ВАШИ ЧАТЫ САНТЫ* ({len(chats)})\n\n"
        keyboard = []
        
        for chat in chats:
            secret_code = chat['chat_secret_code']
            description = chat['description'] if chat['description'] else "Без описания"
            
            short_desc = description[:30] + "..." if len(description) > 30 else description
            text += f"• {short_desc}\n"
            
            keyboard.append([
                InlineKeyboardButton(f"💬 Чат {secret_code[:6]}...", 
                                   callback_data=f'open_santa_chat_{secret_code}')
            ])
        
        keyboard.append([InlineKeyboardButton("↩️ Назад", callback_data='back_to_menu')])
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await safe_edit_message(query, text, reply_markup)
            
    except Exception as e:
        logger.error(f"🎅 Ошибка: {e}")
        await safe_edit_message(query, "❌ Ошибка загрузки чатов.")

@retry_on_network_error
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = """
🎅 *ТАЙНЫЙ САНТА - ПОМОЩЬ* 🎄

_Сервис обмена подарками перед Новым Годом с анонимными чатами!_

❄️ **Новая функция: Анонимные чаты Санты**
• После выбора подарка создается секретный чат (12-символьный код)
• Общайтесь анонимно для координации доставки
• Чаты сохраняются в истории

❄️ **Основные команды:**

/start - Главное меню
/my_wishes - Мои списки желаний  
/my_santa_chats - Мои чаты Санты
/santachat КОД - Войти в чат по 12-символьному коду
/cancel_gift - Отменить выбранный подарок
/stats - Моя статистика
/share - Получить ссылку на мой список
/help - Эта справка

🎁 **Как стать Сантой с анонимным чатом:**
1. Нажмите "🎁 Найти подарок для кого-то"
2. Выберите пол и бюджет
3. Найдите список желаний
4. Нажмите "✅ Хочу подарить!"
5. Получите секретный 12-символьный код чата
6. Перейдите в бота анонимного чата (@ProAnonkaChatbot)
7. Используйте `/start santa_КОД` для входа
8. Обсуждайте доставку анонимно!

🌟 **Как создать список желаний:**
1. Нажмите "🌟 Создать список желаний"
2. Выберите ваш пол
3. Укажите бюджет подарка
4. Опишите что хотите получить
5. Добавьте ссылку (обязательно)
6. Добавьте фото (обязательно)
7. Ждите проверки (до 24 часов)

✅ **Проверка списков:**
• Все списки проверяет администратор
• Проверка занимает до 24 часов
• Нарушители правил блокируются

💬 **Анонимные чаты:**
• Полная анонимность
• Сохранение истории сообщений
• Доступны обоим участникам
• Закрываются после подтверждения получения

🎄 **Советы:**
• Будьте вежливы в чатах
• Не раскрывайте личную информацию
• Указывайте реальные желания
• Соблюдайте бюджет
• Подтверждайте получение подарков

✨ _Пусть Новый Год принесет радость!_
❄️ _Дарите и получайте подарки с удовольствием!_
    """
    await update.message.reply_text(help_text, parse_mode='Markdown')

@retry_on_network_error
async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    username = update.message.from_user.username or update.message.from_user.first_name
    
    stats = get_user_stats(user_id, username)
    if stats:
        stats_user_id, stats_username, wishes_fulfilled, wishes_received, rating, created_at, updated_at = stats
        
        if rating >= 180:
            trust_level = "🏆 Легенда"
            trust_emoji = "✨✨✨✨✨"
        elif rating >= 150:
            trust_level = "💎 Проверенный"
            trust_emoji = "✨✨✨✨"
        elif rating >= 120:
            trust_level = "👍 Надежный"
            trust_emoji = "✨✨✨"
        elif rating >= 90:
            trust_level = "✅ Активный"
            trust_emoji = "✨✨"
        else:
            trust_level = "🆕 Новый"
            trust_emoji = "✨"
        
        chats = get_user_santa_chats(user_id)
        active_chats = len([chat for chat in chats if chat['is_active']])
        
        stats_text = (
            f"📊 *СТАТИСТИКА @{username}* 🎄\n\n"
            f"{trust_emoji} *Уровень:* {trust_level}\n"
            f"⭐ *Рейтинг:* {rating} из 200\n"
            f"🎁 *Исполнили желаний:* {wishes_fulfilled}\n"
            f"🎁 *Получили подарков:* {wishes_received}\n"
            f"💬 *Активных чатов:* {active_chats}\n\n"
        )
        
        if wishes_fulfilled > wishes_received:
            balance = f"✨ Вы подарили больше чем получили - мир стал лучше! ❄️"
        elif wishes_received > wishes_fulfilled:
            balance = f"🎅 Попробуйте стать дарителем - это приятно! ✨"
        else:
            balance = f"🌟 Идеальный баланс дара и получения! 🎄"
        
        stats_text += f"{balance}"
        
        await update.message.reply_text(stats_text, parse_mode='Markdown')

@retry_on_network_error
async def share_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    username = update.message.from_user.username or update.message.from_user.first_name
    
    share_code = generate_share_code(user_id)
    share_command = f"/viewlist {share_code}"
    
    share_text = (
        f"🔗 *ССЫЛКА НА ВАШ СПИСОК* ✨\n\n"
        f"_Отправьте эту команду друзьям:_\n\n"
        f"`{share_command}`\n\n"
        f"🎄 *Что это даст:*\n"
        f"• Друг увидит ваши желания\n"
        f"• Сможет выбрать подарок\n"
        f"• Станет вашим Сантой!\n"
        f"• Создастся анонимный чат для общения\n\n"
        f"❄️ _Просто и удобно!_"
    )
    
    await update.message.reply_text(share_text, parse_mode='Markdown')

@retry_on_network_error
async def view_wishes_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "🎅 *Используйте команду с кодом:*\n\n`/viewlist КОД_ДРУГА`\n\n❄️ _Попросите друга поделиться с вами его кодом!_ ✨",
            parse_mode='Markdown'
        )
        return
    
    share_code = context.args[0]
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT user_id FROM santa_share_links WHERE share_code = ?', (share_code,))
        result = cursor.fetchone()
        
        if not result:
            await update.message.reply_text(
                "❌ *Код не найден!*\n\n_Проверьте правильность кода или попросите новый._\n\n✨ Возможно, код еще не активирован!",
                parse_mode='Markdown'
            )
            conn.close()
            return
        
        target_user_id = result[0]
        
        cursor.execute('SELECT username FROM santa_user_stats WHERE user_id = ?', (target_user_id,))
        target_user = cursor.fetchone()
        
        if not target_user:
            await update.message.reply_text(
                "🎅 *Пользователь не найден!*\n\n_Возможно, он еще не создал списки._\n\n❄️ Предложите ему присоединиться!",
                parse_mode='Markdown'
            )
            conn.close()
            return
        
        target_username = target_user[0]
        
        cursor.execute('''
            SELECT * FROM santa_wishes 
            WHERE user_id = ? AND is_active = 1 AND is_moderated = 1 
            AND (executor_id IS NULL OR executor_id = ?)
            ORDER BY created_at DESC
        ''', (target_user_id, update.effective_user.id))
        wishes = cursor.fetchall()
        conn.close()
    
        if not wishes:
            await update.message.reply_text(
                f"📭 *@{target_username} пока не создал(а) списки...*\n\n_Но вы все равно можете сделать сюрприз!_ 🎁\n\n✨ Спросите напрямую что ему(ей) подарить!",
                parse_mode='Markdown'
            )
            return
        
        target_stats = get_user_stats(target_user_id)
        if target_stats:
            stats_user_id, stats_username, wishes_fulfilled, wishes_received, rating, created_at, updated_at = target_stats
            
            if rating >= 180:
                trust_level = "🏆 Легенда"
                trust_emoji = "✨✨✨✨✨"
            elif rating >= 150:
                trust_level = "💎 Проверенный"
                trust_emoji = "✨✨✨✨"
            elif rating >= 120:
                trust_level = "👍 Надежный"
                trust_emoji = "✨✨✨"
            elif rating >= 90:
                trust_level = "✅ Активный"
                trust_emoji = "✨✨"
            else:
                trust_level = "🆕 Новый"
                trust_emoji = "✨"
            
            intro_text = (
                f"🎁 *СПИСКИ ЖЕЛАНИЙ @{target_username}* ✨\n\n"
                f"📊 *Статистика:*\n"
                f"• 🎁 _Исполнил желаний:_ {wishes_fulfilled}\n"
                f"• 🎁 _Получил подарков:_ {wishes_received}\n"
                f"• {trust_emoji} *{trust_level}*\n\n"
                f"❄️ *Выберите подарок из списка:*\n"
                f"_Станьте Сантой для этого человека!_ 🎄\n\n"
            )
            
            await update.message.reply_text(intro_text, parse_mode='Markdown')
        
        for wish in wishes:
            wish_id, user_id, username, gender, price_range, image_url, link, description, is_active, is_moderated, executor_id, is_confirmed, created_at = wish
            
            is_already_executor = (executor_id == update.effective_user.id)
            
            message_text = f"🎁 *Список #{wish_id}*\n\n"
            if description:
                message_text += f"📝 _Желание:_ {description}\n"
            if link:
                message_text += f"🔗 _Пример:_ {link}\n"
            message_text += f"👫 _Пол:_ {'🎅 Мужской' if gender == 'male' else '🤶 Женский'}\n"
            message_text += f"💰 _Бюджет:_ {price_range}р\n\n"
            
            if is_already_executor:
                message_text += "✅ *Вы уже выбрали этот список!*\n💬 *Анонимный чат создан автоматически!*\n🔑 *12-символьный код чата отправлен вам ранее*"
                keyboard = [[InlineKeyboardButton("💬 Мои чаты", callback_data='my_santa_chats_main')]]
            elif executor_id:
                message_text += "❌ *Уже выбран другим Сантой*"
                keyboard = []
            else:
                message_text += "✨ *Станьте Сантой для этой мечты!*\n💬 *После выбора создастся анонимный чат с 12-символьным кодом*"
                keyboard = [[InlineKeyboardButton("✅ Выбрать этот список", callback_data=f'execute_{wish_id}')]]
            
            reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
            
            try:
                if image_url:
                    await update.message.reply_photo(
                        photo=image_url,
                        caption=message_text,
                        parse_mode='Markdown',
                        reply_markup=reply_markup
                    )
                else:
                    await update.message.reply_text(message_text, parse_mode='Markdown', reply_markup=reply_markup)
            except Exception as e:
                logger.error(f"Error in view_wishes: {e}")
                await update.message.reply_text(message_text, parse_mode='Markdown', reply_markup=reply_markup)
    except Exception as e:
        logger.error(f"🎅 Ошибка при просмотре списков: {e}")
        await update.message.reply_text(
            "❌ *Ошибка при загрузке*\n\n_Не удалось загрузить списки._\n\n✨ Попробуйте позже! ❄️",
            parse_mode='Markdown'
        )

@retry_on_network_error
async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.text and update.message.text.startswith('/viewlist'):
        parts = update.message.text.split()
        if len(parts) >= 2:
            context.args = [parts[1]]
            await view_wishes_command(update, context)
        else:
            await update.message.reply_text(
                "❌ *Неверный формат команды!*\n\n_Используйте:_ `/viewlist КОД_ДРУГА`\n\n✨ Попросите друга поделиться кодом! 🎄",
                parse_mode='Markdown'
            )
    else:
        await update.message.reply_text(
            "❌ *Неизвестная команда!*\n\n_Используйте /help для списка команд._\n\n✨ Или начните с /start 🎄",
            parse_mode='Markdown'
        )

@retry_on_network_error
async def broadcast_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        query = update.callback_query
        await query.answer()
        user_id = query.from_user.id
        action = query.data
    elif update.message:
        user_id = update.effective_user.id
        action = None
    else:
        return
    
    if user_id != ADMIN_ID:
        if update.callback_query:
            await query.message.reply_text("❌ Эта функция доступна только администратору!")
        else:
            await update.message.reply_text("❌ Эта функция доступна только администратору!")
        return
    
    if action in ['broadcast_all', 'broadcast_active_30', 'broadcast_active_7', 'broadcast_cancel']:
        await handle_broadcast_audience(update, context, action)
    elif action in ['content_text', 'content_photo', 'content_video']:
        await handle_broadcast_content_type(update, context, action)
    elif action in ['confirm_broadcast', 'cancel_broadcast', 'change_content']:
        await handle_broadcast_confirmation(update, context, action)

async def handle_broadcast_audience(update: Update, context: ContextTypes.DEFAULT_TYPE, action: str):
    if action == "broadcast_cancel":
        if update.callback_query:
            try:
                await update.callback_query.edit_message_text("❌ Рассылка отменена.")
            except:
                await update.callback_query.message.reply_text("❌ Рассылка отменена.")
        return
    
    broadcast_state[update.effective_user.id] = {
        'audience': action,
        'content_type': None,
        'content': None,
        'caption': None
    }
    
    keyboard = [
        [
            InlineKeyboardButton("📝 Текст", callback_data="content_text"),
            InlineKeyboardButton("🖼️ Фото", callback_data="content_photo")
        ],
        [
            InlineKeyboardButton("🎥 Видео", callback_data="content_video"),
            InlineKeyboardButton("❌ Отмена", callback_data="broadcast_cancel")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    message_text = "📝 *Выберите тип сообщения:*\n\n• 📝 Текст - текстовое сообщение\n• 🖼️ Фото - изображение с подписью\n• 🎥 Видео - видео с подписью"
    
    if update.callback_query:
        await safe_edit_message(update.callback_query, message_text, reply_markup)
    else:
        await update.message.reply_text(message_text, reply_markup=reply_markup, parse_mode='Markdown')

async def handle_broadcast_content_type(update: Update, context: ContextTypes.DEFAULT_TYPE, action: str):
    user_id = update.effective_user.id
    
    if user_id not in broadcast_state:
        if update.callback_query:
            await update.callback_query.message.reply_text("❌ Ошибка: данные рассылки не найдены.")
        return
    
    content_type = action.replace('content_', '')
    broadcast_state[user_id]['content_type'] = content_type
    
    instruction_text = ""
    if content_type == 'text':
        instruction_text = (
            "📝 *Введите текст для рассылки:*\n\n"
            "Вы можете использовать Markdown разметку.\n"
            "Отправьте /cancel для отмены."
        )
    elif content_type == 'photo':
        instruction_text = (
            "🖼️ *Отправьте фото для рассылки:*\n\n"
            "Пришлите изображение, которое хотите разослать.\n"
            "После фото можно добавить подпись.\n"
            "Отправьте /cancel для отмены."
        )
    elif content_type == 'video':
        instruction_text = (
            "🎥 *Отправьте видео для рассылки:*\n\n"
            "Пришлите видео, которое хотите разослать.\n"
            "После видео можно добавить подпись.\n"
            "Отправьте /cancel для отмены."
        )
    
    if update.callback_query:
        await safe_edit_message(update.callback_query, instruction_text)
    else:
        await update.message.reply_text(instruction_text, parse_mode='Markdown')

async def process_broadcast_content(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    if user_id not in broadcast_state:
        return False
    
    if user_id != ADMIN_ID:
        del broadcast_state[user_id]
        await update.message.reply_text("❌ Эта функция доступна только администратору!")
        return True
    
    if update.message.text and update.message.text == '/cancel':
        del broadcast_state[user_id]
        await update.message.reply_text("❌ Рассылка отменена.")
        return True
    
    content_type = broadcast_state[user_id]['content_type']
    
    if content_type == 'text':
        if not update.message.text:
            await update.message.reply_text("❌ Пожалуйста, отправьте текстовое сообщение.")
            return True
            
        message_text = update.message.text
        broadcast_state[user_id]['content'] = message_text
        await show_broadcast_preview(update, context)
        return True
        
    elif content_type == 'photo':
        if update.message.photo:
            photo_file = update.message.photo[-1].file_id
            caption = update.message.caption or ""
            
            broadcast_state[user_id]['content'] = photo_file
            broadcast_state[user_id]['caption'] = caption
            await show_broadcast_preview(update, context)
            return True
        else:
            await update.message.reply_text("❌ Пожалуйста, отправьте фото.")
            return True
            
    elif content_type == 'video':
        if update.message.video:
            video_file = update.message.video.file_id
            caption = update.message.caption or ""
            
            broadcast_state[user_id]['content'] = video_file
            broadcast_state[user_id]['caption'] = caption
            await show_broadcast_preview(update, context)
            return True
        else:
            await update.message.reply_text("❌ Пожалуйста, отправьте видео.")
            return True
    
    return False

async def show_broadcast_preview(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    broadcast_data = broadcast_state[user_id]
    
    audience_type = broadcast_data['audience']
    content_type = broadcast_data['content_type']
    
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        if audience_type == "broadcast_all":
            cursor.execute('SELECT user_id FROM santa_user_stats')
            users = [row[0] for row in cursor.fetchall()]
            audience_name = "все пользователи"
        elif audience_type == "broadcast_active_30":
            cursor.execute('SELECT user_id FROM santa_user_stats WHERE updated_at > datetime("now", "-30 days")')
            users = [row[0] for row in cursor.fetchall()]
            audience_name = "активные за 30 дней"
        elif audience_type == "broadcast_active_7":
            cursor.execute('SELECT user_id FROM santa_user_stats WHERE updated_at > datetime("now", "-7 days")')
            users = [row[0] for row in cursor.fetchall()]
            audience_name = "активные за 7 дней"
        else:
            await update.message.reply_text("❌ Неизвестный тип аудитории.")
            del broadcast_state[user_id]
            conn.close()
            return
        
        conn.close()
        
        if not users:
            await update.message.reply_text("❌ Нет пользователей для рассылки.")
            del broadcast_state[user_id]
            return
        
        broadcast_state[user_id]['users'] = users
    
        content_types = {
            'text': '📝 Текст',
            'photo': '🖼️ Фото', 
            'video': '🎥 Видео'
        }
        
        preview_text = (
            f"📢 *ПРЕДПРОСМОТР РАССЫЛКИ:*\n\n"
            f"*Аудитория:* {audience_name}\n"
            f"*Пользователей:* {len(users)}\n"
            f"*Тип сообщения:* {content_types.get(content_type, 'Неизвестно')}\n"
        )
        
        if content_type == 'text':
            preview_text += f"\n*Текст:*\n{broadcast_data['content'][:200]}{'...' if len(broadcast_data['content']) > 200 else ''}"
        elif content_type in ['photo', 'video'] and broadcast_data['caption']:
            preview_text += f"\n*Подпись:*\n{broadcast_data['caption'][:200]}{'...' if len(broadcast_data['caption']) > 200 else ''}"
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Начать рассылку", callback_data="confirm_broadcast"),
                InlineKeyboardButton("🔄 Изменить", callback_data="change_content")
            ],
            [
                InlineKeyboardButton("❌ Отмена", callback_data="cancel_broadcast")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        if content_type == 'text':
            await update.message.reply_text(preview_text, reply_markup=reply_markup, parse_mode='Markdown')
        elif content_type == 'photo':
            caption = f"{preview_text}\n\n*Превью:*"
            await update.message.reply_photo(
                photo=broadcast_data['content'],
                caption=caption,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        elif content_type == 'video':
            caption = f"{preview_text}\n\n*Превью:*"
            await update.message.reply_video(
                video=broadcast_data['content'],
                caption=caption,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
            
    except Exception as e:
        logger.error(f"Ошибка при создании превью рассылки: {e}")
        await update.message.reply_text("❌ Ошибка при создании превью рассылки.")

async def handle_broadcast_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE, action: str):
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    
    if user_id != ADMIN_ID:
        await query.message.reply_text("❌ Эта функция доступна только администратору!")
        return
    
    if user_id not in broadcast_state:
        await query.message.reply_text("❌ Ошибка: данные рассылки не найдены.")
        return
    
    if action == "cancel_broadcast":
        del broadcast_state[user_id]
        try:
            await query.edit_message_text("❌ Рассылка отменена.")
        except:
            await query.message.reply_text("❌ Рассылка отменена.")
        return
    
    if action == "change_content":
        broadcast_state[user_id]['content'] = None
        broadcast_state[user_id]['caption'] = None
        
        keyboard = [
            [
                InlineKeyboardButton("📝 Текст", callback_data="content_text"),
                InlineKeyboardButton("🖼️ Фото", callback_data="content_photo")
            ],
            [
                InlineKeyboardButton("🎥 Видео", callback_data="content_video"),
                InlineKeyboardButton("❌ Отмена", callback_data="broadcast_cancel")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        message_text = "📝 *Выберите тип сообщения:*\n\n• 📝 Текст - текстовое сообщение\n• 🖼️ Фото - изображение с подписью\n• 🎥 Видео - видео с подписью"
        
        await safe_edit_message(query, message_text, reply_markup)
        return
    
    if action == "confirm_broadcast":
        broadcast_data = broadcast_state[user_id]
        users = broadcast_data['users']
        
        try:
            await safe_edit_message(query, f"🔄 Начинаем рассылку для {len(users)} пользователей...")
        except:
            pass
        
        asyncio.create_task(send_broadcast_improved(context.bot, user_id, users, broadcast_data))
        
        del broadcast_state[user_id]

async def send_broadcast_improved(bot, admin_id: int, users: list, broadcast_data: dict):
    success_count = 0
    fail_count = 0
    total = len(users)
    
    progress_message = await bot.send_message(
        admin_id, 
        f"📤 *Начинаем рассылку...*\n\n"
        f"👥 Всего пользователей: {total}\n"
        f"✅ Успешно: 0\n"
        f"❌ Ошибок: 0\n"
        f"⏳ Прогресс: 0%",
        parse_mode='Markdown'
    )
    
    content_type = broadcast_data['content_type']
    content = broadcast_data['content']
    caption = broadcast_data.get('caption')
    
    BATCH_SIZE = 10
    DELAY_BETWEEN_BATCHES = 1.0
    DELAY_BETWEEN_MESSAGES = 0.1
    
    for i, user_id in enumerate(users, 1):
        try:
            if content_type == 'text':
                await bot.send_message(
                    chat_id=user_id, 
                    text=content, 
                    parse_mode='Markdown',
                    disable_web_page_preview=True
                )
            elif content_type == 'photo':
                await bot.send_photo(
                    chat_id=user_id, 
                    photo=content, 
                    caption=caption, 
                    parse_mode='Markdown'
                )
            elif content_type == 'video':
                await bot.send_video(
                    chat_id=user_id, 
                    video=content, 
                    caption=caption, 
                    parse_mode='Markdown'
                )
            
            success_count += 1
            
            if i % BATCH_SIZE == 0 or i == total:
                progress_percent = (i / total) * 100
                try:
                    await bot.edit_message_text(
                        chat_id=admin_id,
                        message_id=progress_message.message_id,
                        text=f"📤 *Рассылка в процессе...*\n\n"
                             f"👥 Всего пользователей: {total}\n"
                             f"✅ Успешно: {success_count}\n"
                             f"❌ Ошибок: {fail_count}\n"
                             f"⏳ Прогресс: {progress_percent:.1f}%",
                        parse_mode='Markdown'
                    )
                except Exception as e:
                    logger.error(f"Не удалось обновить прогресс: {e}")
            
            if i % BATCH_SIZE == 0:
                await asyncio.sleep(DELAY_BETWEEN_BATCHES)
            else:
                await asyncio.sleep(DELAY_BETWEEN_MESSAGES)
            
        except Forbidden as e:
            fail_count += 1
            logger.info(f"Пользователь {user_id} заблокировал бота или не начал диалог")
            
        except RetryAfter as e:
            wait_time = e.retry_after
            logger.warning(f"Превышен лимит, ждем {wait_time} секунд")
            
            try:
                await bot.edit_message_text(
                    chat_id=admin_id,
                    message_id=progress_message.message_id,
                    text=f"⚠️ *Превышен лимит отправки!*\n\n"
                         f"⏳ Ждем {wait_time} секунд...\n\n"
                         f"👥 Всего пользователей: {total}\n"
                         f"✅ Успешно: {success_count}\n"
                         f"❌ Ошибок: {fail_count}\n"
                         f"⏳ Прогресс: {(i/total)*100:.1f}%",
                    parse_mode='Markdown'
                )
            except:
                pass
            
            await asyncio.sleep(wait_time)
            
            try:
                if content_type == 'text':
                    await bot.send_message(user_id, content, parse_mode='Markdown', disable_web_page_preview=True)
                elif content_type == 'photo':
                    await bot.send_photo(user_id, photo=content, caption=caption, parse_mode='Markdown')
                elif content_type == 'video':
                    await bot.send_video(user_id, video=content, caption=caption, parse_mode='Markdown')
                
                success_count += 1
                fail_count -= 1
                
            except Exception as retry_e:
                logger.error(f"Ошибка при повторной отправке пользователю {user_id}: {retry_e}")
                fail_count += 1
                
        except BadRequest as e:
            fail_count += 1
            logger.warning(f"BadRequest для пользователя {user_id}: {e}")
            
        except Exception as e:
            fail_count += 1
            logger.error(f"Ошибка отправки пользователю {user_id}: {e}")
            
            if isinstance(e, NetworkError):
                await asyncio.sleep(2.0)
    
    success_percent = (success_count / total) * 100 if total > 0 else 0
    
    report_text = (
        f"✅ *РАССЫЛКА ЗАВЕРШЕНА!* 🎉\n\n"
        f"📊 *Итоговая статистика:*\n\n"
        f"👥 *Всего пользователей:* {total}\n"
        f"✅ *Успешно отправлено:* {success_count}\n"
        f"❌ *Ошибок отправки:* {fail_count}\n"
        f"📈 *Процент успеха:* {success_percent:.1f}%\n\n"
    )
    
    if fail_count > 0:
        report_text += f"⚠️ *Примечание:* Некоторые пользователи могли заблокировать бота или не начали с ним диалог.\n\n"
    
    report_text += f"🎄 *Рассылку можно запустить снова в любое время!*"
    
    await bot.send_message(admin_id, report_text, parse_mode='Markdown')
    
    try:
        await bot.delete_message(admin_id, progress_message.message_id)
    except:
        pass

@retry_on_network_error
async def set_commands(application: Application):
    commands = [
        ("start", "✨ Главное меню"),
        ("my_wishes", "📜 Мои списки желаний"),
        ("my_santa_chats", "💬 Мои чаты Санты"),
        ("stats", "📊 Моя статистика"),
        ("share", "🔗 Получить ссылку на мой список"),
        ("cancel_gift", "❌ Отменить выбранный подарок"),
        ("help", "❓ Помощь по командам"),
        ("broadcast", "📢 Рассылка (админ)"),
    ]
    await application.bot.set_my_commands(commands)

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    error = context.error
    
    if isinstance(error, NetworkError) or "Timed out" in str(error) or "ConnectTimeout" in str(error):
        logger.warning(f"❄️ Network error (ignored): {error}")
        return
    
    if isinstance(error, BadRequest) and ("Message is not modified" in str(error) or "Message text is empty" in str(error) or "There is no text in the message to edit" in str(error)):
        logger.debug(f"✨ Ignoring message edit error: {error}")
        return
    
    logger.error(f"🎅 Exception while handling an update: {error}", exc_info=True)

def main():
    # Инициализация базы данных
    init_db()
    
    # Включаем WAL режим
    enable_wal_mode()
    
    TOKEN = os.getenv('TELEGRAM_TOKEN', '8577967089:AAF3AGib8ENdd3MDSwC_NqwcbuQyzguY7Ss')
    
    if not TOKEN:
        logger.error("❌ Токен бота не найден!")
        return
    
    # ... остальной код
    
    application = Application.builder().token(TOKEN).connection_pool_size(8).read_timeout(30).write_timeout(30).connect_timeout(30).build()
    
    application.post_init = set_commands
    application.add_error_handler(error_handler)
    
    # Регистрация обработчиков
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("my_wishes", my_wishes))
    application.add_handler(CommandHandler("my_santa_chats", my_santa_chats_command))
    application.add_handler(CommandHandler("cancel_gift", cancel_gift))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("share", share_command))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("broadcast", broadcast_command))
    
    # Обработчики кнопок
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_handler(CallbackQueryHandler(handle_moderation, pattern='^moderate_'))
    application.add_handler(CallbackQueryHandler(handle_confirmation, pattern='^(confirm|reject)_'))
    application.add_handler(CallbackQueryHandler(handle_report_reason, pattern='^(report_reason_|cancel_report)'))
    
    # Обработчик сообщений
    application.add_handler(MessageHandler(
        filters.TEXT | filters.PHOTO | filters.VIDEO,
        handle_all_messages
    ))
    
    application.add_handler(MessageHandler(filters.COMMAND, unknown_command))
    
    print("=" * 50)
    print("🎅✨ ТАЙНЫЙ САНТА ЗАПУЩЕН! 🎄")
    print("=" * 50)
    print(f"🔮 Токен: {TOKEN}")
    print(f"💬 Интеграция с ботом: @{ANON_CHAT_BOT_USERNAME}")
    print("✅ Все функции доступны!")
    print("🎁 Кнопка 'Хочу подарить' работает!")
    print("=" * 50)
    print("❄️  Пусть Новый Год принесет радость! ✨")
    print("=" * 50)
    
    try:
        application.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True,
            pool_timeout=30
        )
    except KeyboardInterrupt:
        print("\n🛑 Бот остановлен")
    except Exception as e:
        logger.error(f"🎅 Fatal error: {e}")

if __name__ == '__main__':
    main()