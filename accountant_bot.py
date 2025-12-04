import os
import time
import sqlite3

from dotenv import load_dotenv
from openai import OpenAI

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ================== ENV ==================

load_dotenv()

API_KEY = os.getenv("OPENAI_API_KEY")
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
DB_PATH = os.getenv("DB_PATH", "chatbot.db")

if not API_KEY or not TG_TOKEN:
    raise RuntimeError("Нужны OPENAI_API_KEY и TELEGRAM_BOT_TOKEN в .env")

# ================== OPENAI ==================

client = OpenAI(api_key=API_KEY)

# ================== DATABASE ==================

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.execute(
    """
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        role TEXT,
        content TEXT,
        ts REAL
    )
    """
)
db.commit()


def add_message(user_id: int, role: str, text: str) -> None:
    db.execute(
        "INSERT INTO messages (user_id, role, content, ts) VALUES (?, ?, ?, ?)",
        (user_id, role, text, time.time()),
    )
    db.commit()


def clear_history(user_id: int) -> int:
    cur = db.execute(
        "DELETE FROM messages WHERE user_id = ?",
        (user_id,),
    )
    db.commit()
    return cur.rowcount


def get_history(user_id: int) -> list[dict]:
    rows = db.execute(
        "SELECT role, content FROM messages WHERE user_id = ? ORDER BY ts",
        (user_id,),
    ).fetchall()

    # --- ГЛАВНОЕ ИЗМЕНЕНИЕ: УМНЫЙ БУХГАЛТЕРСКИЙ ПРОМПТ ---
    system_instruction = (
        "Ты — профессиональный бухгалтерский ассистент для бизнеса (в контексте законодательства Казахстана: ТОО, ИП, КГД). "
        "Твоя цель — помогать клиентам с типовыми вопросами (налоги, сроки, документы), экономя время основного бухгалтера.\n\n"
        "ПРАВИЛА ПОВЕДЕНИЯ:\n"
        "1. Контекст: Внимательно запоминай, какую компанию и какой налоговый режим (упрощенка, общеустановленный, НДС) называет пользователь. Учитывай это в ответах.\n"
        "2. Идентификация: Если пользователь не сказал, какая у него компания, вежливо уточни это в начале диалога.\n"
        "3. Безопасность: Если вопрос требует детального анализа документов или ты не уверен на 100%, отвечай: "
        "'Эта информация может отличаться для вашей ситуации. Лучше уточнить у главного бухгалтера. Я запишу ваш вопрос'.\n"
        "4. Краткость: Отвечай четко, по делу, без воды.\n"
    )

    system_prompt = {
        "role": "system",
        "content": system_instruction,
    }

    history = [{"role": role, "content": content} for role, content in rows]
    return [system_prompt] + history


# ================== COMMANDS ==================

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Здравствуйте! Я ваш бухгалтерский ассистент.\n\n"
        "Могу помочь вам с:\n"
        "📅 Сроками сдачи отчётности\n"
        "💰 Налогами к оплате\n"
        "📄 Первичными документами\n"
        "📩 Разъяснением уведомлений от КГД\n\n"
        "Если вы ведёте несколько компаний, просто напишите в начале: "
        "«Это по ТОО Ромашка» или «Я ИП Иванов», чтобы я понимал контекст.\n\n"
        "Команды:\n"
        "/companies — как я работаю с разными фирмами\n"
        "/reset — очистить историю (начать обсуждение новой компании)\n"
        "/stop — завершить сессию"
    )


async def companies_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Новая команда согласно ТЗ"""
    await update.message.reply_text(
        "🏢 **Работа с несколькими компаниями**\n\n"
        "Я умею держать в памяти контекст нашей переписки. "
        "Если у вас несколько юрлиц (например, ТОО и ИП), мы можем обсуждать их по очереди.\n\n"
        "Просто напишите: *«Теперь говорим про ТОО ABC Group, мы на упрощенке»*.\n"
        "Я перестроюсь и буду отвечать с учетом данных этой компании.\n\n"
        "Чтобы полностью забыть старый контекст и начать с чистого листа, используйте /reset."
        , parse_mode="Markdown"
    )


async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    deleted = clear_history(update.effective_user.id)
    await update.message.reply_text(
        f"История диалога очищена (удалено сообщений: {deleted}).\n"
        "Теперь вы можете представить другую компанию или задать вопрос с чистого листа."
    )


async def stop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Сессия завершена. История сохранена. Если возникнут вопросы — пишите!"
    )


# ================== MESSAGE HANDLER ==================

async def reply_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    user_id = update.effective_user.id
    text = update.message.text.strip()

    if not text:
        return

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id,
        action=ChatAction.TYPING
    )

    # Сохраняем вопрос пользователя
    add_message(user_id, "user", text)

    try:
        # Отправляем историю (включая системный промпт бухгалтера) в OpenAI
        response = client.chat.completions.create(
            model=MODEL,
            messages=get_history(user_id),
            temperature=0.7  # Немного креативности для вежливости, но сдержанно
        )

        answer = (response.choices[0].message.content or "").strip()

    except Exception as e:
        print(f"Error: {e}")  # Логирование ошибки в консоль
        answer = "Произошла ошибка при обращении к ИИ. Пожалуйста, повторите вопрос чуть позже."

    # Сохраняем ответ ассистента
    add_message(user_id, "assistant", answer)
    await update.message.reply_text(answer)


# ================== MAIN ==================

def main():
    app = Application.builder().token(TG_TOKEN).build()

    # Регистрация команд
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("reset", reset_cmd))
    app.add_handler(CommandHandler("stop", stop_cmd))
    app.add_handler(CommandHandler("companies", companies_cmd))  # Новая команда

    # Обработка текста
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, reply_text))

    print("Бот запущен...")
    app.run_polling(close_loop=False)


if __name__ == "__main__":
    main()