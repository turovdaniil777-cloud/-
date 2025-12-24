import logging
import asyncio
from typing import List, Dict, Any
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, CommandHandler, MessageHandler, filters, CallbackQueryHandler

from database import Database
from config import Config

logger = logging.getLogger(__name__)

class AdminHandler:
    """Обработчик административных команд"""
    
    def __init__(self, database: Database):
        self.db = database
        self.broadcast_state = {}
    
    def is_admin(self, user_id: int) -> bool:
        """Проверка, является ли пользователь администратором"""
        return user_id in Config.ADMIN_IDS
    
    async def stats_all_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Статистика бота для администратора"""
        if not self.is_admin(update.effective_user.id):
            await update.message.reply_text("❌ У вас нет прав для выполнения этой команды.")
            return
        
        total_users = self.db.get_total_users()
        active_chats = self.db.get_active_chats_count()
        total_reports = self.db.get_total_reports()
        active_users = len(self.db.get_active_users(7))  # Активные за 7 дней
        
        stats_text = (
            "📊 *Статистика бота:*\n\n"
            f"• Всего пользователей: *{total_users}*\n"
            f"• Активных за неделю: *{active_users}*\n"
            f"• Активных чатов: *{active_chats}*\n"
            f"• Всего жалоб: *{total_reports}*"
        )
        
        await update.message.reply_text(stats_text, parse_mode='Markdown')
    
    async def user_count_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Количество пользователей"""
        if not self.is_admin(update.effective_user.id):
            await update.message.reply_text("❌ У вас нет прав для выполнения этой команды.")
            return
        
        total_users = self.db.get_total_users()
        active_users_7d = len(self.db.get_active_users(7))
        active_users_30d = len(self.db.get_active_users(30))
        
        stats_text = (
            "👥 *Количество пользователей:*\n\n"
            f"• Всего: *{total_users}*\n"
            f"• Активных за 7 дней: *{active_users_7d}*\n"
            f"• Активных за 30 дней: *{active_users_30d}*"
        )
        
        await update.message.reply_text(stats_text, parse_mode='Markdown')
    
    async def broadcast_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Начало процесса рассылки"""
        user_id = update.effective_user.id
        if not self.is_admin(user_id):
            await update.message.reply_text("❌ У вас нет прав для выполнения этой команды.")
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
        
        await update.message.reply_text(
            "📢 *Рассылка сообщений*\n\n"
            "Выберите аудиторию для рассылки:",
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )
    
    async def broadcast_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработчик выбора аудитории для рассылки"""
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        if not self.is_admin(user_id):
            await query.message.reply_text("❌ У вас нет прав для выполнения этой команды.")
            return
        
        action = query.data
        
        if action == "broadcast_cancel":
            await query.message.edit_text("❌ Рассылка отменена.")
            return
        
        # Сохраняем выбранную аудиторию
        self.broadcast_state[user_id] = {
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
        
        try:
            await query.message.edit_text(
                "📝 *Выберите тип контента для рассылки:*\n\n"
                "• 📝 Текст - простое текстовое сообщение\n"
                "• 🖼️ Фото - изображение с подписью\n"
                "• 🎥 Видео - видео с подписью",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Ошибка редактирования сообщения: {e}")
            await query.message.reply_text(
                "📝 *Выберите тип контента для рассылки:*\n\n"
                "• 📝 Текст - простое текстовое сообщение\n"
                "• 🖼️ Фото - изображение с подписью\n"
                "• 🎥 Видео - видео с подписью",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
    
    async def content_type_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработчик выбора типа контента"""
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        if not self.is_admin(user_id) or user_id not in self.broadcast_state:
            await query.message.reply_text("❌ Ошибка: данные рассылки не найдены.")
            return
        
        content_type = query.data.split('_')[1]
        self.broadcast_state[user_id]['content_type'] = content_type
        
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
        
        try:
            await query.message.edit_text(instruction_text, parse_mode='Markdown')
        except Exception as e:
            logger.error(f"Ошибка редактирования сообщения: {e}")
            await query.message.reply_text(instruction_text, parse_mode='Markdown')
    
    async def process_broadcast_content(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработка контента для рассылки"""
        user_id = update.effective_user.id
        
        # Проверяем, находится ли пользователь в режиме рассылки
        if user_id not in self.broadcast_state:
            return False  # Пропускаем обработку
        
        if not self.is_admin(user_id):
            del self.broadcast_state[user_id]
            await update.message.reply_text("❌ У вас нет прав для выполнения этой команды.")
            return True
        
        if update.message.text and update.message.text == '/cancel':
            del self.broadcast_state[user_id]
            await update.message.reply_text("❌ Рассылка отменена.")
            return True
        
        content_type = self.broadcast_state[user_id]['content_type']
        
        if content_type == 'text':
            # Обработка текстового сообщения
            if not update.message.text:
                await update.message.reply_text("❌ Пожалуйста, отправьте текстовое сообщение.")
                return True
                
            message_text = update.message.text
            self.broadcast_state[user_id]['content'] = message_text
            await self.show_broadcast_preview(update, context)
            return True
            
        elif content_type == 'photo':
            # Обработка фото
            if update.message.photo:
                # Сохраняем самое большое фото
                photo_file = update.message.photo[-1].file_id
                caption = update.message.caption or ""
                
                self.broadcast_state[user_id]['content'] = photo_file
                self.broadcast_state[user_id]['caption'] = caption
                await self.show_broadcast_preview(update, context)
                return True
            else:
                await update.message.reply_text("❌ Пожалуйста, отправьте фото.")
                return True
                
        elif content_type == 'video':
            # Обработка видео
            if update.message.video:
                video_file = update.message.video.file_id
                caption = update.message.caption or ""
                
                self.broadcast_state[user_id]['content'] = video_file
                self.broadcast_state[user_id]['caption'] = caption
                await self.show_broadcast_preview(update, context)
                return True
            else:
                await update.message.reply_text("❌ Пожалуйста, отправьте видео.")
                return True
        
        return False
    
    async def show_broadcast_preview(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Показ превью рассылки"""
        user_id = update.effective_user.id
        broadcast_data = self.broadcast_state[user_id]
        
        audience_type = broadcast_data['audience']
        content_type = broadcast_data['content_type']
        
        # Получаем список пользователей в зависимости от аудитории
        if audience_type == "broadcast_all":
            users = self.db.get_all_users()
            audience_name = "все пользователи"
        elif audience_type == "broadcast_active_30":
            users = self.db.get_active_users(30)
            audience_name = "активные за 30 дней"
        elif audience_type == "broadcast_active_7":
            users = self.db.get_active_users(7)
            audience_name = "активные за 7 дней"
        else:
            await update.message.reply_text("❌ Неизвестный тип аудитории.")
            del self.broadcast_state[user_id]
            return
        
        if not users:
            await update.message.reply_text("❌ Нет пользователей для рассылки.")
            del self.broadcast_state[user_id]
            return
        
        # Сохраняем список пользователей
        self.broadcast_state[user_id]['users'] = users
        
        # Показываем превью
        content_types = {
            'text': '📝 Текст',
            'photo': '🖼️ Фото', 
            'video': '🎥 Видео'
        }
        
        preview_text = (
            f"📢 *Предпросмотр рассылки:*\n\n"
            f"*Аудитория:* {audience_name}\n"
            f"*Пользователей:* {len(users)}\n"
            f"*Тип контента:* {content_types[content_type]}\n"
        )
        
        if content_type == 'text':
            preview_text += f"\n*Содержание:*\n{broadcast_data['content'][:200]}{'...' if len(broadcast_data['content']) > 200 else ''}"
        elif content_type in ['photo', 'video'] and broadcast_data['caption']:
            preview_text += f"\n*Подпись:*\n{broadcast_data['caption'][:200]}{'...' if len(broadcast_data['caption']) > 200 else ''}"
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Начать рассылку", callback_data="confirm_broadcast"),
                InlineKeyboardButton("🔄 Изменить контент", callback_data="change_content")
            ],
            [
                InlineKeyboardButton("❌ Отмена", callback_data="cancel_broadcast")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        # Отправляем превью в зависимости от типа контента
        if content_type == 'text':
            await update.message.reply_text(
                preview_text,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        elif content_type == 'photo':
            # Отправляем фото с подписью
            caption = f"{preview_text}\n\n*Превью фото:*"
            await update.message.reply_photo(
                photo=broadcast_data['content'],
                caption=caption,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        elif content_type == 'video':
            # Отправляем видео с подписью
            caption = f"{preview_text}\n\n*Превью видео:*"
            await update.message.reply_video(
                video=broadcast_data['content'],
                caption=caption,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
    
    async def change_content_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработчик изменения контента"""
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        if not self.is_admin(user_id) or user_id not in self.broadcast_state:
            await query.message.reply_text("❌ Ошибка: данные рассылки не найдены.")
            return
        
        # Сбрасываем контент и возвращаем к выбору типа
        self.broadcast_state[user_id]['content'] = None
        self.broadcast_state[user_id]['caption'] = None
        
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
        
        try:
            await query.message.edit_text(
                "📝 *Выберите тип контента для рассылки:*\n\n"
                "• 📝 Текст - простое текстовое сообщение\n"
                "• 🖼️ Фото - изображение с подписью\n"
                "• 🎥 Видео - видео с подписью",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Ошибка редактирования сообщения: {e}")
            await query.message.reply_text(
                "📝 *Выберите тип контента для рассылки:*\n\n"
                "• 📝 Текст - простое текстовое сообщение\n"
                "• 🖼️ Фото - изображение с подписью\n"
                "• 🎥 Видео - видео с подписью",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
    
    async def confirm_broadcast(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Подтверждение и запуск рассылки"""
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        if not self.is_admin(user_id) or user_id not in self.broadcast_state:
            await query.message.reply_text("❌ Ошибка: данные рассылки не найдены.")
            return
        
        action = query.data
        
        if action == "cancel_broadcast":
            del self.broadcast_state[user_id]
            try:
                await query.message.edit_text("❌ Рассылка отменена.")
            except:
                await query.message.reply_text("❌ Рассылка отменена.")
            return
        
        # Запускаем рассылку
        broadcast_data = self.broadcast_state[user_id]
        users = broadcast_data['users']
        
        try:
            await query.message.edit_text(f"🔄 Начинаем рассылку для {len(users)} пользователей...")
        except:
            await query.message.reply_text(f"🔄 Начинаем рассылку для {len(users)} пользователей...")
        
        # Запускаем асинхронную рассылку
        asyncio.create_task(self.send_broadcast(context.bot, user_id, users, broadcast_data))
        
        del self.broadcast_state[user_id]
    
    async def send_broadcast(self, bot, admin_id: int, users: List[int], broadcast_data: Dict[str, Any]):
        """Асинхронная отправка рассылки"""
        success_count = 0
        fail_count = 0
        total = len(users)
        
        progress_message = await bot.send_message(
            admin_id,
            f"📤 Рассылка начата...\n0/{total} отправлено"
        )
        
        content_type = broadcast_data['content_type']
        content = broadcast_data['content']
        caption = broadcast_data.get('caption')
        
        for i, user_id in enumerate(users, 1):
            try:
                if content_type == 'text':
                    await bot.send_message(
                        user_id, 
                        content, 
                        parse_mode='Markdown'
                    )
                elif content_type == 'photo':
                    await bot.send_photo(
                        user_id,
                        photo=content,
                        caption=caption,
                        parse_mode='Markdown'
                    )
                elif content_type == 'video':
                    await bot.send_video(
                        user_id,
                        video=content,
                        caption=caption,
                        parse_mode='Markdown'
                    )
                
                success_count += 1
                
                # Обновляем прогресс каждые 10 сообщений или для последнего
                if i % 10 == 0 or i == total:
                    try:
                        await bot.edit_message_text(
                            chat_id=admin_id,
                            message_id=progress_message.message_id,
                            text=f"📤 Рассылка...\n{i}/{total} отправлено\n✅ Успешно: {success_count}\n❌ Ошибок: {fail_count}"
                        )
                    except:
                        pass
                
                # Небольшая задержка чтобы не превысить лимиты Telegram
                await asyncio.sleep(0.1)
                
            except Exception as e:
                fail_count += 1
                logger.error(f"Ошибка отправки сообщения пользователю {user_id}: {e}")
        
        # Финальный отчет
        content_types = {
            'text': 'текстовых сообщений',
            'photo': 'фото', 
            'video': 'видео'
        }
        
        report_text = (
            f"✅ *Рассылка завершена!*\n\n"
            f"• Тип рассылки: {content_types[content_type]}\n"
            f"• Всего пользователей: {total}\n"
            f"• Успешно отправлено: {success_count}\n"
            f"• Не удалось отправить: {fail_count}\n"
            f"• Процент успеха: {success_count/total*100:.1f}%"
        )
        
        await bot.send_message(admin_id, report_text, parse_mode='Markdown')
        
        # Удаляем сообщение о прогрессе
        try:
            await bot.delete_message(admin_id, progress_message.message_id)
        except:
            pass
    
    def get_handlers(self):
        """Получение обработчиков для административных команд"""
        return [
            CommandHandler("stats_all", self.stats_all_command),
            CommandHandler("user_count", self.user_count_command),
            CommandHandler("broadcast", self.broadcast_command),
            CallbackQueryHandler(self.broadcast_handler, pattern="^broadcast_"),
            CallbackQueryHandler(self.content_type_handler, pattern="^content_"),
            CallbackQueryHandler(self.change_content_handler, pattern="^change_content$"),
            CallbackQueryHandler(self.confirm_broadcast, pattern="^(confirm_broadcast|cancel_broadcast)$"),
        ]