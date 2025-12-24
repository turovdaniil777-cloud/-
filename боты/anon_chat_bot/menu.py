from telegram import BotCommand

def setup_commands(application):
    """Настройка меню команд для анонимного чата"""
    commands = [
        BotCommand("start", "🎯 Главное меню"),
        BotCommand("my_santa_chats", "🎅 Мои чаты Санты"),
        BotCommand("santachat", "🔑 Войти в чат по коду"),
        BotCommand("stop", "❌ Завершить чат"),
        BotCommand("next", "🔄 Найти нового собеседника"),
        BotCommand("stats", "📊 Статистика"),
        BotCommand("report", "🚩 Пожаловаться"),
        BotCommand("help", "❓ Помощь")
    ]
    
    return commands

def setup_admin_commands(application):
    """Настройка команд для администраторов"""
    admin_commands = [
        BotCommand("broadcast", "📢 Сделать рассылку"),
        BotCommand("stats_all", "📈 Статистика бота"),
        BotCommand("user_count", "👥 Количество пользователей")
    ]
    return admin_commands