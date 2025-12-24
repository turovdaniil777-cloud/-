import os
import logging
import asyncio
from typing import Dict, Optional, List
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, 
    CallbackQueryHandler, ContextTypes, filters
)

from config import Config
from database import get_shared_database

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
    handlers=[
        logging.FileHandler('bot.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

class AnonChatBot:
    def __init__(self, config: Config):
        self.config = config
        self.db = get_shared_database()  # Используем общую БД
        self.application = Application.builder().token(config.TELEGRAM_TOKEN).build()
        self.user_states = {}
        self.waiting_users = {}
        self.search_lock = asyncio.Lock()
        self.waiting_messages = {}
        self.santa_chats = {}
        
        self.setup_handlers()
    
    def setup_handlers(self):
        self.application.add_handler(CommandHandler("start", self.start_command))
        self.application.add_handler(CommandHandler("stop", self.stop_command))
        self.application.add_handler(CommandHandler("next", self.next_command))
        self.application.add_handler(CommandHandler("help", self.help_command))
        self.application.add_handler(CommandHandler("report", self.report_command))
        self.application.add_handler(CommandHandler("stats", self.stats_command))
        self.application.add_handler(CommandHandler("feedback", self.feedback_command))
        self.application.add_handler(CommandHandler("channel", self.channel_command))
        
        self.application.add_handler(CommandHandler("santachat", self.santa_chat_command))
        self.application.add_handler(CommandHandler("my_santa_chats", self.my_santa_chats_command))
        self.application.add_handler(CommandHandler("close_santa_chat", self.close_santa_chat_command))
        
        self.application.add_handler(CallbackQueryHandler(self.gender_handler, pattern="^gender_"))
        self.application.add_handler(CallbackQueryHandler(self.search_gender_handler, pattern="^search_"))
        self.application.add_handler(CallbackQueryHandler(self.settings_handler, pattern="^(start_search|change_settings|my_santa_chats|help_main|back_to_menu)$"))
        
        self.application.add_handler(CallbackQueryHandler(self.santa_chat_buttons, pattern="^(open_santa_chat_|close_santa_chat_|back_to_santa_chats)$"))
        
        self.application.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND, 
            self.message_handler
        ))
        
        self.application.add_error_handler(self.error_handler)
    
    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        user_id = user.id
        
        logger.info(f"User {user_id} started the bot")
        
        self.db.add_user(
            user_id=user_id,
            username=user.username,
            first_name=user.first_name,
            last_name=user.last_name or ""
        )
        
        if context.args and len(context.args) > 0:
            arg = context.args[0]
            if arg.startswith('santa_'):
                secret_code = arg.replace('santa_', '')
                await self.join_santa_chat(update, user_id, secret_code)
                return
        
        santa_chats = self.db.get_user_santa_chats(user_id)
        has_santa_chats = len(santa_chats) > 0
        
        keyboard = [
            [InlineKeyboardButton("💬 Начать анонимный чат", callback_data="start_search")]
        ]
        
        if has_santa_chats:
            keyboard.append([InlineKeyboardButton("🎅 Мои чаты Санты", callback_data="my_santa_chats")])
        
        keyboard.append([InlineKeyboardButton("❓ Помощь", callback_data="help_main")])
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        welcome_text = (
            "🎄 *Добро пожаловать в Анонимный Чат + Тайный Санта!*\n\n"
            "✨ *Доступные функции:*\n"
            "• 💬 Анонимный чат с случайными людьми\n"
            "• 🎅 Секретные чаты для координации подарков\n"
            "• 📊 Статистика вашей активности\n\n"
            f"{'🎁 У вас есть активные чаты Санты!' if has_santa_chats else ''}"
        )
        
        if update.message:
            await update.message.reply_text(
                welcome_text,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        else:
            query = update.callback_query
            await query.answer()
            await query.edit_message_text(
                welcome_text,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
    
    async def santa_chat_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        
        if not context.args:
            await update.message.reply_text(
                "❌ *Используйте команду с кодом чата:*\n\n"
                "`/santachat КОД_ЧАТА`\n\n"
                "✨ Код чата вы получаете от бота Тайного Санты.",
                parse_mode='Markdown'
            )
            return
        
        secret_code = context.args[0]
        await self.join_santa_chat(update, user_id, secret_code)
    
    async def join_santa_chat(self, update: Update, user_id: int, secret_code: str):
        try:
            chat_data = self.db.get_santa_chat(secret_code)
            
            if not chat_data:
                if hasattr(update, 'message'):
                    await update.message.reply_text(
                        "❌ *Чат не найден!*\n\n"
                        "Возможно, чат уже закрыт или код неверный.",
                        parse_mode='Markdown'
                    )
                else:
                    query = update.callback_query
                    await query.edit_message_text(
                        "❌ *Чат не найден или уже закрыт!*",
                        parse_mode='Markdown'
                    )
                return
            
            if not chat_data.get('is_active', True):
                if hasattr(update, 'message'):
                    await update.message.reply_text(
                        "❌ *Чат закрыт!*\n\n"
                        "Этот чат был закрыт.",
                        parse_mode='Markdown'
                    )
                else:
                    query = update.callback_query
                    await query.edit_message_text(
                        "❌ *Чат закрыт!*",
                        parse_mode='Markdown'
                    )
                return
            
            if user_id not in [chat_data['user1_id'], chat_data['user2_id']]:
                if hasattr(update, 'message'):
                    await update.message.reply_text(
                        "❌ *У вас нет доступа к этому чату!*\n\n"
                        "Этот чат предназначен только для Санты и получателя.",
                        parse_mode='Markdown'
                    )
                else:
                    query = update.callback_query
                    await query.edit_message_text(
                        "❌ *У вас нет доступа к этому чату!*",
                        parse_mode='Markdown'
                    )
                return
            
            partner_id = chat_data['user2_id'] if user_id == chat_data['user1_id'] else chat_data['user1_id']
            
            self.santa_chats[secret_code] = (user_id, partner_id)
            self.user_states[user_id] = 'santa_chatting'
            
            self.db.update_user_last_active(user_id)
            
            welcome_text = (
                f"✨ *СЕКРЕТНЫЙ ЧАТ ТАЙНОГО САНТЫ*\n\n"
                f"🔑 *Код чата:* `{secret_code}`\n\n"
                f"💬 *Теперь вы можете общаться анонимно!*\n\n"
                f"❌ `/close_santa_chat` - закрыть этот чат"
            )
            
            if hasattr(update, 'message'):
                await update.message.reply_text(welcome_text, parse_mode='Markdown')
            else:
                query = update.callback_query
                await query.edit_message_text(welcome_text, parse_mode='Markdown')
            
            try:
                await self.application.bot.send_message(
                    partner_id,
                    f"🎄 *Собеседник из чата Санты в сети!*\n\n"
                    f"Код чата: `{secret_code}`\n"
                    f"Используйте `/santachat {secret_code}` для входа.",
                    parse_mode='Markdown'
                )
            except Exception as e:
                logger.debug(f"Не удалось уведомить собеседника: {e}")
                
        except Exception as e:
            logger.error(f"Ошибка при присоединении к чату Санты: {e}")
            if hasattr(update, 'message'):
                await update.message.reply_text(
                    "❌ *Ошибка при подключении к чату!*\n\n"
                    "Попробуйте позже или обратитесь в поддержку.",
                    parse_mode='Markdown'
                )
            else:
                query = update.callback_query
                await query.edit_message_text(
                    "❌ *Ошибка при подключении!*",
                    parse_mode='Markdown'
                )
    
    async def my_santa_chats_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        
        try:
            chats = self.db.get_user_santa_chats(user_id)
            
            if not chats:
                keyboard = [[InlineKeyboardButton("💬 Начать анонимный чат", callback_data="start_search")]]
                reply_markup = InlineKeyboardMarkup(keyboard)
                
                await update.message.reply_text(
                    "📭 *У вас пока нет активных чатов Санты.*\n\n"
                    "Чат Санты создается автоматически когда:\n"
                    "• Вы выбираете чей-то список желаний\n"
                    "• Кто-то выбирает ваш список\n\n"
                    "💬 А пока можете начать обычный анонимный чат!",
                    reply_markup=reply_markup,
                    parse_mode='Markdown'
                )
                return
            
            await update.message.reply_text(
                f"📋 *ВАШИ ЧАТЫ САНТЫ* ({len(chats)})\n\n"
                "Выберите чат для общения:",
                parse_mode='Markdown'
            )
            
            for chat in chats:
                chat_secret_code = chat['chat_secret_code']
                
                partner_id = chat['user2_id'] if user_id == chat['user1_id'] else chat['user1_id']
                partner_data = self.db.get_user_data(partner_id)
                partner_name = partner_data['username'] if partner_data and partner_data.get('username') else "Аноним"
                
                chat_info = (
                    f"👤 Собеседник: {partner_name}\n"
                    f"🆔 Код: `{chat_secret_code}`\n"
                    f"📝 Описание: {chat['wish_description'][:50] if chat['wish_description'] else 'Без описания'}...\n"
                    f"📅 Создан: {chat['created_at'][:10] if chat['created_at'] else 'Неизвестно'}\n"
                    f"💬 Для входа: `/santachat {chat_secret_code}`\n"
                )
                
                keyboard = [[
                    InlineKeyboardButton("💬 Открыть чат", callback_data=f"open_santa_chat_{chat_secret_code}"),
                    InlineKeyboardButton("❌ Закрыть", callback_data=f"close_santa_chat_{chat_secret_code}")
                ]]
                reply_markup = InlineKeyboardMarkup(keyboard)
                
                await update.message.reply_text(chat_info, reply_markup=reply_markup, parse_mode='Markdown')
            
        except Exception as e:
            logger.error(f"Ошибка при получении чатов Санты: {e}")
            await update.message.reply_text(
                "❌ *Ошибка при загрузке чатов!*\n\n"
                "Попробуйте позже.",
                parse_mode='Markdown'
            )
    
    async def join_santa_chat_from_query(self, query, user_id: int, secret_code: str):
        try:
            chat_data = self.db.get_santa_chat(secret_code)
            
            if not chat_data:
                await query.edit_message_text(
                    "❌ *Чат не найден!*",
                    parse_mode='Markdown'
                )
                return
            
            if not chat_data.get('is_active', True):
                await query.edit_message_text(
                    "❌ *Чат закрыт!*",
                    parse_mode='Markdown'
                )
                return
            
            if user_id not in [chat_data['user1_id'], chat_data['user2_id']]:
                await query.edit_message_text(
                    "❌ *Нет доступа к этому чату!*",
                    parse_mode='Markdown'
                )
                return
            
            partner_id = chat_data['user2_id'] if user_id == chat_data['user1_id'] else chat_data['user1_id']
            
            self.santa_chats[secret_code] = (user_id, partner_id)
            self.user_states[user_id] = 'santa_chatting'
            
            welcome_text = (
                f"✨ *СЕКРЕТНЫЙ ЧАТ ТАЙНОГО САНТЫ*\n\n"
                f"🔑 *Код чата:* `{secret_code}`\n\n"
                f"💬 *Теперь вы можете общаться анонимно!*\n\n"
                f"❌ Используйте `/close_santa_chat` для выхода"
            )
            
            await query.edit_message_text(welcome_text, parse_mode='Markdown')
            
        except Exception as e:
            logger.error(f"Ошибка при входе в чат Санты: {e}")
            await query.edit_message_text(
                "❌ *Ошибка при подключении!*",
                parse_mode='Markdown'
            )
    
    async def close_santa_chat_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        
        secret_code = None
        for code, (user1, user2) in self.santa_chats.items():
            if user1 == user_id or user2 == user_id:
                secret_code = code
                break
        
        if not secret_code:
            await update.message.reply_text(
                "❌ *У вас нет активных чатов Санты!*",
                parse_mode='Markdown'
            )
            return
        
        await self.close_santa_chat(user_id, secret_code, update.message)
    
    async def close_santa_chat_from_query(self, query, user_id: int, secret_code: str):
        await self.close_santa_chat(user_id, secret_code, query.message)
        await query.answer("Чат закрыт!")
    
    async def close_santa_chat(self, user_id: int, secret_code: str, message):
        try:
            self.db.update_santa_chat_status(secret_code, False)
            
            if secret_code in self.santa_chats:
                del self.santa_chats[secret_code]
            
            if user_id in self.user_states and self.user_states[user_id] == 'santa_chatting':
                del self.user_states[user_id]
            
            await message.reply_text(
                "✅ *Чат Санты закрыт!*\n\n"
                "Все сообщения сохранены. Вы можете просмотреть "
                "историю чата в разделе '/my_santa_chats'.",
                parse_mode='Markdown'
            )
            
        except Exception as e:
            logger.error(f"Ошибка при закрытии чата Санты: {e}")
            await message.reply_text(
                "❌ *Ошибка при закрытии чата!*",
                parse_mode='Markdown'
            )
    
    async def santa_chat_buttons(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        action = query.data
        
        if action.startswith("open_santa_chat_"):
            secret_code = action.replace("open_santa_chat_", "")
            await self.join_santa_chat_from_query(query, user_id, secret_code)
        elif action.startswith("close_santa_chat_"):
            secret_code = action.replace("close_santa_chat_", "")
            await self.close_santa_chat_from_query(query, user_id, secret_code)
        elif action == "back_to_santa_chats":
            await self.my_santa_chats_command_from_query(query)
    
    async def message_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        message_text = update.message.text
        
        if message_text.startswith('/'):
            return
        
        if len(message_text) > self.config.MAX_MESSAGE_LENGTH:
            await update.message.reply_text(f"❌ Сообщение слишком длинное. Максимум {self.config.MAX_MESSAGE_LENGTH} символов.")
            return
        
        user_state = self.user_states.get(user_id)
        
        if user_state == 'santa_chatting':
            await self.handle_santa_chat_message(update, user_id, message_text)
            
        elif user_state == 'chatting':
            await self.handle_regular_chat_message(update, user_id, message_text)
            
        else:
            await update.message.reply_text(
                "❌ *Вы не в чате!*\n\n"
                "Используйте:\n"
                "• `/start` - для обычного анонимного чата\n"
                "• `/my_santa_chats` - для чатов Санты\n"
                "• `/santachat КОД` - для входа в чат по коду",
                parse_mode='Markdown'
            )
    
    async def handle_santa_chat_message(self, update: Update, user_id: int, message: str):
        secret_code = None
        partner_id = None
        
        for code, (user1, user2) in self.santa_chats.items():
            if user1 == user_id:
                secret_code = code
                partner_id = user2
                break
            elif user2 == user_id:
                secret_code = code
                partner_id = user1
                break
        
        if not secret_code or not partner_id:
            await update.message.reply_text(
                "❌ *Чат не найден!*\n\n"
                "Используйте `/my_santa_chats` для восстановления чата.",
                parse_mode='Markdown'
            )
            return
        
        try:
            await self.application.bot.send_message(
                partner_id,
                f"🎄 *Сообщение из чата Санты:*\n\n{message}"
            )
            
            self.db.add_santa_chat_message(secret_code, user_id, message)
            
            self.db.update_message_stats(user_id)
            
        except Exception as e:
            logger.error(f"Ошибка отправки сообщения в чате Санты: {e}")
            await update.message.reply_text(
                "❌ *Не удалось отправить сообщение!*\n"
                "Возможно, собеседник вышел из чата.",
                parse_mode='Markdown'
            )
    
    async def handle_regular_chat_message(self, update: Update, user_id: int, message: str):
        partner_id = self.db.get_chat_partner(user_id)
        
        if partner_id:
            try:
                await self.application.bot.send_message(partner_id, message)
                self.db.update_message_stats(user_id)
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения: {e}")
                await update.message.reply_text("❌ Не удалось отправить сообщение.")
                await self.cleanup_chat(user_id, partner_id)
        else:
            await update.message.reply_text("❌ Собеседник не найден. Используйте /start.")
    
    async def stop_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        
        if self.user_states.get(user_id) == 'santa_chatting':
            await update.message.reply_text(
                "🎅 *Вы в чате Тайного Санты!*\n\n"
                "Для выхода используйте `/close_santa_chat`.",
                parse_mode='Markdown'
            )
            return
        
        async with self.search_lock:
            if user_id in self.user_states:
                del self.user_states[user_id]
            if user_id in self.waiting_users:
                del self.waiting_users[user_id]
            if user_id in self.waiting_messages:
                del self.waiting_messages[user_id]
        
        partner_id = self.db.get_chat_partner(user_id)
        
        if partner_id:
            await self.cleanup_chat(user_id, partner_id)
            await update.message.reply_text(
                self.config.MESSAGES['chat_ended'],
                parse_mode='Markdown'
            )
            
            try:
                await context.bot.send_message(
                    partner_id,
                    self.config.MESSAGES['partner_left']
                )
            except Exception as e:
                logger.error(f"Ошибка уведомления собеседника: {e}")
        else:
            await update.message.reply_text("❌ Вы не в активном чате.")
    
    async def my_santa_chats_command_from_query(self, query):
        user_id = query.from_user.id
        
        try:
            chats = self.db.get_user_santa_chats(user_id)
            
            if not chats:
                keyboard = [
                    [InlineKeyboardButton("💬 Начать анонимный чат", callback_data="start_search")],
                    [InlineKeyboardButton("↩️ Назад", callback_data="back_to_menu")]
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)
                
                await query.edit_message_text(
                    "📭 *Нет активных чатов Санты.*",
                    reply_markup=reply_markup,
                    parse_mode='Markdown'
                )
                return
            
            text = f"📋 *ВАШИ ЧАТЫ САНТЫ* ({len(chats)})\n\nВыберите чат:\n\n"
            
            keyboard = []
            for chat in chats:
                secret_code = chat['chat_secret_code']
                partner_id = chat['user2_id'] if user_id == chat['user1_id'] else chat['user1_id']
                partner_data = self.db.get_user_data(partner_id)
                partner_name = partner_data['username'] if partner_data and partner_data.get('username') else "Аноним"
                
                text += f"• Чат с {partner_name}\n"
                keyboard.append([
                    InlineKeyboardButton(f"💬 Чат {secret_code[:6]}...", 
                                       callback_data=f"open_santa_chat_{secret_code}")
                ])
            
            keyboard.append([InlineKeyboardButton("↩️ Назад", callback_data="back_to_menu")])
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
            
        except Exception as e:
            logger.error(f"Ошибка: {e}")
            await query.edit_message_text("❌ Ошибка загрузки чатов.")
    
    async def help_command_from_query(self, query):
        help_text = (
            "📖 *Помощь по функциям:*\n\n"
            "💬 *Анонимный чат:*\n"
            "• Общение с случайными людьми\n"
            "• Настройка поиска по полу\n"
            "• Полная анонимность\n\n"
            "🎅 *Чат Тайного Санты:*\n"
            "• Секретное общение для координации подарков\n"
            "• Доступен после выбора списка желаний\n"
            "• Сохраняется в истории\n\n"
            "📋 *Основные команды:*\n"
            "• /start - главное меню\n"
            "• /my_santa_chats - мои чаты Санты\n"
            "• /santachat КОД - войти в чат по коду\n"
            "• /close_santa_chat - закрыть текущий чат\n"
            "• /stop - завершить обычный чат\n"
            "• /next - найти нового собеседника\n"
            "• /help - эта справка\n\n"
            "✨ *Наслаждайтесь общением!*"
        )
        
        keyboard = [[
            InlineKeyboardButton("💬 Начать чат", callback_data="start_search"),
            InlineKeyboardButton("🎅 Мои чаты", callback_data="my_santa_chats")
        ], [
            InlineKeyboardButton("↩️ Назад", callback_data="back_to_menu")
        ]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await query.edit_message_text(help_text, reply_markup=reply_markup, parse_mode='Markdown')
    
    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        help_text = (
            "📖 *Помощь по командам:*\n\n"
            "*/start* - начать поиск собеседника\n"
            "*/stop* - завершить текущий чат\n" 
            "*/next* - найти следующего собеседника\n"
            "*/stats* - ваша статистика\n"
            "*/report* - пожаловаться на собеседника\n"
            "*/feedback* - сообщить об ошибке бота\n"
            "*/channel* - наш телеграмм канал\n"
            "*/my_santa_chats* - мои чаты Тайного Санты\n"
            "*/santachat КОД* - войти в чат Санты по коду\n"
            "*/close_santa_chat* - закрыть чат Санты\n"
            "*/help* - показать эту справка\n\n"
            "💡 *Советы:*\n"
            "• Не сообщайте личную информацию\n"
            "• Уважайте собеседника\n"
            "• Используйте /stop при дискомфорте\n\n"
            "⚡ *Бот полностью анонимен!*"
        )
        
        await update.message.reply_text(help_text, parse_mode='Markdown')
    
    async def show_gender_selection(self, update: Update):
        keyboard = [
            [
                InlineKeyboardButton("👨 Мужской", callback_data="gender_male"),
                InlineKeyboardButton("👩 Женский", callback_data="gender_female")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await update.message.reply_text(
            "👤 *Выберите ваш пол:*",
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )
    
    async def show_gender_selection_from_query(self, query):
        keyboard = [
            [
                InlineKeyboardButton("👨 Мужской", callback_data="gender_male"),
                InlineKeyboardButton("👩 Женский", callback_data="gender_female")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        try:
            await query.edit_message_text(
                "👤 *Выберите ваш пол:*",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Ошибка редактирования сообщения: {e}")
            await query.message.reply_text(
                "👤 *Выберите ваш пол:*",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
    
    async def gender_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        gender = query.data.split('_')[1]
        
        self.db.update_user_gender(user_id, gender, 'any')
        
        keyboard = [
            [
                InlineKeyboardButton("👨 Мужской", callback_data="search_male"),
                InlineKeyboardButton("👩 Женский", callback_data="search_female")
            ],
            [
                InlineKeyboardButton("👥 Любой пол", callback_data="search_any")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        try:
            await query.edit_message_text(
                "🔍 *Кого вы хотите найти?*\n\nВыберите предпочтительный пол собеседника:",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Ошибка редактирования сообщения: {e}")
            await query.message.reply_text(
                "🔍 *Кого вы хотите найти?*\n\nВыберите предпочтительный пол собеседника:",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
    
    async def search_gender_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        search_gender = query.data.split('_')[1]
        
        user_data = self.db.get_user_data(user_id)
        if user_data:
            self.db.update_user_gender(user_id, user_data['gender'], search_gender)
        
        try:
            message = await query.edit_message_text(self.config.MESSAGES['waiting'], parse_mode='Markdown')
            self.waiting_messages[user_id] = message.message_id
        except Exception as e:
            logger.error(f"Ошибка редактирования сообщения: {e}")
            message = await query.message.reply_text(self.config.MESSAGES['waiting'], parse_mode='Markdown')
            self.waiting_messages[user_id] = message.message_id
        
        asyncio.create_task(self.start_search(user_id))
    
    async def start_search(self, user_id: int):
        user_data = self.db.get_user_data(user_id)
        if not user_data:
            return
        
        async with self.search_lock:
            self.waiting_users[user_id] = user_data
            self.user_states[user_id] = 'waiting'
        
        logger.info(f"User {user_id} started search. Waiting users: {len(self.waiting_users)}")
        
        partner_id = await self.find_partner_for_user(user_id)
        
        if partner_id:
            await self.start_chat(user_id, partner_id)
            return
        
        for i in range(20):
            await asyncio.sleep(0.5)
            
            if self.user_states.get(user_id) != 'waiting':
                return
            
            partner_id = await self.find_partner_for_user(user_id)
            if partner_id:
                await self.start_chat(user_id, partner_id)
                return
        
        if self.user_states.get(user_id) == 'waiting':
            async with self.search_lock:
                if user_id in self.waiting_users:
                    del self.waiting_users[user_id]
            
            try:
                if user_id in self.waiting_messages:
                    try:
                        await self.application.bot.delete_message(
                            chat_id=user_id,
                            message_id=self.waiting_messages[user_id]
                        )
                        del self.waiting_messages[user_id]
                    except Exception as e:
                        logger.error(f"Ошибка удаления сообщения: {e}")
                
                await self.application.bot.send_message(
                    user_id,
                    self.config.MESSAGES['no_partner'],
                    parse_mode='Markdown'
                )
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения: {e}")
    
    async def find_partner_for_user(self, user_id: int) -> Optional[int]:
        user_data = self.waiting_users.get(user_id)
        if not user_data:
            return None
        
        async with self.search_lock:
            for partner_id, partner_data in self.waiting_users.items():
                if partner_id == user_id:
                    continue
                
                if self.check_compatibility(
                    user_data['gender'], user_data['search_gender'],
                    partner_data['gender'], partner_data['search_gender']
                ):
                    if user_id in self.waiting_users:
                        del self.waiting_users[user_id]
                    if partner_id in self.waiting_users:
                        del self.waiting_users[partner_id]
                    
                    logger.info(f"Found match: {user_id} <-> {partner_id}")
                    return partner_id
        
        return None
    
    def check_compatibility(self, gender1: str, search1: str, gender2: str, search2: str) -> bool:
        if search1 == 'any' and search2 == 'any':
            return True
        elif search1 == 'any':
            return gender1 == search2
        elif search2 == 'any':
            return gender2 == search1
        else:
            return gender1 == search2 and gender2 == search1
    
    async def start_chat(self, user1_id: int, user2_id: int):
        self.db.create_chat(user1_id, user2_id)
        self.user_states[user1_id] = 'chatting'
        self.user_states[user2_id] = 'chatting'
        
        for user_id in [user1_id, user2_id]:
            if user_id in self.waiting_messages:
                try:
                    await self.application.bot.delete_message(
                        chat_id=user_id,
                        message_id=self.waiting_messages[user_id]
                    )
                    del self.waiting_messages[user_id]
                except Exception as e:
                    logger.error(f"Ошибка удаления сообщения у пользователя {user_id}: {e}")
        
        user1_data = self.db.get_user_data(user1_id)
        user2_data = self.db.get_user_data(user2_id)
        
        gender_emoji1 = self.config.GENDER_EMOJI.get(user1_data['gender'], '👤')
        gender_emoji2 = self.config.GENDER_EMOJI.get(user2_data['gender'], '👤')
        
        try:
            await self.application.bot.send_message(
                user1_id,
                f"{self.config.MESSAGES['chat_started']}\n\n*Собеседник:* {gender_emoji2}",
                parse_mode='Markdown'
            )
            
            await self.application.bot.send_message(
                user2_id,
                f"{self.config.MESSAGES['chat_started']}\n\n*Собеседник:* {gender_emoji1}",
                parse_mode='Markdown'
            )
            
        except Exception as e:
            logger.error(f"Ошибка начала чата: {e}")
            await self.cleanup_chat(user1_id, user2_id)
    
    async def next_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        
        partner_id = self.db.get_chat_partner(user_id)
        if partner_id:
            await self.cleanup_chat(user_id, partner_id)
            
            try:
                await context.bot.send_message(
                    partner_id,
                    self.config.MESSAGES['partner_searching']
                )
            except Exception as e:
                logger.error(f"Error notifying partner: {e}")
        
        user_gender_data = self.db.get_user_gender(user_id)
        
        if user_gender_data:
            message = await update.message.reply_text(
                self.config.MESSAGES['waiting'],
                parse_mode='Markdown'
            )
            self.waiting_messages[user_id] = message.message_id
            
            asyncio.create_task(self.start_search(user_id))
        else:
            await self.start_command(update, context)
    
    async def report_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text(
            "🚩 *Система жалоб временно недоступна*\n\n"
            "Спасибо за вашу бдительность! "
            "В данный момент функция жалоб находится в разработке.",
            parse_mode='Markdown'
        )
    
    async def feedback_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        feedback_text = (
            "🐛 *Сообщить об ошибке*\n\n"
            "Если вы обнаружили ошибку в работе бота или у вас есть предложения по улучшению, "
            "пожалуйста, напишите нам: @rinnviss\n\n"
            "Мы ценим вашу помощь в улучшении бота! 🙏"
        )
        
        await update.message.reply_text(feedback_text, parse_mode='Markdown')
    
    async def channel_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        channel_text = (
            "📢 *Наш телеграмм канал*\n\n"
            "Присоединяйтесь к нашему каналу, чтобы быть в курсе всех обновлений и новостей:\n"
            "👉 https://t.me/proanonka\n\n"
            "🌟 *Что вас ждет на канале:*\n"
            "• Анонсы новых функций\n"
            "• Интересные факты о боте\n"
            "• Конкурсы и розыгрыши\n"
            "• Советы по использованию\n\n"
            "Не пропустите ничего важного! 🚀"
        )
        
        await update.message.reply_text(channel_text, parse_mode='Markdown')
    
    async def stats_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        stats = self.db.get_user_stats(user_id)
        
        santa_chats_count = len(self.db.get_user_santa_chats(user_id))
        
        stats_text = (
            "📊 *Ваша статистика:*\n\n"
            f"• Начато чатов: *{stats['chats_started']}*\n"
            f"• Отправлено сообщений: *{stats['messages_sent']}*\n"
            f"• Активных чатов Санты: *{santa_chats_count}*\n\n"
            "🎯 Продолжайте общение!"
        )
        
        await update.message.reply_text(stats_text, parse_mode='Markdown')
    
    async def cleanup_chat(self, user1_id: int, user2_id: int):
        self.db.delete_chat(user1_id, user2_id)
        for user_id in [user1_id, user2_id]:
            async with self.search_lock:
                if user_id in self.user_states:
                    del self.user_states[user_id]
                if user_id in self.waiting_users:
                    del self.waiting_users[user_id]
                if user_id in self.waiting_messages:
                    del self.waiting_messages[user_id]
    
    async def settings_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        action = query.data
        
        if action == "start_search":
            user_gender_data = self.db.get_user_gender(user_id)
            
            if not user_gender_data:
                await self.show_gender_selection_from_query(query)
                return
            
            try:
                message = await query.edit_message_text(
                    self.config.MESSAGES['waiting'],
                    parse_mode='Markdown'
                )
                self.waiting_messages[user_id] = message.message_id
            except Exception as e:
                logger.error(f"Ошибка редактирования: {e}")
                message = await query.message.reply_text(
                    self.config.MESSAGES['waiting'],
                    parse_mode='Markdown'
                )
                self.waiting_messages[user_id] = message.message_id
            
            asyncio.create_task(self.start_search(user_id))
        
        elif action == "change_settings":
            await self.show_gender_selection_from_query(query)
        
        elif action == "my_santa_chats":
            await self.my_santa_chats_command_from_query(query)
        
        elif action == "help_main":
            await self.help_command_from_query(query)
        
        elif action == "back_to_menu":
            await self.start_command_from_query(query)
    
    async def start_command_from_query(self, query):
        user_id = query.from_user.id
        
        santa_chats = self.db.get_user_santa_chats(user_id)
        has_santa_chats = len(santa_chats) > 0
        
        keyboard = [
            [InlineKeyboardButton("💬 Начать анонимный чат", callback_data="start_search")]
        ]
        
        if has_santa_chats:
            keyboard.append([InlineKeyboardButton("🎅 Мои чаты Санты", callback_data="my_santa_chats")])
        
        keyboard.append([InlineKeyboardButton("❓ Помощь", callback_data="help_main")])
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        welcome_text = (
            "🎄 *Главное меню*\n\n"
            "✨ *Доступные функции:*\n"
            "• 💬 Анонимный чат с случайными людьми\n"
            "• 🎅 Секретные чаты для координации подарков\n"
            f"{'• 🎁 У вас есть активные чаты Санты!' if has_santa_chats else ''}\n\n"
            "Выберите действие:"
        )
        
        await query.edit_message_text(welcome_text, reply_markup=reply_markup, parse_mode='Markdown')
    
    async def error_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        logger.error(f"Ошибка: {context.error}")
    
    def run(self):
        logger.info("Запуск анонимного чат-бота с интеграцией Тайного Санты...")
        
        async def setup_menu(app):
            commands = [
                ("start", "🎯 Главное меню"),
                ("my_santa_chats", "🎅 Мои чаты Санты"),
                ("santachat", "🔑 Войти в чат по коду"),
                ("stop", "❌ Завершить чат"),
                ("next", "🔄 Найти нового собеседника"),
                ("stats", "📊 Статистика"),
                ("help", "❓ Помощь")
            ]
            await app.bot.set_my_commands(commands)
        
        self.application.post_init = setup_menu
        self.application.run_polling(
            drop_pending_updates=True,
            allowed_updates=['message', 'callback_query']
        )

def main():
    bot = AnonChatBot(Config)
    bot.run()

if __name__ == '__main__':
    main()