import logging
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

import nest_asyncio
from telethon import TelegramClient
from telethon.errors import (
    PeerFloodError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
    UserDeactivatedError,
    UsernameInvalidError,
    UsernameNotOccupiedError,
    UsernameOccupiedError,
)
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateProfileRequest, UpdateUsernameRequest
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

nest_asyncio.apply()

# ==========================
# CONFIGURATION
# ==========================
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
API_ID_RAW = os.getenv("API_ID", "")
API_HASH = os.getenv("API_HASH", "")
ADMIN_ID_RAW = os.getenv("ADMIN_ID", "")
DB_FILENAME = os.getenv("DB_FILENAME", "accounts.db")

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / DB_FILENAME


def require_env(name: str, value: str) -> str:
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


BOT_TOKEN = require_env("BOT_TOKEN", BOT_TOKEN)
API_HASH = require_env("API_HASH", API_HASH)
API_ID = int(require_env("API_ID", API_ID_RAW))
ADMIN_ID = int(require_env("ADMIN_ID", ADMIN_ID_RAW))

# ==========================
# LOGGING
# ==========================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)
logger.info("Using database: %s", DB_PATH)

# ==========================
# DATABASE
# ==========================
DB = sqlite3.connect(DB_PATH, check_same_thread=False)
CURSOR = DB.cursor()

CURSOR.execute(
    """
    CREATE TABLE IF NOT EXISTS telegram_accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        phone_number TEXT UNIQUE NOT NULL,
        session_string TEXT NOT NULL,
        user_id INTEGER UNIQUE,
        first_name TEXT,
        last_name TEXT,
        username TEXT,
        bio TEXT,
        is_premium INTEGER DEFAULT 0,
        is_frozen INTEGER DEFAULT 0,
        is_bot INTEGER DEFAULT 0,
        dc_id INTEGER,
        last_online TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        last_updated TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """
)
DB.commit()

# ==========================
# RUNTIME STATE
# ==========================
STATE: dict[int, dict[str, Any]] = {}
LOGIN_SESSIONS: dict[int, dict[str, Any]] = {}


# ==========================
# HELPERS
# ==========================

def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID



def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("➕ Add Account", callback_data="add_account")],
            [InlineKeyboardButton("📂 Manage Accounts", callback_data="list_accounts")],
        ]
    )



def account_menu(account_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✏️ Change Name", callback_data=f"act:name:{account_id}")],
            [InlineKeyboardButton("🧾 Change Bio", callback_data=f"act:bio:{account_id}")],
            [InlineKeyboardButton("🖼 Change Photo", callback_data=f"act:photo:{account_id}")],
            [InlineKeyboardButton("🔤 Change Username", callback_data=f"act:username:{account_id}")],
            [InlineKeyboardButton("❌ Remove Username", callback_data=f"act:remove_username:{account_id}")],
            [InlineKeyboardButton("🗑 Delete Account", callback_data=f"delete:{account_id}")],
            [InlineKeyboardButton("🔄 Refresh", callback_data=f"manage:{account_id}")],
            [InlineKeyboardButton("⬅ Back", callback_data="list_accounts")],
        ]
    )


async def send_accounts_list(send_func) -> None:
    CURSOR.execute(
        """
        SELECT id, username, phone_number, first_name, last_name
        FROM telegram_accounts
        ORDER BY id ASC
        """
    )
    rows = CURSOR.fetchall()

    if not rows:
        await send_func(
            "❌ No accounts found in `telegram_accounts`.\n\n"
            "Click *Add Account* to register the first account.",
            parse_mode="Markdown",
            reply_markup=main_menu(),
        )
        return

    keyboard = []
    text = "📂 *Registered Accounts*\n\n"

    for account_id, username, phone, first_name, last_name in rows:
        label = f"@{username}" if username else phone
        display_name = f"{first_name or ''} {last_name or ''}".strip() or "No name"
        text += f"ID `{account_id}` • {label}\n"
        text += f"Name: {display_name}\n\n"
        keyboard.append([InlineKeyboardButton(label, callback_data=f"manage:{account_id}")])

    keyboard.append([InlineKeyboardButton("➕ Add Account", callback_data="add_account")])

    await send_func(
        text,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def show_account_panel(query, account_id: int) -> None:
    CURSOR.execute(
        """
        SELECT username, first_name, last_name, is_premium, session_string,
               phone_number, bio, is_frozen, user_id, dc_id
        FROM telegram_accounts
        WHERE id=?
        """,
        (account_id,),
    )
    row = CURSOR.fetchone()

    if not row:
        await query.message.reply_text("❌ Account not found in database.")
        return

    (
        username,
        first_name,
        last_name,
        is_premium,
        session_string,
        phone_number,
        bio,
        is_frozen,
        user_id,
        dc_id,
    ) = row

    status = "✅ SAFE"
    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)

    try:
        await client.connect()
        await client.get_me()
    except PeerFloodError:
        status = "🚫 SPAM RESTRICTED"
    except UserDeactivatedError:
        status = "🚨 ACCOUNT FROZEN"
    except Exception as exc:
        status = f"⚠️ ERROR: {str(exc)[:60]}"
    finally:
        await client.disconnect()

    text = (
        f"👤 *@{username or 'NoUsername'}*\n"
        f"📞 Phone: `{phone_number or 'Unknown'}`\n"
        f"🆔 User ID: `{user_id or 'Unknown'}`\n"
        f"🌐 DC ID: `{dc_id or 'Unknown'}`\n"
        f"Name: {(first_name or '')} {(last_name or '')}\n"
        f"Premium: {'YES' if is_premium else 'NO'}\n"
        f"Frozen: {'YES' if is_frozen else 'NO'}\n"
        f"Bio: {(bio[:60] + '...') if bio and len(bio) > 60 else (bio or 'No bio')}\n"
        f"Status: {status}"
    )

    try:
        await query.edit_message_text(
            text,
            parse_mode="Markdown",
            reply_markup=account_menu(account_id),
        )
    except Exception:
        await query.message.reply_text(
            text,
            parse_mode="Markdown",
            reply_markup=account_menu(account_id),
        )


async def finish_login(user_id: int, update: Update) -> None:
    login = LOGIN_SESSIONS.get(user_id)
    if not login:
        STATE.pop(user_id, None)
        await update.message.reply_text("❌ Login session was lost.")
        return

    client = login["client"]
    phone = login["phone"]

    try:
        me = await client.get_me()
        session_string = client.session.save()

        CURSOR.execute(
            """
            INSERT INTO telegram_accounts (
                phone_number, session_string, user_id, first_name, last_name,
                username, bio, is_premium, is_frozen, is_bot, dc_id, last_online
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                phone,
                session_string,
                me.id,
                me.first_name,
                me.last_name,
                me.username,
                getattr(me, "about", None),
                1 if getattr(me, "premium", False) else 0,
                0,
                1 if getattr(me, "bot", False) else 0,
                getattr(me, "dc_id", None),
                None,
            ),
        )
        DB.commit()

        user_label = f"@{me.username}" if me.username else "No username"
        await update.message.reply_text(
            "✅ Account registered successfully.\n\n"
            f"Phone: `{phone}`\n"
            f"User: `{user_label}`",
            parse_mode="Markdown",
        )
    except sqlite3.IntegrityError:
        await update.message.reply_text("❌ This account is already saved in the database.")
    except Exception as exc:
        await update.message.reply_text(
            f"⚠️ Failed to save account:\n`{exc}`",
            parse_mode="Markdown",
        )
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass

        LOGIN_SESSIONS.pop(user_id, None)
        STATE.pop(user_id, None)


# ==========================
# COMMANDS / CALLBACKS
# ==========================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        return

    await update.message.reply_text(
        "🤖 *Account Manager Bot*\n\n"
        "Everything is managed from this single file.\n"
        "Choose an option below.",
        parse_mode="Markdown",
        reply_markup=main_menu(),
    )


async def accounts_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        return

    await send_accounts_list(update.message.reply_text)


async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    if not is_admin(query.from_user.id):
        return

    data = query.data

    if data == "add_account":
        STATE[query.from_user.id] = {"flow": "add_account", "step": "await_phone"}
        await query.edit_message_text(
            "📱 Send the phone number in international format.\n\n"
            "Example:\n"
            "`+5511999999999`",
            parse_mode="Markdown",
        )
        return

    if data == "list_accounts":
        try:
            await query.edit_message_text("📂 Loading accounts...")
        except Exception:
            pass
        await send_accounts_list(query.message.reply_text)
        return

    if data.startswith("manage:"):
        account_id = int(data.split(":")[1])
        await show_account_panel(query, account_id)
        return

    if data.startswith("act:"):
        _, action, account_id = data.split(":")
        account_id = int(account_id)

        STATE[query.from_user.id] = {
            "flow": "manage_account",
            "step": action,
            "account_id": account_id,
        }

        prompts = {
            "name": "✏️ Send the new *first name*.",
            "bio": "🧾 Send the new *bio*.",
            "photo": "🖼 Send the new *photo*.",
            "username": "🔤 Send the new username without `@`.",
            "remove_username": "❌ Type `REMOVE` to confirm username removal.",
        }

        await query.message.reply_text(prompts[action], parse_mode="Markdown")
        return

    if data.startswith("delete:"):
        account_id = int(data.split(":")[1])

        CURSOR.execute(
            "SELECT phone_number, username FROM telegram_accounts WHERE id=?",
            (account_id,),
        )
        row = CURSOR.fetchone()

        if not row:
            await query.message.reply_text("❌ Account not found.")
            return

        phone, username = row
        label = f"@{username}" if username else phone

        STATE[query.from_user.id] = {
            "flow": "delete_account",
            "step": "confirm_delete",
            "account_id": account_id,
        }

        await query.message.reply_text(
            f"⚠️ To delete account *{label}*, type:\n\n`DELETE`",
            parse_mode="Markdown",
        )
        return


# ==========================
# MESSAGE HANDLERS
# ==========================
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if not is_admin(user_id):
        return

    if user_id not in STATE:
        return

    state = STATE[user_id]
    text = (update.message.text or "").strip()

    if state["flow"] == "add_account":
        step = state["step"]

        if step == "await_phone":
            if not re.match(r"^\+\d{10,15}$", text):
                await update.message.reply_text(
                    "❌ Invalid phone format.\n"
                    "Send it like this:\n"
                    "`+5511999999999`",
                    parse_mode="Markdown",
                )
                return

            phone = text
            CURSOR.execute("SELECT id FROM telegram_accounts WHERE phone_number=?", (phone,))
            if CURSOR.fetchone():
                await update.message.reply_text("❌ This phone number is already registered.")
                STATE.pop(user_id, None)
                return

            session = StringSession()
            client = TelegramClient(session, API_ID, API_HASH)
            await client.connect()

            try:
                sent = await client.send_code_request(phone)
            except Exception as exc:
                await client.disconnect()
                STATE.pop(user_id, None)
                await update.message.reply_text(
                    f"⚠️ Failed to send code:\n`{exc}`",
                    parse_mode="Markdown",
                )
                return

            LOGIN_SESSIONS[user_id] = {
                "client": client,
                "phone": phone,
                "phone_code_hash": sent.phone_code_hash,
                "session": session,
            }
            state["step"] = "await_code"

            await update.message.reply_text(
                "📩 Code sent to the account.\n\n"
                "Now send only the code.\n"
                "Example:\n"
                "`12345`\n\n"
                "If Telegram shows it as `1 2 3 4 5`, you can send it with spaces too.",
                parse_mode="Markdown",
            )
            return

        if step == "await_code":
            login = LOGIN_SESSIONS.get(user_id)
            if not login:
                STATE.pop(user_id, None)
                await update.message.reply_text("❌ Login session expired. Start again.")
                return

            client = login["client"]
            phone = login["phone"]
            phone_code_hash = login["phone_code_hash"]
            code = re.sub(r"\D", "", text)

            if not code:
                await update.message.reply_text("❌ Invalid code. Send only numbers.")
                return

            try:
                await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
            except SessionPasswordNeededError:
                state["step"] = "await_password"
                await update.message.reply_text(
                    "🔐 This account has 2FA enabled.\n\nNow send the password."
                )
                return
            except PhoneCodeInvalidError:
                await update.message.reply_text("❌ Invalid code. Try again.")
                return
            except PhoneCodeExpiredError:
                await client.disconnect()
                LOGIN_SESSIONS.pop(user_id, None)
                STATE.pop(user_id, None)
                await update.message.reply_text("❌ Code expired. Start again.")
                return
            except Exception as exc:
                await client.disconnect()
                LOGIN_SESSIONS.pop(user_id, None)
                STATE.pop(user_id, None)
                await update.message.reply_text(
                    f"⚠️ Error during sign in:\n`{exc}`",
                    parse_mode="Markdown",
                )
                return

            await finish_login(user_id, update)
            return

        if step == "await_password":
            login = LOGIN_SESSIONS.get(user_id)
            if not login:
                STATE.pop(user_id, None)
                await update.message.reply_text("❌ Login session expired. Start again.")
                return

            client = login["client"]
            try:
                await client.sign_in(password=text)
            except Exception as exc:
                await update.message.reply_text(
                    f"❌ Invalid 2FA password:\n`{exc}`",
                    parse_mode="Markdown",
                )
                return

            await finish_login(user_id, update)
            return

    if state["flow"] == "manage_account":
        account_id = state["account_id"]
        action = state["step"]

        CURSOR.execute("SELECT session_string FROM telegram_accounts WHERE id=?", (account_id,))
        row = CURSOR.fetchone()
        if not row:
            STATE.pop(user_id, None)
            await update.message.reply_text("❌ Session not found for this account.")
            return

        session_string = row[0]
        client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
        await client.connect()

        try:
            if action == "name":
                await client(UpdateProfileRequest(first_name=text))
                CURSOR.execute(
                    "UPDATE telegram_accounts SET first_name=?, last_updated=CURRENT_TIMESTAMP WHERE id=?",
                    (text, account_id),
                )
                DB.commit()
                await update.message.reply_text("✅ Name updated.")

            elif action == "bio":
                await client(UpdateProfileRequest(about=text))
                CURSOR.execute(
                    "UPDATE telegram_accounts SET bio=?, last_updated=CURRENT_TIMESTAMP WHERE id=?",
                    (text, account_id),
                )
                DB.commit()
                await update.message.reply_text("✅ Bio updated.")

            elif action == "username":
                new_username = text.replace("@", "").strip()
                await client(UpdateUsernameRequest(new_username))
                CURSOR.execute(
                    "UPDATE telegram_accounts SET username=?, last_updated=CURRENT_TIMESTAMP WHERE id=?",
                    (new_username, account_id),
                )
                DB.commit()
                await update.message.reply_text("✅ Username changed.")

            elif action == "remove_username":
                if text.upper() != "REMOVE":
                    await update.message.reply_text(
                        "❌ Type `REMOVE` to confirm.",
                        parse_mode="Markdown",
                    )
                    return

                await client(UpdateUsernameRequest(""))
                CURSOR.execute(
                    "UPDATE telegram_accounts SET username=NULL, last_updated=CURRENT_TIMESTAMP WHERE id=?",
                    (account_id,),
                )
                DB.commit()
                await update.message.reply_text("✅ Username removed.")

        except UsernameInvalidError:
            await update.message.reply_text("❌ Invalid username.")
            return
        except UsernameOccupiedError:
            await update.message.reply_text("❌ Username is already in use.")
            return
        except UsernameNotOccupiedError:
            await update.message.reply_text("❌ Username is unavailable.")
            return
        except PeerFloodError:
            await update.message.reply_text("🚫 Account is spam restricted.")
            return
        except UserDeactivatedError:
            await update.message.reply_text("🚨 Account is frozen.")
            return
        except Exception as exc:
            await update.message.reply_text(f"⚠️ Error:\n`{exc}`", parse_mode="Markdown")
            return
        finally:
            await client.disconnect()
            STATE.pop(user_id, None)

        return

    if state["flow"] == "delete_account" and state["step"] == "confirm_delete":
        if text.upper() != "DELETE":
            await update.message.reply_text("❌ Type `DELETE` exactly to confirm.")
            return

        account_id = state["account_id"]
        CURSOR.execute("DELETE FROM telegram_accounts WHERE id=?", (account_id,))
        DB.commit()
        STATE.pop(user_id, None)
        await update.message.reply_text("✅ Account deleted from the database.")


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if not is_admin(user_id):
        return

    if user_id not in STATE:
        return

    state = STATE[user_id]
    if state["flow"] != "manage_account" or state["step"] != "photo":
        return

    account_id = state["account_id"]

    CURSOR.execute("SELECT session_string FROM telegram_accounts WHERE id=?", (account_id,))
    row = CURSOR.fetchone()
    if not row:
        STATE.pop(user_id, None)
        await update.message.reply_text("❌ Session not found for this account.")
        return

    session_string = row[0]
    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    await client.connect()

    downloaded_path = None
    try:
        tg_file = await update.message.photo[-1].get_file()
        downloaded_path = await tg_file.download_to_drive()

        uploaded = await client.upload_file(downloaded_path)
        await client(UploadProfilePhotoRequest(uploaded))

        CURSOR.execute(
            "UPDATE telegram_accounts SET last_updated=CURRENT_TIMESTAMP WHERE id=?",
            (account_id,),
        )
        DB.commit()
        await update.message.reply_text("✅ Profile photo updated.")
    except Exception as exc:
        await update.message.reply_text(
            f"⚠️ Error updating photo:\n`{exc}`",
            parse_mode="Markdown",
        )
    finally:
        if downloaded_path:
            try:
                os.remove(downloaded_path)
            except Exception:
                pass

        await client.disconnect()
        STATE.pop(user_id, None)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Error while handling update: %s", context.error)


async def post_init(app) -> None:
    logger.info("Account Manager Bot is running.")


# ==========================
# ENTRY POINT
# ==========================

def main() -> None:
    app = ApplicationBuilder().token(BOT_TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("accounts", accounts_command))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_error_handler(error_handler)

    app.run_polling()


if __name__ == "__main__":
    main()
