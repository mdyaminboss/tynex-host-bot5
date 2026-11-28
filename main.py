import os
import re
import json
import shutil
import zipfile
import tempfile
import asyncio
from pathlib import Path

from telegram import Update
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ConversationHandler,
    ContextTypes, filters
)

# ============================================================
# CONFIG — এখানে নিজের তথ্য বসাও
# ============================================================
BOT_TOKEN = "9225490975:AAGPZrtO1Kwc6g9y14G4GTfAkoU3dBzVyVs"
RAILWAY_API_TOKEN = "rlwy_wksp_JBMIQOcvYSTVrEAm32mw1ORHMIqcyQVREp1KplgN"
ADMIN_ID = 8017553129  # এখানে নিজের Telegram Numeric ID বসাও
MAX_UPLOAD_MB = 20

# চাইলে Hosting-এর Environment Variables থেকেও নিতে পারবে।
BOT_TOKEN = os.getenv("BOT_TOKEN", BOT_TOKEN).strip()
RAILWAY_API_TOKEN = os.getenv("RAILWAY_API_TOKEN", RAILWAY_API_TOKEN).strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", str(ADMIN_ID)))
WAIT_ZIP, WAIT_NAME = range(2)

def is_admin(update: Update) -> bool:
    return bool(update.effective_user and update.effective_user.id == ADMIN_ID)

def safe_project_name(name: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-_")
    return (name[:48] or "tynex-site")

def extract_zip(zip_path: Path, destination: Path):
    total_uncompressed = 0
    with zipfile.ZipFile(zip_path) as archive:
        entries = archive.infolist()
        if len(entries) > 5000:
            raise ValueError("ZIP-এ অতিরিক্ত ফাইল আছে (সর্বোচ্চ ৫০০০টি)।")
        for item in entries:
            p = Path(item.filename)
            if p.is_absolute() or ".." in p.parts:
                raise ValueError("ZIP-এ নিরাপদ নয় এমন file path পাওয়া গেছে।")
            if item.is_dir():
                continue
            total_uncompressed += item.file_size
            if total_uncompressed > 500 * 1024 * 1024:
                raise ValueError("Extract করা ফাইলের মোট সাইজ ৫০০ MB-এর বেশি।")
            parts = [part for part in p.parts if part not in ("", ".")]
            if not parts:
                continue
            # Skip local secrets and unnecessary development folders.
            if parts[0] in {".git", "node_modules", "__pycache__"}:
                continue
            if any(part in {".git", "node_modules", "__pycache__"} for part in parts):
                continue
            if p.name == ".env" or p.name.startswith(".env."):
                continue
            target = destination.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)

    # Flatten a ZIP containing exactly one top-level project folder.
    children = list(destination.iterdir())
    if len(children) == 1 and children[0].is_dir():
        inner = children[0]
        for child in list(inner.iterdir()):
            shutil.move(str(child), str(destination / child.name))
        inner.rmdir()

async def run_command(args, cwd: Path, timeout=1800):
    env = os.environ.copy()
    env["RAILWAY_API_TOKEN"] = RAILWAY_API_TOKEN
    env.pop("RAILWAY_TOKEN", None)
    process = await asyncio.create_subprocess_exec(
        *args, cwd=str(cwd), env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise RuntimeError("Railway Deploy-এর সময়সীমা শেষ হয়েছে।")
    return process.returncode, output.decode("utf-8", errors="replace")

def find_domain(output: str):
    # Railway CLI output can be plain text or JSON depending on CLI version.
    matches = re.findall(r"[a-zA-Z0-9.-]+\.up\.railway\.app", output)
    return matches[-1] if matches else None

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.message.reply_text("এই বটটি ব্যক্তিগত Deploy ব্যবহারের জন্য সীমাবদ্ধ।")
        return ConversationHandler.END
    await update.message.reply_text(
        "⚡ TYNEX RAILWAY DEPLOY BOT\n\n"
        "তোমার Website/Project-এর ZIP ফাইল পাঠাও।\n"
        f"সর্বোচ্চ ZIP সাইজ: {MAX_UPLOAD_MB} MB"
    )
    return WAIT_ZIP

async def receive_zip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return ConversationHandler.END
    document = update.message.document
    if not document or not document.file_name.lower().endswith(".zip"):
        await update.message.reply_text("শুধু .zip ফাইল পাঠাও।")
        return WAIT_ZIP
    if document.file_size and document.file_size > MAX_UPLOAD_MB * 1024 * 1024:
        await update.message.reply_text(f"ZIP ফাইল {MAX_UPLOAD_MB} MB-এর মধ্যে রাখো।")
        return WAIT_ZIP

    context.user_data["zip_file_id"] = document.file_id
    await update.message.reply_text("✅ ZIP পেয়েছি। এখন Railway Project-এর নাম পাঠাও:")
    return WAIT_NAME

async def receive_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return ConversationHandler.END
    project_name = safe_project_name(update.message.text or "")
    status = await update.message.reply_text("⏳ ZIP প্রস্তুত করছি...")
    work_root = Path(tempfile.mkdtemp(prefix="tynex-deploy-"))
    zip_path = work_root / "upload.zip"
    project_dir = work_root / "project"
    project_dir.mkdir()

    try:
        tg_file = await context.bot.get_file(context.user_data["zip_file_id"])
        await tg_file.download_to_drive(custom_path=zip_path)
        extract_zip(zip_path, project_dir)
        if not any(project_dir.iterdir()):
            raise ValueError("ZIP ফাইলের ভেতরে কোনো deploy করার মতো ফাইল নেই।")

        await status.edit_text("🚀 Railway-তে নতুন Project Deploy হচ্ছে...\nএতে কিছু সময় লাগতে পারে।")
        code, deploy_output = await run_command(
            ["railway", "up", "--new", "--name", project_name, "--yes", "--ci"],
            project_dir
        )
        if code != 0:
            tail = deploy_output[-2500:] or "কোনো লগ পাওয়া যায়নি।"
            await status.edit_text("❌ Deploy ব্যর্থ হয়েছে:\n\n" + tail)
            return ConversationHandler.END

        await status.edit_text("✅ Deploy সম্পন্ন। Public URL তৈরি করছি...")
        domain_code, domain_output = await run_command(
            ["railway", "domain"],
            project_dir,
            timeout=180
        )
        domain = find_domain(domain_output)
        if domain_code == 0 and domain:
            await status.edit_text(
                "🎉 DEPLOY SUCCESS!\n\n"
                f"📦 Project: {project_name}\n"
                f"🌐 Website: https://{domain}\n\n"
                "লিংক চালু হতে কিছুক্ষণ সময় লাগতে পারে।"
            )
        else:
            await status.edit_text(
                "✅ Deploy সফল হয়েছে, তবে Public Domain স্বয়ংক্রিয়ভাবে তৈরি হয়নি।\n"
                f"Project: {project_name}\n\n"
                "Railway Dashboard → Service → Settings → Networking থেকে "
                "Generate Domain করতে হবে।"
            )
    except zipfile.BadZipFile:
        await status.edit_text("❌ ZIP ফাইলটি ঠিক নেই বা নষ্ট।")
    except Exception as exc:
        await status.edit_text(f"❌ সমস্যা হয়েছে: {str(exc)[:1200]}")
    finally:
        shutil.rmtree(work_root, ignore_errors=True)
        context.user_data.clear()
    return ConversationHandler.END

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("Deploy বাতিল করা হয়েছে। আবার শুরু করতে /start দাও।")
    return ConversationHandler.END

def main():
    if not BOT_TOKEN or not RAILWAY_API_TOKEN or ADMIN_ID <= 0:
        raise RuntimeError("BOT_TOKEN, RAILWAY_API_TOKEN এবং ADMIN_ID সেট করতে হবে।")
    app = Application.builder().token(BOT_TOKEN).build()
    flow = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            WAIT_ZIP: [MessageHandler(filters.Document.ALL, receive_zip)],
            WAIT_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_name)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True,
    )
    app.add_handler(flow)
    app.add_handler(CommandHandler("cancel", cancel))
    print("TYNEX Railway Deploy Bot is running...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
