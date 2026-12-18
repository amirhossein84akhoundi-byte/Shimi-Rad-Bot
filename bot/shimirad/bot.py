"""Telegram bot: registration, exams, review, reports, subscription and admin panel.

Every screen is a dict with a `step` key produced by a state helper; `show()`
renders it. Pending prompts live in the `user_sessions` table, so a restart in the
middle of "send me the receipt" does not lose the answer. All times are stored in
UTC and shown in Tehran.
"""
import asyncio
import json
import logging
import os
import tempfile

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove
from sqlalchemy import create_engine

from .admin import audit_history, available_settings, bootstrap_owner, get_int_setting, get_setting, grant_admin, list_admins, revoke_admin, role_of, update_setting
from .broadcast import broadcast_detail, broadcasts_list, cancel_broadcast, create_broadcast
from .content import SAMPLE_PATH, apply_content, chapters_list, content_overview, delete_chapter, delete_package, delete_question, packages_list, preview_content, questions_list, read_content_csv
from .export import KIND_NAMES as EXPORT_NAMES, describe_range, export_file, parse_range
from .practice import answer_practice, start_practice, start_review
from .progress_history import exam_history, leaderboard, referral_state, register_referral, score_history, tehran_today, user_rank
from .reminders import reminder_confirmation, reminder_state, reminder_summary, set_reminder
from .review import mastery_status, mistake_book_state, user_grade
from .service import avatar_choices, clear_session, free_package, peek_session, progress, set_session, take_session
from .stats import chart_lines, progress_stats

engine = create_engine(os.environ['DATABASE_URL'], pool_pre_ping=True)
dp = Dispatcher()
ADMIN_IDS = {int(part) for part in os.environ.get('ADMIN_IDS', '').split(',') if part.strip().isdigit()}
CARD_NUMBER = os.environ.get('CARD_NUMBER', '').strip()
CARD_HOLDER = os.environ.get('CARD_HOLDER', '').strip()
ADMIN_SESSION_KINDS = ('setting', 'admin_grant', 'export_range', 'broadcast_text')


def keyboard(values):
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=value) for value in values]], resize_keyboard=True, one_time_keyboard=True)


def time_parts(seconds):
    hours, rest = divmod(max(0, int(seconds)), 3600)
    minutes, seconds = divmod(rest, 60)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}'


def local(value):
    from datetime import timezone

    if value is not None and getattr(value, 'tzinfo', None) is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def stamp(value):
    from .service import TEHRAN

    value = local(value)
    return value.astimezone(TEHRAN).strftime('%Y/%m/%d %H:%M') if value is not None else None


async def run_blocking(function, *args):
    return await asyncio.to_thread(function, *args)


def main_menu():
    return [
        [InlineKeyboardButton(text='بسته تمرینی', callback_data='start:package'), InlineKeyboardButton(text='حالت نامحدود', callback_data='start:unlimited')],
        [InlineKeyboardButton(text='مرور اشتباهات', callback_data='start:review'), InlineKeyboardButton(text='دفترچه اشتباهات', callback_data='mistakes')],
        [InlineKeyboardButton(text='وضعیت تسلط', callback_data='mastery'), InlineKeyboardButton(text='آمار پیشرفت', callback_data='stats:7')],
        [InlineKeyboardButton(text='جدول امروز', callback_data='board:today'), InlineKeyboardButton(text='جدول کلی', callback_data='board:all')],
        [InlineKeyboardButton(text='تاریخچه', callback_data='history'), InlineKeyboardButton(text='گزارش تصویری و PDF', callback_data='report:first')],
        [InlineKeyboardButton(text='یادآوری روزانه', callback_data='reminder'), InlineKeyboardButton(text='دعوت دوستان', callback_data='referral')],
        [InlineKeyboardButton(text='اشتراک و پرداخت', callback_data='subscription')],
    ]


async def show(message, state):
    """Render one state; each branch answers the user and returns."""
    step = state['step']
    if step == 'name':
        await message.answer(state.get('welcome') or 'به شیمی راد خوش آمدید. نام خود را وارد کنید:', reply_markup=ReplyKeyboardRemove())
    elif step == 'grade':
        await message.answer('پایه تحصیلی خود را انتخاب کنید:', reply_markup=keyboard(['10', '11', '12']))
    elif step == 'avatar':
        await message.answer('یک آواتار انتخاب کنید:', reply_markup=keyboard([code for code, _ in state.get('avatars') or []]))
    elif step == 'waiting':
        await message.answer('برای پایه شما هنوز ۱۰ سؤال آماده نشده است. بعداً /start را بزنید.', reply_markup=ReplyKeyboardRemove())
    elif step == 'question':
        buttons = [[InlineKeyboardButton(text=f'{number}. {text}', callback_data=f'a:{state["id"]}:{number}')] for number, text in state['options']]
        await message.answer(f'سؤال {state["position"]} از ۱۰\n\n{state["text"]}', reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'result':
        if state['has_contact']:
            markup = ReplyKeyboardRemove()
            contact_text = 'شماره تماس شما ثبت شده است.'
        else:
            markup = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text='اشتراک شماره تماس من', request_contact=True)]], resize_keyboard=True)
            contact_text = 'برای تکمیل ثبت‌نام، با دکمه زیر شماره تماس خود را ارسال کنید. این کار احراز هویت قطعی نیست.'
            if state['invalid_contact']:
                contact_text = 'فقط مخاطب حساب تلگرام خودتان را با دکمه زیر ارسال کنید. شماره دستی یا مخاطب دیگر پذیرفته نمی‌شود.\n' + contact_text
        await message.answer(f'آزمون به پایان رسید.\nپاسخ درست: {state["score"]} از ۱۰\nمدت کل، شامل وقفه‌ها: {time_parts(state["seconds"])}\nپایان به وقت تهران: {state["finished_local"]}\n\n{contact_text}', reply_markup=markup)
        await message.answer('مرحله بعد را انتخاب کنید:', reply_markup=InlineKeyboardMarkup(inline_keyboard=main_menu()))
        await message.answer('بسته رایگان پایه شما:', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='مشاهده بسته رایگان', callback_data='p:0')]]))
    elif step in ('package', 'package_empty'):
        await show_package(message, state)
    elif step in ('content_panel', 'content_grade', 'content_questions', 'content_packages', 'content_preview', 'content_error'):
        await show_content(message, state)
    elif step in ('broadcast_list', 'broadcast_detail', 'broadcast_new', 'broadcast_error'):
        await show_broadcast(message, state)
    else:
        await show_practice(message, state)


async def show_content(message, state):
    """Content panel: grade overview, chapters, questions, packages, CSV preview."""
    if state['step'] == 'content_error':
        await message.answer(state['message'], reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='مدیریت محتوا', callback_data='admin:content')]]))
        return
    if state['step'] == 'content_preview':
        summary = state['summary']
        lines = ['پیش‌نمایش فایل CSV:', f"فصل: {summary['chapter']}، سؤال: {summary['question']}، بسته: {summary['package']}، پیوند: {summary['package_question']}"]
        labels = {'chapter': 'فصل', 'question': 'سؤال', 'package': 'بسته', 'package_question': 'پیوند'}
        actions = {'create': 'ایجاد', 'update': 'به‌روزرسانی', 'link': 'پیوند', 'skip': 'بی‌تغییر'}
        for item in state['items'][:15]:
            lines.append(f"ردیف {item['number']}: {labels.get(item['kind'], item['kind'])} پایه {item['grade']} — {actions.get(item['action'], item['action'])}")
        if state['errors']:
            lines.append('\nخطاها:')
            lines.extend(f"ردیف {error['number']}: {error['message']}" for error in state['errors'][:15])
            lines.append('\nفایل تا رفع خطاها اعمال نمی‌شود.')
            buttons = [[InlineKeyboardButton(text='مدیریت محتوا', callback_data='admin:content')]]
        else:
            buttons = [[InlineKeyboardButton(text='اعمال فایل', callback_data='content:apply')], [InlineKeyboardButton(text='انصراف', callback_data='content:panel')]]
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return
    if state['step'] == 'content_grade':
        grade = state['grade']
        lines = [f'محتوای پایه {grade}:', 'فصل‌ها:']
        lines.extend(f"• {chapter['name']} — {chapter['questions']} سؤال" for chapter in state['chapters']) if state['chapters'] else lines.append('• فصلی ثبت نشده است.')
        buttons = [[InlineKeyboardButton(text=f"حذف {chapter['name']}", callback_data=f"content:del_chapter:{chapter['id']}:{grade}")] for chapter in state['chapters'][:10]]
        buttons.append([InlineKeyboardButton(text='سؤال‌های این پایه', callback_data=f'content:questions:{grade}'), InlineKeyboardButton(text='بسته‌ها', callback_data=f'content:packages:{grade}')])
        buttons.append([InlineKeyboardButton(text='بازگشت', callback_data='admin:content')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return
    if state['step'] == 'content_questions':
        grade = state['grade']
        lines = [f'سؤال‌های پایه {grade}:']
        lines.extend(f"{index}. {question['text']}" for index, question in enumerate(state['questions'], 1)) if state['questions'] else lines.append('سؤالی ثبت نشده است.')
        buttons = [[InlineKeyboardButton(text=f"حذف سؤال {question['id']}", callback_data=f"content:del_question:{question['id']}:{grade}")] for question in state['questions'][:10]]
        buttons.append([InlineKeyboardButton(text='بازگشت', callback_data=f'content:chapters:{grade}')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return
    if state['step'] == 'content_packages':
        grade = state['grade']
        lines = [f'بسته‌های پایه {grade}:']
        lines.extend(f"• {package['name']} — {package['questions']} سؤال{' (غیرفعال)' if not package['active'] else ''}" for package in state['packages']) if state['packages'] else lines.append('بسته‌ای ثبت نشده است.')
        buttons = [[InlineKeyboardButton(text=f"حذف {package['name']}", callback_data=f"content:del_package:{package['id']}:{grade}")] for package in state['packages'][:10]]
        buttons.append([InlineKeyboardButton(text='بازگشت', callback_data=f'content:chapters:{grade}')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return
    lines = ['مدیریت محتوا (سه پایه ۱۰، ۱۱ و ۱۲):']
    for row in state['rows']:
        lines.append(f"پایه {row['grade']}: {row['chapters']} فصل، {row['questions']} سؤال، {row['packages']} بسته")
    if state.get('made'):
        made = state['made']
        lines.append(f"\nآخرین اعمال: فصل {made['chapter']}، سؤال {made['question']}، بسته {made['package']}، پیوند {made['package_question']}")
    buttons = [[InlineKeyboardButton(text=f"پایه {row['grade']}", callback_data=f"content:chapters:{row['grade']}")] for row in state['rows']]
    buttons.append([InlineKeyboardButton(text='ورود CSV', callback_data='content:import'), InlineKeyboardButton(text='نمونه CSV', callback_data='content:sample')])
    buttons.append([InlineKeyboardButton(text='بازگشت', callback_data='admin:panel')])
    await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


async def show_broadcast(message, state):
    """Queued broadcasts, their progress and per-recipient results."""
    if state['step'] == 'broadcast_error':
        await message.answer(state['message'], reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='پیام‌های همگانی', callback_data='broadcast:list')]]))
        return
    if state['step'] == 'broadcast_new':
        await message.answer('متن پیام همگانی را بفرستید؛ پس از ثبت، برای همه کاربران در صف ارسال قرار می‌گیرد.', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='انصراف', callback_data='broadcast:list')]]))
        return
    if state['step'] == 'broadcast_detail':
        broadcast = state['broadcast']
        lines = [f"پیام #{broadcast['id']} — {broadcast['status_name']}", f"ارسال‌شده: {broadcast['sent']} از {broadcast['total']}، خطا: {broadcast['failed']}، در انتظار: {broadcast['pending']}", f"ثبت: {broadcast['created_local']}"]
        if broadcast['started_local']:
            lines.append(f"شروع ارسال: {broadcast['started_local']}")
        if broadcast['finished_local']:
            lines.append(f"پایان: {broadcast['finished_local']}")
        lines.append(f"\nمتن: {broadcast['text'][:200]}")
        if broadcast['deliveries']:
            lines.append('\nنتیجه گیرندگان:')
            lines.extend(f"کاربر {delivery['user_id']} — {delivery['status_name']}" + (f" — {delivery['error']}" if delivery['error'] else '') for delivery in broadcast['deliveries'])
        buttons = []
        if broadcast['status'] == 'queued':
            buttons.append([InlineKeyboardButton(text='لغو ارسال', callback_data=f"broadcast:cancel:{broadcast['id']}")])
        buttons.append([InlineKeyboardButton(text='پیام‌های همگانی', callback_data='broadcast:list')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return
    lines = ['پیام‌های همگانی:']
    if state['rows']:
        lines.extend(f"#{row['id']} — {row['status_name']} — ارسال‌شده {row['sent']} از {row['total']}، خطا {row['failed']} — {row['created_local']}" for row in state['rows'])
        buttons = [[InlineKeyboardButton(text=f"وضعیت #{row['id']}", callback_data=f"broadcast:detail:{row['id']}")] for row in state['rows'][:10]]
    else:
        lines.append('هنوز پیامی ارسال نشده است.')
        buttons = []
    buttons.append([InlineKeyboardButton(text='پیام تازه', callback_data='broadcast:new')])
    buttons.append([InlineKeyboardButton(text='بازگشت', callback_data='admin:panel')])
    await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))



async def show_package(message, state):
    if state['step'] == 'package_empty':
        await message.answer('در حال حاضر محتوایی برای بسته رایگان این پایه موجود نیست. بعداً دوباره تلاش کنید.', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='بازگشت', callback_data='home')]]))
        return
    lines = [f'بسته رایگان — سؤال {state["index"] + 1} از {state["total"]}', '', state['text'], '']
    lines.extend(f'{number}. {text}' for number, text, _ in state['options'])
    correct = next((str(number) for number, _, is_correct in state['options'] if is_correct), 'نامشخص')
    lines.append(f'\nگزینه درست: {correct}')
    buttons = []
    if state['index'] > 0:
        buttons.append(InlineKeyboardButton(text='قبلی', callback_data=f'p:{state["index"] - 1}'))
    if state['index'] + 1 < state['total']:
        buttons.append(InlineKeyboardButton(text='بعدی', callback_data=f'p:{state["index"] + 1}'))
    buttons.append(InlineKeyboardButton(text='بازگشت', callback_data='home'))
    await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=[buttons]))



async def show_practice(message, state):
    """Every remaining screen: exams, review, board, history, payment, admin, stats."""
    step = state['step']
    if step == 'practice_unavailable':
        await message.answer('در حال حاضر برای پایه شما آزمون تمرینی آماده نیست.')
    elif step == 'practice_none':
        await message.answer('آزمون فعالی نیست؛ از /start شروع کنید.', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='منوی اصلی', callback_data='home')]]))
    elif step == 'review_empty':
        await message.answer('در حال حاضر سؤال مرورنشده‌ای در دفترچه اشتباهات نیست.', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='مشاهده تسلط', callback_data='mastery')]]))
    elif step == 'mistakes':
        if state['total_open']:
            lines = [f'دفترچه اشتباهات — {min(len(state["entries"]), 20)} سؤال از {state["total_open"]} سؤال باز:']
            lines.extend(f"{index}. {entry['text']} (اشتباه: {entry['mistakes']}، درست: {entry['corrects']})" for index, entry in enumerate(state['entries'][:20], 1))
        else:
            lines = ['در حال حاضر سؤال مرورنشده‌ای در دفترچه اشتباهات نیست.']
        buttons = [[InlineKeyboardButton(text='شروع مرور', callback_data='start:review')], [InlineKeyboardButton(text='مشاهده تسلط', callback_data='mastery'), InlineKeyboardButton(text='بازگشت', callback_data='home')]]
        await message.answer('\n\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'mastery':
        buttons = [[InlineKeyboardButton(text='دفترچه اشتباهات', callback_data='mistakes'), InlineKeyboardButton(text='شروع مرور', callback_data='start:review')]]
        await message.answer(f"وضعیت تسلط پایه {state['grade']} — مسلط: {state['mastered']}، نیازمند مرور: {state['needs_review']}، دست‌نخورده: {state['untouched']} از {state['total']} سؤال.", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'board':
        title = 'جدول امروز (به وقت تهران)' if state['day'] else 'جدول کلی'
        lines = [f'{title} — امتیاز از رویدادهای ثبت‌شده:']
        lines.extend(f"{index}. {row['name']} — {row['points']} امتیاز" for index, row in enumerate(state['rows'], 1)) if state['rows'] else lines.append('هنوز امتیازی ثبت نشده است.')
        if state['rank']:
            lines.append(f"\nرتبه شما: {state['rank']}")
        buttons = [[InlineKeyboardButton(text='جدول امروز', callback_data='board:today'), InlineKeyboardButton(text='جدول کلی', callback_data='board:all')], [InlineKeyboardButton(text='بازگشت', callback_data='home')]]
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'stats':
        lines = [f"آمار {state['window']} روز گذشته (به وقت تهران):", f"امتیاز: {state['points']} — پاسخ‌ها: {state['answered']} — درست: {state['correct']}", f"دقت: {str(state['accuracy']) + '٪' if state['accuracy'] is not None else 'بدون پاسخ'}", f"روزهای فعال: {state['active_days']} از {state['window']}"]
        lines.append(f"بهترین پایه: پایه {state['best_grade']} با {state['best_grade_hits']} پاسخ درست" if state['best_grade'] else 'بهترین پایه: هنوز پاسخی ثبت نشده است.')
        lines.append(f"پرتکرارترین فصل اشتباه: {state['top_chapter']['title']} ({state['top_chapter']['mistakes']} اشتباه)" if state['top_chapter'] else 'پرتکرارترین فصل اشتباه: هنوز اشتباهی با فصل ثبت نشده است.')
        lines.append('')
        lines.extend(chart_lines(state['series']))
        buttons = [[InlineKeyboardButton(text='۷ روز', callback_data='stats:7'), InlineKeyboardButton(text='۳۰ روز', callback_data='stats:30')], [InlineKeyboardButton(text='بازگشت', callback_data='home')]]
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'history':
        if state['exams']:
            lines = ['تاریخچه آزمون‌ها (جدید به قدیم):']
            lines.extend(f"• {entry['mode_name']} — {entry['answered']} از {entry['total']}، امتیاز {entry['score']}، پایان: {entry['finished_at_local'] or 'در حال انجام'}" for entry in state['exams'])
        else:
            lines = ['هنوز آزمونی ثبت نشده است.']
        if state['scores']:
            lines.append('\nآخرین امتیازها (به وقت تهران):')
            lines.extend(f"• {score['tehran_date']} — سؤال {score['question_id']} ({score['mode_name']})" for score in state['scores'])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='بازگشت', callback_data='home')]]))
    elif step == 'referral':
        lines = [f"دعوت‌های ثبت‌شده شما: {state['invites']}"]
        if state['referred_by']:
            lines.append(f"شما با دعوت کاربر {state['referred_by']} آمده‌اید.")
        if state['link']:
            lines.append(f"لینک دعوت شما:\n{state['link']}")
        lines.append('\nارجاع پاداشی ندارد و فقط برای آمار ثبت می‌شود.')
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='بازگشت', callback_data='home')]]))
    elif step == 'subscription':
        lines = ['اشتراک شما:', f"وضعیت: {'فعال' if state['active'] else 'غیرفعال'}"]
        if state.get('plan_name'):
            lines.append(f"طرح: {state['plan_name']}")
            lines.append(f"از {state['starts_local']} تا {state['ends_local']} (تهران)")
        if state.get('pending_payment_id'):
            lines.append(f"\nدرخواست در انتظار بررسی برای {state.get('pending_plan_name', 'طرح')} ({state.get('pending_status', 'در انتظار بررسی')}).")
        buttons = [[InlineKeyboardButton(text='مشاهده طرح‌ها', callback_data='plans')], [InlineKeyboardButton(text='تاریخچه پرداخت‌ها', callback_data='my_payments')], [InlineKeyboardButton(text='بازگشت', callback_data='home')]]
        if await run_blocking(is_admin, message.chat.id):
            buttons.insert(2, [InlineKeyboardButton(text='درخواست‌های در انتظار', callback_data='pending_payments')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'subscription_plans':
        lines = ['طرح‌های فعال:']
        lines.extend(f"• {plan['name']} — {plan['duration_days']} روزه، {plan['price_toman']} تومان" for plan in state['plans']) if state['plans'] else lines.append('طرحی ثبت نشده است.')
        buttons = [[InlineKeyboardButton(text=f"انتخاب {plan['name']}", callback_data=f"plan:{plan['id']}")] for plan in state['plans']]
        buttons.append([InlineKeyboardButton(text='بازگشت', callback_data='subscription')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'payment_prompt':
        holder = f'\nبه نام: {CARD_HOLDER}' if CARD_HOLDER else ''
        await message.answer(f"مبلغ {state['price_toman']} تومان را به این کارت واریز کنید:\n{CARD_NUMBER or 'شماره کارت تنظیم نشده است'}{holder}\n\nسپس رسید (شماره پیگیری، ساعت یا چهار رقم آخر) را همین‌جا ارسال کنید.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='انصراف', callback_data='subscription')]]))
    elif step == 'payment_sent':
        await message.answer('رسید شما ثبت و در انتظار بررسی مدیر است.', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='وضعیت اشتراک', callback_data='subscription')]]))
    elif step == 'payment_history':
        lines = ['تاریخچه پرداخت‌های شما:']
        lines.extend(f"• #{payment['id']} — {payment['plan_name']} — {payment['status_name']} — {payment['created_local']}" for payment in state['payments']) if state['payments'] else lines.append('هنوز پرداختی ثبت نکرده‌اید.')
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='وضعیت اشتراک', callback_data='subscription')]]))
    elif step == 'pending_payments':
        lines = ['درخواست‌های در انتظار بررسی:']
        lines.extend(f"• #{payment['id']} — کاربر {payment['user_id']} — {payment['plan_name']} — {payment['receipt'][:60]}" for payment in state['payments']) if state['payments'] else lines.append('درخواستی در انتظار نیست.')
        buttons = [[InlineKeyboardButton(text=f"بررسی #{payment['id']}", callback_data=f"payment:{payment['id']}")] for payment in state['payments'][:10]]
        buttons.append([InlineKeyboardButton(text='بازگشت', callback_data='home')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'payment_detail':
        payment = state['payment']
        lines = [f"درخواست #{payment['id']} — کاربر {payment['user_id']}", f"طرح: {payment['plan_name']} — وضعیت: {payment['status_name']}", f"رسید: {payment['receipt']}", f"ثبت: {payment['created_local']}"]
        buttons = [[InlineKeyboardButton(text='تأیید', callback_data=f"decide:{payment['id']}:approve"), InlineKeyboardButton(text='رد', callback_data=f"decide:{payment['id']}:reject")], [InlineKeyboardButton(text='بازگشت', callback_data='pending_payments')]]
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'reminder':
        lines = ['یادآوری روزانه تمرین (به وقت تهران):', f"روشن است و هر روز ساعت {state['time']} ارسال می‌شود." if state['enabled'] else f"خاموش است. ساعت ذخیره‌شده: {state['time']}"]
        if state.get('notice'):
            lines.append(f"\n{state['notice']}")
        buttons = [[InlineKeyboardButton(text='تغییر ساعت', callback_data='reminder:time')], [InlineKeyboardButton(text='خاموش کن' if state['enabled'] else 'روشن کن', callback_data='reminder:toggle')], [InlineKeyboardButton(text='بازگشت', callback_data='home')]]
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'reminder_time':
        await message.answer('ساعت یادآوری را به وقت تهران و به شکل ۲۴ ساعته بفرستید، مانند 20:30.', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='انصراف', callback_data='reminder')]]))
    elif step == 'reminder_panel':
        await message.answer(f"یادآوری‌های امروز (وقت تهران):\nروشن: {state['enabled']} — در انتظار: {state['pending']}، ارسال‌شده: {state['sent']}، خطا: {state['failed']}", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='بازگشت', callback_data='admin:panel')]]))
    elif step == 'admin_panel':
        lines = ['پنل مدیریت:', f"نقش شما: {'مالک' if state['role'] == 'owner' else 'مدیر'}", f"برند: {state['brand_name']}"]
        buttons = [[InlineKeyboardButton(text='تنظیمات', callback_data='admin:settings')], [InlineKeyboardButton(text='مدیریت محتوا', callback_data='admin:content')], [InlineKeyboardButton(text='پیام همگانی', callback_data='broadcast:list')], [InlineKeyboardButton(text='یادآوری‌ها', callback_data='admin:reminders')], [InlineKeyboardButton(text='مدیرها', callback_data='admin:admins')], [InlineKeyboardButton(text='گزارش ممیزی', callback_data='admin:audit')], [InlineKeyboardButton(text='درخواست‌های پرداخت', callback_data='pending_payments')], [InlineKeyboardButton(text='صادرات نتایج', callback_data='admin:export')], [InlineKeyboardButton(text='بازگشت', callback_data='home')]]
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'admin_settings':
        lines = ['تنظیمات برند و قواعد:']
        lines.extend(f"• {setting['name']}: {setting['value']}" for setting in state['settings'])
        buttons = [[InlineKeyboardButton(text=f"تغییر {setting['name']}", callback_data=f"setting:{setting['key']}")] for setting in state['settings']]
        buttons.append([InlineKeyboardButton(text='بازگشت', callback_data='admin:panel')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'admin_setting':
        await message.answer(f"{state['name']} — مقدار تازه را همین‌جا بفرستید (اکنون: {state['value']})." + (f"\n{state['error']}" if state.get('error') else ''), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='انصراف', callback_data='admin:settings')]]))
    elif step == 'admin_admins':
        lines = ['مدیرها:']
        lines.extend(f"• {row['user_id']} — {'مالک' if row['role'] == 'owner' else 'مدیر'}" for row in state['admins'])
        buttons = []
        if state['role'] == 'owner':
            buttons.append([InlineKeyboardButton(text='افزودن مدیر', callback_data='admin:grant')])
            for row in state['admins']:
                if row['role'] != 'owner':
                    buttons.append([InlineKeyboardButton(text=f"حذف {row['user_id']}", callback_data=f"admin:revoke:{row['user_id']}")])
        buttons.append([InlineKeyboardButton(text='بازگشت', callback_data='admin:panel')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'admin_audit':
        lines = ['گزارش ممیزی تنظیمات (جدید به قدیم):']
        lines.extend(f"• {entry['key_name']}: {entry['old_value'] or '—'} → {entry['new_value']} — {entry['changed_by']} — {entry['changed_local']}" for entry in state['entries']) if state['entries'] else lines.append('هنوز تغییری در تنظیمات ثبت نشده است.')
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='بازگشت', callback_data='admin:panel')]]))
    elif step == 'admin_export':
        lines = ['صادرات نتایج (فقط خواندن، بدون تغییر داده):', f"بازه: {state['range_text']}"]
        if state.get('notice'):
            lines.append(f"\n{state['notice']}")
        lines.append('\nبرای تغییر بازه، آن را به شکل 2026-05-01..2026-05-07 بفرستید.')
        buttons = [[InlineKeyboardButton(text=name, callback_data=f"export:{kind}")] for kind, name in EXPORT_NAMES.items()]
        buttons.append([InlineKeyboardButton(text='تغییر بازه', callback_data='export:range')])
        buttons.append([InlineKeyboardButton(text='بازگشت', callback_data='admin:panel')])
        await message.answer('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'practice_question':
        mode_name = {'package': 'بسته‌ای', 'review': 'مرور', 'unlimited': 'نامحدود'}.get(state['mode'], state['mode'])
        header = f"آزمون {mode_name} — درست: {state['correct']}، پاسخ: {state['answered']}، امتیاز امروز: {state['points']}"
        if state['mode'] == 'unlimited':
            header += f"، جان: {state['lives']}"
        header += f"\nمدت کل، شامل وقفه‌ها: {time_parts(state['seconds'])}"
        current = state['current']
        buttons = [[InlineKeyboardButton(text=f'{number}. {text}', callback_data=f'w:{current["id"]}:{number}')] for number, text in current['options']]
        await message.answer(f"{header}\n\nسؤال {current['position']}\n\n{current['text']}", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    elif step == 'practice_result':
        mode_name = {'package': 'بسته‌ای', 'review': 'مرور', 'unlimited': 'نامحدود'}.get(state['mode'], state['mode'])
        header = f"آزمون {mode_name} — درست: {state['correct']}، پاسخ: {state['answered']}، امتیاز امروز: {state['points']}"
        if state['mode'] == 'unlimited':
            header += f"، جان: {state['lives']}"
        header += f"\nمدت کل، شامل وقفه‌ها: {time_parts(state['seconds'])}\nپایان به وقت تهران: {state['finished_local']}"
        buttons = [[InlineKeyboardButton(text='بسته تمرینی', callback_data='start:package'), InlineKeyboardButton(text='حالت نامحدود', callback_data='start:unlimited')], [InlineKeyboardButton(text='مرور اشتباهات', callback_data='start:review')], [InlineKeyboardButton(text='گزارش تصویری و PDF', callback_data=f"report:{state['exam_id']}")], [InlineKeyboardButton(text='منوی اصلی', callback_data='home')]]
        await message.answer(header, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    else:
        await message.answer('این مرحله دیگر در دسترس نیست؛ با /start ادامه دهید.', reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='منوی اصلی', callback_data='home')]]))



def is_admin(user_id):
    """ADMIN_IDS own the bot; others need a stored role."""
    from sqlalchemy.orm import Session as DbSession

    if user_id in ADMIN_IDS:
        with DbSession(engine) as session, session.begin():
            bootstrap_owner(session, user_id)
        return True
    with DbSession(engine) as session:
        return role_of(session, user_id) is not None


def admin_role(user_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return role_of(session, user_id) or ('owner' if user_id in ADMIN_IDS else None)


async def grade_or_progress(user_id):
    from sqlalchemy.orm import Session as DbSession
    from .models import User

    with DbSession(engine) as session:
        user = session.get(User, user_id)
        return user.grade if user else None


async def review_state(user_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        grade = user_grade(session, user_id)
        return mistake_book_state(session, user_id, grade) if grade else {'step': 'practice_unavailable'}


async def mastery_state(user_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        grade = user_grade(session, user_id)
        return mastery_status(session, user_id, grade) if grade else {'step': 'practice_unavailable'}


async def board_state(user_id, today_only, limit=None):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        limit = limit or get_int_setting(session, 'leaderboard_size')
        day = tehran_today() if today_only else None
        return {'step': 'board', 'day': day.isoformat() if day else None, 'rows': leaderboard(session, day=day, limit=limit), 'rank': user_rank(session, user_id, day=day)}


async def stats_state(user_id, window):
    from sqlalchemy.orm import Session as DbSession

    if window not in (7, 30):
        window = 7
    with DbSession(engine) as session:
        return progress_stats(session, user_id, window)


async def history_state(user_id):
    from sqlalchemy.orm import Session as DbSession

    mode_names = {'first': 'آزمون نخست', 'package': 'بسته‌ای', 'unlimited': 'نامحدود', 'review': 'مرور'}
    with DbSession(engine) as session:
        exams = [{'mode_name': mode_names.get(entry['mode'], entry['mode']), 'answered': entry['answered'], 'total': entry['total'], 'score': entry['score'], 'finished_at_local': stamp(entry['finished_at'])} for entry in exam_history(session, user_id)]
        scores = [{'tehran_date': score['tehran_date'].isoformat(), 'question_id': score['question_id'], 'mode_name': mode_names.get(score['mode'], score['mode'] or '—')} for score in score_history(session, user_id)]
        return {'step': 'history', 'exams': exams, 'scores': scores}


async def referral_info(user_id, bot):
    from sqlalchemy.orm import Session as DbSession

    try:
        username = (await bot.get_me()).username
    except Exception:
        username = None
    with DbSession(engine) as session:
        return referral_state(session, user_id, bot_username=username)


def subscription_info(user_id):
    from sqlalchemy.orm import Session as DbSession
    from .billing import subscription_state

    with DbSession(engine) as session:
        return subscription_state(session, user_id)


def plans_state():
    from sqlalchemy.orm import Session as DbSession
    from .billing import available_plans

    with DbSession(engine) as session:
        return {'step': 'subscription_plans', 'plans': [{'id': plan.id, 'name': plan.name, 'duration_days': plan.duration_days, 'price_toman': plan.price_toman} for plan in available_plans(session)]}


def plan_price(plan_id):
    from sqlalchemy.orm import Session as DbSession
    from .models import Plan

    with DbSession(engine) as session:
        plan = session.get(Plan, plan_id)
        return plan.price_toman if plan is not None and plan.active else None


def payment_history_state(user_id):
    from sqlalchemy.orm import Session as DbSession
    from .billing import STATUS_NAMES, user_payments
    from .models import Plan

    with DbSession(engine) as session:
        payments = []
        for payment in user_payments(session, user_id):
            plan = session.get(Plan, payment.plan_id)
            payments.append({'id': payment.id, 'plan_name': plan.name if plan else f'طرح {payment.plan_id}', 'status_name': STATUS_NAMES[payment.status], 'created_local': stamp(payment.created_at) or '—'})
        return {'step': 'payment_history', 'payments': payments}


def pending_payments_state():
    from sqlalchemy import select
    from sqlalchemy.orm import Session as DbSession
    from .models import Payment, Plan

    with DbSession(engine) as session:
        plans = {plan.id: plan.name for plan in session.scalars(select(Plan)).all()}
        rows = session.scalars(select(Payment).where(Payment.status == 'pending').order_by(Payment.id).limit(20)).all()
        return {'step': 'pending_payments', 'payments': [{'id': row.id, 'user_id': row.user_id, 'plan_name': plans.get(row.plan_id, f'طرح {row.plan_id}'), 'receipt': row.receipt_text} for row in rows]}


def payment_detail_state(payment_id):
    from sqlalchemy.orm import Session as DbSession
    from .billing import STATUS_NAMES
    from .models import Payment, Plan

    with DbSession(engine) as session:
        payment = session.get(Payment, payment_id)
        if payment is None:
            return {'step': 'pending_payments', 'payments': []}
        plan = session.get(Plan, payment.plan_id)
        return {'step': 'payment_detail', 'payment': {'id': payment.id, 'user_id': payment.user_id, 'plan_name': plan.name if plan else f'طرح {payment.plan_id}', 'status_name': STATUS_NAMES[payment.status], 'receipt': payment.receipt_text, 'created_local': stamp(payment.created_at) or '—'}}


def submit_receipt(user_id, text):
    """Turn the pending plan into one manual payment with this receipt text."""
    from sqlalchemy.orm import Session as DbSession
    from .billing import submit_payment

    pending = take_session(engine, user_id, 'receipt')
    if pending is None or not str(pending.get('data') or '').isdigit():
        return None
    with DbSession(engine) as session, session.begin():
        payment = submit_payment(session, user_id, int(pending['data']), text)
        return {'step': 'payment_sent', 'payment_id': payment.id} if payment else {'step': 'subscription', **subscription_info(user_id)}


def decide_payment_state(admin_id, payment_id, approve):
    from sqlalchemy.orm import Session as DbSession
    from .billing import decide_payment
    from .models import Payment

    with DbSession(engine) as session, session.begin():
        decided = decide_payment(session, payment_id, admin_id, approve)
        if not decided:
            return None
        payment = session.get(Payment, payment_id)
        return {'user_id': payment.user_id, 'status': payment.status}



def reminder_info(user_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return reminder_state(session, user_id)


def toggle_reminder(user_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session, session.begin():
        current = reminder_state(session, user_id)
        if set_reminder(session, user_id, not current['enabled'], current['hour'], current['minute']) is None:
            return current
    state = reminder_info(user_id)
    state['notice'] = reminder_confirmation(state)
    return state


def save_reminder_time(user_id, text):
    """Accept HH:MM (24-hour) as the daily Tehran reminder time."""
    from sqlalchemy.orm import Session as DbSession
    from .reminders import valid_time

    parts = (text or '').strip().split(':')
    try:
        hour, minute = (int(parts[0]), int(parts[1])) if len(parts) == 2 else (int(parts[0]), 0)
    except (ValueError, IndexError):
        return {'step': 'reminder_time', 'error': 'ساعت پذیرفته نشد؛ مانند 20:30 بفرستید.'}
    if not valid_time(hour, minute):
        return {'step': 'reminder_time', 'error': 'ساعت باید بین ۰ تا ۲۳ و دقیقه بین ۰ تا ۵۹ باشد.'}
    with DbSession(engine) as session, session.begin():
        current = reminder_state(session, user_id)
        if set_reminder(session, user_id, current['enabled'], hour, minute) is None:
            return {'step': 'reminder_time', 'error': 'ذخیره نشد؛ دوباره تلاش کنید.'}
    state = reminder_info(user_id)
    state['notice'] = reminder_confirmation(state)
    return state


def admin_panel_state(user_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return {'step': 'admin_panel', 'role': admin_role(user_id), 'brand_name': get_setting(session, 'brand_name')}


def admin_settings_state():
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return {'step': 'admin_settings', 'settings': available_settings(session)}


def admin_setting_state(key):
    from sqlalchemy.orm import Session as DbSession
    from .admin import KEY_NAMES

    with DbSession(engine) as session:
        return {'step': 'admin_setting', 'key': key, 'name': KEY_NAMES.get(key, key), 'value': get_setting(session, key)}


def save_setting(user_id, key, text):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session, session.begin():
        if update_setting(session, key, text, changed_by=user_id) is None:
            return {'step': 'admin_setting', 'key': key, 'name': admin_setting_state(key)['name'], 'value': get_setting(session, key), 'error': 'مقدار پذیرفته نشد؛ دوباره بفرستید.'}
        return {'step': 'admin_settings', 'settings': available_settings(session)}


def admin_admins_state(user_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return {'step': 'admin_admins', 'role': admin_role(user_id), 'admins': [{'user_id': row.user_id, 'role': row.role} for row in list_admins(session)]}


def grant_admin_state(user_id, target_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session, session.begin():
        grant_admin(session, user_id, target_id, role='admin')
    return admin_admins_state(user_id)


def revoke_admin_state(user_id, target_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session, session.begin():
        revoke_admin(session, user_id, target_id)
    return admin_admins_state(user_id)


def admin_audit_state():
    from sqlalchemy.orm import Session as DbSession
    from .admin import KEY_NAMES

    with DbSession(engine) as session:
        return {'step': 'admin_audit', 'entries': [{'key_name': KEY_NAMES.get(entry.setting_key, entry.setting_key), 'old_value': entry.old_value, 'new_value': entry.new_value, 'changed_by': entry.changed_by, 'changed_local': stamp(entry.changed_at)} for entry in audit_history(session)]}


def admin_reminder_panel():
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return reminder_summary(session)


def content_panel_state():
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return {'step': 'content_panel', 'rows': content_overview(session)}


def content_grade_state(grade):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return {'step': 'content_grade', 'grade': grade, 'chapters': chapters_list(session, grade)}


def content_questions_state(grade, chapter_id=None):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return {'step': 'content_questions', 'grade': grade, 'questions': questions_list(session, grade, chapter_id)}


def content_packages_state(grade):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return {'step': 'content_packages', 'grade': grade, 'packages': packages_list(session, grade)}


def content_delete_state(kind, target_id, grade):
    from sqlalchemy.orm import Session as DbSession

    deleter = {'question': delete_question, 'package': delete_package, 'chapter': delete_chapter}[kind]
    with DbSession(engine) as session, session.begin():
        deleted = deleter(session, target_id)
    if not deleted:
        return {'step': 'content_error', 'message': 'حذف انجام نشد؛ فصل پر از سؤال است، سؤال در آزمون قبلی آمده یا رکورد وجود ندارد.'}
    return content_packages_state(grade) if kind == 'package' else content_grade_state(grade)


def content_preview_state(user_id, path):
    """Validate the uploaded file and keep the rows for the confirm step."""
    from sqlalchemy.orm import Session as DbSession

    try:
        rows = read_content_csv(path)
    except (ValueError, OSError) as exc:
        return {'step': 'content_error', 'message': f'فایل پذیرفته نشد. {exc}'}
    with DbSession(engine) as session:
        plan = preview_content(session, rows)
    set_session(engine, user_id, 'content_rows', json.dumps(rows, ensure_ascii=False))
    return {'step': 'content_preview', 'items': plan['items'], 'errors': plan['errors'], 'summary': plan['summary']}


def apply_pending_content(user_id):
    from sqlalchemy.orm import Session as DbSession

    pending = take_session(engine, user_id, 'content_rows')
    if pending is None or not pending.get('data'):
        return {'step': 'content_error', 'message': 'فایلی در انتظار تأیید نیست؛ دوباره CSV را بفرستید.'}
    try:
        rows = json.loads(pending['data'])
    except ValueError:
        return {'step': 'content_error', 'message': 'فایل ذخیره‌شده خوانده نشد؛ دوباره CSV را بفرستید.'}
    with DbSession(engine) as session, session.begin():
        made = apply_content(session, rows)
        if made is None:
            return {'step': 'content_error', 'message': 'اعمال نشد؛ خطاهای فایل را برطرف و دوباره ارسال کنید.'}
        return {'step': 'content_panel', 'rows': content_overview(session), 'made': made}


def broadcast_list_state():
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        return {'step': 'broadcast_list', 'rows': [{**entry, 'created_local': stamp(entry['created_at'])} for entry in broadcasts_list(session)]}


def broadcast_detail_state(broadcast_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session:
        detail = broadcast_detail(session, broadcast_id)
    if detail is None:
        return {'step': 'broadcast_error', 'message': 'پیام همگانی پیدا نشد.'}
    detail.update(created_local=stamp(detail['created_at']), started_local=stamp(detail['started_at']), finished_local=stamp(detail['finished_at']))
    return {'step': 'broadcast_detail', 'broadcast': detail}


def create_broadcast_state(admin_id, text):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session, session.begin():
        created = create_broadcast(session, admin_id, text)
        if created is None:
            return {'step': 'broadcast_error', 'message': 'متن پذیرفته نشد؛ متنی بین ۱ تا ۴۰۹۶ نویسه بفرستید. برای صف ارسال دست‌کم یک کاربر لازم است.'}
        broadcast_id = created.id
    return broadcast_detail_state(broadcast_id)


def cancel_broadcast_state(broadcast_id):
    from sqlalchemy.orm import Session as DbSession

    with DbSession(engine) as session, session.begin():
        cancel_broadcast(session, broadcast_id)
    return broadcast_detail_state(broadcast_id)


EXPORT_RANGE = {}
EXPORT_NOTICE = {}


def export_range_of(user_id):
    """The admin's chosen range, or the last seven Tehran days."""
    from .export import default_range

    return EXPORT_RANGE.get(user_id) or default_range()


def admin_export_state(user_id):
    first, last = export_range_of(user_id)
    return {'step': 'admin_export', 'range_text': describe_range(first, last), 'notice': EXPORT_NOTICE.pop(user_id, None)}


def save_export_range(user_id, text):
    chosen = parse_range(text)
    if chosen is None:
        EXPORT_NOTICE[user_id] = 'بازه پذیرفته نشد؛ مانند 2026-05-01..2026-05-07 بفرستید (حداکثر ۳۶۶ روز).'
        return admin_export_state(user_id)
    EXPORT_RANGE[user_id] = chosen
    EXPORT_NOTICE[user_id] = 'بازه ذخیره شد.'
    return admin_export_state(user_id)


def export_document(user_id, kind):
    """Write one read-only export to a temporary file and return its path."""
    from sqlalchemy.orm import Session as DbSession

    first, last = export_range_of(user_id)
    with DbSession(engine) as session:
        payload = export_file(session, kind, first, last)
    directory = tempfile.mkdtemp(prefix='export-')
    path = os.path.join(directory, payload['filename'])
    with open(path, 'wb') as stream:
        stream.write(payload['content'])
    return {'path': path, 'filename': payload['filename'], 'rows': payload['rows'], 'kind_name': payload['kind_name']}


def report_files(user_id, exam_id):
    """Render one finished report into a temporary folder, or None."""
    from sqlalchemy.orm import Session as DbSession
    from .practice_models import PracticeExam
    from .report import first_report_data, report_data, write_report

    with DbSession(engine) as session:
        brand = get_setting(session, 'brand_name')
        if exam_id == 'first':
            data = first_report_data(session, user_id, brand=brand)
        else:
            exam = session.get(PracticeExam, exam_id)
            if exam is None or exam.user_id != user_id:
                return None
            data = report_data(session, exam_id, brand=brand)
    if data is None:
        return None
    directory = tempfile.mkdtemp(prefix='report-')
    return {'folder': directory, **write_report(data, directory, name=f'report-{exam_id}')}



@dp.message(CommandStart())
async def start(message: Message, bot: Bot):
    """Register, then resume the first exam; a `ref_` link records one referral."""
    from sqlalchemy.orm import Session as DbSession

    referrer = None
    parts = (message.text or '').split(maxsplit=1)
    if len(parts) == 2 and parts[1].startswith('ref_'):
        try:
            referrer = int(parts[1][4:])
        except ValueError:
            referrer = None
    state = await run_blocking(progress, engine, message.from_user.id)
    if state['step'] not in ('name', 'grade', 'avatar') and referrer not in (None, message.from_user.id):
        with DbSession(engine) as session, session.begin():
            register_referral(session, referrer, message.from_user.id)
    if state['step'] == 'name':
        with DbSession(engine) as session:
            state['welcome'] = get_setting(session, 'welcome_text')
    await show(message, state)


@dp.message(Command('help'))
async def help_command(message: Message):
    await message.answer('راهنما:\n/start شروع یا ادامه\nآزمون‌ها بدون محدودیت زمانی‌اند و مدت کل شامل وقفه‌ها گزارش می‌شود.\nبرای منو /start را بزنید.')


@dp.callback_query(F.data.startswith('a:'))
async def answer(query: CallbackQuery):
    await query.answer()
    try:
        _, item_id, position = query.data.split(':')
        selected = (int(item_id), int(position))
    except (ValueError, AttributeError):
        return
    if query.message:
        await show(query.message, await run_blocking(progress, engine, query.from_user.id, answer=selected))


@dp.message(F.contact)
async def shared_contact(message: Message):
    contact = message.contact
    state = await run_blocking(progress, engine, message.from_user.id, contact=(contact.user_id, contact.phone_number))
    await show(message, state)


@dp.callback_query(F.data == 'home')
async def home(query: CallbackQuery):
    await query.answer()
    if query.message:
        await clear_session(engine, query.from_user.id)
        await show(query.message, await run_blocking(progress, engine, query.from_user.id))


@dp.callback_query(F.data.startswith('p:'))
async def package_answer(query: CallbackQuery):
    await query.answer()
    try:
        index = int(query.data[2:])
    except ValueError:
        return
    if query.message:
        state = await run_blocking(free_package, engine, query.from_user.id, index)
        await show(query.message, state or await run_blocking(progress, engine, query.from_user.id))


@dp.callback_query(F.data.in_({'start:package', 'start:unlimited', 'start:review'}))
async def start_exam(query: CallbackQuery):
    await query.answer()
    if not query.message or not query.from_user:
        return
    grade = await run_blocking(grade_or_progress, query.from_user.id)
    await clear_session(engine, query.from_user.id)
    if query.data == 'start:review':
        state = await run_blocking(start_review, engine, query.from_user.id, grade)
    else:
        mode = 'package' if query.data == 'start:package' else 'unlimited'
        state = await run_blocking(start_practice, engine, query.from_user.id, grade, mode)
    await show(query.message, state)


@dp.callback_query(F.data.startswith('w:'))
async def exam_answer(query: CallbackQuery):
    await query.answer()
    try:
        _, snapshot_id, position = query.data.split(':')
        selected = (int(snapshot_id), int(position))
    except (ValueError, AttributeError):
        return
    if query.message:
        await show(query.message, await run_blocking(answer_practice, engine, query.from_user.id, *selected))


@dp.callback_query(F.data == 'mistakes')
async def show_mistakes(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await show(query.message, await run_blocking(review_state, query.from_user.id))


@dp.callback_query(F.data == 'mastery')
async def show_mastery(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await show(query.message, await run_blocking(mastery_state, query.from_user.id))


@dp.callback_query(F.data.in_({'board:today', 'board:all'}))
async def show_board(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await show(query.message, await run_blocking(board_state, query.from_user.id, query.data == 'board:today'))


@dp.callback_query(F.data.startswith('stats:'))
async def show_stats(query: CallbackQuery):
    await query.answer()
    try:
        window = int(query.data.split(':', 1)[1])
    except ValueError:
        return
    if query.message and query.from_user:
        await show(query.message, await run_blocking(stats_state, query.from_user.id, window))


@dp.callback_query(F.data == 'history')
async def show_history(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await show(query.message, await run_blocking(history_state, query.from_user.id))


@dp.callback_query(F.data == 'referral')
async def show_referral(query: CallbackQuery, bot: Bot):
    await query.answer()
    if query.message and query.from_user:
        await show(query.message, await run_blocking(referral_info, query.from_user.id, bot))


@dp.callback_query(F.data.startswith('report:'))
async def exam_report(query: CallbackQuery):
    await query.answer()
    if not query.message or not query.from_user:
        return
    raw = query.data.split(':', 1)[1]
    try:
        exam_id = 'first' if raw == 'first' else int(raw)
    except ValueError:
        return
    files = await run_blocking(report_files, query.from_user.id, exam_id)
    if files is None:
        await query.message.answer('گزارش فقط برای آزمون تمام‌شده خودتان آماده می‌شود.')
        return
    try:
        await query.message.answer_photo(FSInputFile(files['image'], filename=f'report-{exam_id}.png'))
        await query.message.answer_document(FSInputFile(files['pdf'], filename=f'report-{exam_id}.pdf'))
    finally:
        for path in (files['image'], files['pdf']):
            try:
                os.remove(path)
            except OSError:
                pass
        try:
            os.rmdir(files['folder'])
        except OSError:
            pass


@dp.callback_query(F.data == 'subscription')
async def show_subscription(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await clear_session(engine, query.from_user.id)
        await show(query.message, await run_blocking(subscription_info, query.from_user.id))


@dp.callback_query(F.data == 'plans')
async def show_plans(query: CallbackQuery):
    await query.answer()
    if query.message:
        await show(query.message, await run_blocking(plans_state))


@dp.callback_query(F.data == 'my_payments')
async def show_my_payments(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await show(query.message, await run_blocking(payment_history_state, query.from_user.id))


@dp.callback_query(F.data == 'pending_payments')
async def show_pending_payments(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(pending_payments_state))


@dp.callback_query(F.data.startswith('payment:'))
async def show_payment(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(payment_detail_state, int(query.data.split(':', 1)[1])))


@dp.callback_query(F.data.startswith('decide:'))
async def decide_payment(query: CallbackQuery, bot: Bot):
    await query.answer()
    if not query.message or not query.from_user or not await run_blocking(is_admin, query.from_user.id):
        return
    try:
        _, payment_id, decision = query.data.split(':')
        payment_id, approve = int(payment_id), decision == 'approve'
    except ValueError:
        return
    outcome = await run_blocking(decide_payment_state, query.from_user.id, payment_id, approve)
    await show(query.message, await run_blocking(payment_detail_state, payment_id))
    if outcome:
        text = 'پرداخت شما تأیید و اشتراک فعال شد.' if outcome['status'] == 'approved' else 'پرداخت شما رد شد؛ در صورت نیاز دوباره ارسال کنید.'
        try:
            await bot.send_message(outcome['user_id'], text)
        except Exception:
            logging.warning('could not notify user %s about payment %s', outcome['user_id'], payment_id)


@dp.callback_query(F.data == 'reminder')
async def show_reminder(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await clear_session(engine, query.from_user.id)
        await show(query.message, await run_blocking(reminder_info, query.from_user.id))


@dp.callback_query(F.data == 'reminder:time')
async def reminder_time(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await run_blocking(set_session, engine, query.from_user.id, 'reminder_time')
        await show(query.message, {'step': 'reminder_time'})


@dp.callback_query(F.data == 'reminder:toggle')
async def reminder_toggle(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user:
        await clear_session(engine, query.from_user.id)
        await show(query.message, await run_blocking(toggle_reminder, query.from_user.id))



@dp.callback_query(F.data == 'admin')
async def admin_entry(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and (await run_blocking(admin_role, query.from_user.id)):
        await show(query.message, await run_blocking(admin_panel_state, query.from_user.id))


@dp.callback_query(F.data == 'admin:panel')
async def admin_panel(query: CallbackQuery):
    await admin_entry(query)


@dp.callback_query(F.data == 'admin:settings')
async def admin_settings(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(admin_settings_state))


@dp.callback_query(F.data.startswith('setting:'))
async def admin_setting(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        key = query.data.split(':', 1)[1]
        await run_blocking(set_session, engine, query.from_user.id, 'setting', key)
        await show(query.message, await run_blocking(admin_setting_state, key))


@dp.callback_query(F.data == 'admin:admins')
async def admin_admins(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(admin_admins_state, query.from_user.id))


@dp.callback_query(F.data == 'admin:audit')
async def admin_audit(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(admin_audit_state))


@dp.callback_query(F.data == 'admin:reminders')
async def admin_reminders(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(admin_reminder_panel))


@dp.callback_query(F.data == 'admin:grant')
async def admin_grant(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await run_blocking(set_session, engine, query.from_user.id, 'admin_grant')
        await query.message.answer('شناسه عددی کاربر را برای مدیر شدن بفرستید.')


@dp.callback_query(F.data.startswith('admin:revoke:'))
async def admin_revoke(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        target = int(query.data.rsplit(':', 1)[1])
        await show(query.message, await run_blocking(revoke_admin_state, query.from_user.id, target))


@dp.callback_query(F.data == 'admin:content')
async def admin_content(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await clear_session(engine, query.from_user.id)
        await show(query.message, await run_blocking(content_panel_state))


@dp.callback_query(F.data.startswith('content:chapters:'))
async def content_chapters(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(content_grade_state, int(query.data.rsplit(':', 1)[1])))


@dp.callback_query(F.data.startswith('content:questions:'))
async def content_questions(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        parts = query.data.split(':')
        await show(query.message, await run_blocking(content_questions_state, int(parts[2]), int(parts[3]) if len(parts) > 3 else None))


@dp.callback_query(F.data.startswith('content:packages:'))
async def content_packages(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(content_packages_state, int(query.data.rsplit(':', 1)[1])))


@dp.callback_query(F.data.startswith('content:del_'))
async def content_delete(query: CallbackQuery):
    await query.answer()
    if not query.message or not query.from_user or not await run_blocking(is_admin, query.from_user.id):
        return
    parts = query.data.split(':')
    kind = {'del_question': 'question', 'del_package': 'package', 'del_chapter': 'chapter'}[parts[1]]
    await show(query.message, await run_blocking(content_delete_state, kind, int(parts[2]), int(parts[3])))


@dp.callback_query(F.data == 'content:import')
async def content_import(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await query.message.answer('فایل CSV را همین‌جا بفرستید. نمونه را با دکمه «نمونه CSV» بگیرید و پیش از اعمال، پیش‌نمایش را تأیید کنید.')


@dp.callback_query(F.data == 'content:sample')
async def content_sample(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await query.message.answer_document(FSInputFile(SAMPLE_PATH, filename='content-sample.csv'))


@dp.callback_query(F.data == 'content:panel')
async def content_panel(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await clear_session(engine, query.from_user.id)
        await show(query.message, await run_blocking(content_panel_state))


@dp.callback_query(F.data == 'content:apply')
async def content_apply(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(apply_pending_content, query.from_user.id))


@dp.message(F.document)
async def content_file(message: Message, bot: Bot):
    if not message.from_user or not await run_blocking(is_admin, message.from_user.id):
        await message.answer('ورود فایل محتوا فقط برای مدیرهاست.')
        return
    if not (message.document.file_name or '').lower().endswith('.csv'):
        await message.answer('فقط فایل CSV پذیرفته می‌شود.')
        return
    path = os.path.join(tempfile.gettempdir(), f"content-{message.from_user.id}-{message.document.file_unique_id}.csv")
    await bot.download(message.document, destination=path)
    try:
        state = await run_blocking(content_preview_state, message.from_user.id, path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    await show(message, state)


@dp.callback_query(F.data == 'broadcast:list')
async def broadcast_list_query(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await clear_session(engine, query.from_user.id)
        await show(query.message, await run_blocking(broadcast_list_state))


@dp.callback_query(F.data == 'broadcast:new')
async def broadcast_new(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await run_blocking(set_session, engine, query.from_user.id, 'broadcast_text')
        await show(query.message, {'step': 'broadcast_new'})


@dp.callback_query(F.data.startswith('broadcast:detail:'))
async def broadcast_detail_query(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(broadcast_detail_state, int(query.data.rsplit(':', 1)[1])))


@dp.callback_query(F.data.startswith('broadcast:cancel:'))
async def broadcast_cancel(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await show(query.message, await run_blocking(cancel_broadcast_state, int(query.data.rsplit(':', 1)[1])))


@dp.callback_query(F.data == 'admin:export')
async def admin_export(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await clear_session(engine, query.from_user.id)
        await show(query.message, await run_blocking(admin_export_state, query.from_user.id))


@dp.callback_query(F.data == 'export:range')
async def export_range(query: CallbackQuery):
    await query.answer()
    if query.message and query.from_user and await run_blocking(is_admin, query.from_user.id):
        await run_blocking(set_session, engine, query.from_user.id, 'export_range')
        await query.message.answer('بازه را به وقت تهران بفرستید، مانند 2026-05-01..2026-05-07 یا یک روز 2026-05-01.')


@dp.callback_query(F.data.startswith('export:'))
async def export_kind(query: CallbackQuery):
    await query.answer()
    if not query.message or not query.from_user or not await run_blocking(is_admin, query.from_user.id):
        return
    kind = query.data.split(':', 1)[1]
    if kind not in EXPORT_NAMES:
        return
    payload = await run_blocking(export_document, query.from_user.id, kind)
    try:
        await query.message.answer_document(FSInputFile(payload['path'], filename=payload['filename']))
        await query.message.answer(f"فایل {payload['kind_name']} با {payload['rows']} ردیف ارسال شد.")
    finally:
        try:
            os.remove(payload['path'])
            os.rmdir(os.path.dirname(payload['path']))
        except OSError:
            pass



@dp.callback_query(F.data.startswith('plan:'))
async def choose_plan(query: CallbackQuery):
    await query.answer()
    if not query.message or not query.from_user:
        return
    try:
        plan_id = int(query.data.split(':', 1)[1])
    except ValueError:
        return
    price = await run_blocking(plan_price, plan_id)
    if price is None:
        await show(query.message, await run_blocking(plans_state))
        return
    await run_blocking(set_session, engine, query.from_user.id, 'receipt', str(plan_id))
    await show(query.message, {'step': 'payment_prompt', 'price_toman': price})


@dp.message(F.text)
async def free_text(message: Message):
    """Route free text: a persisted pending prompt first, then registration."""
    user_id = message.from_user.id
    pending = await run_blocking(peek_session, engine, user_id)
    kind = pending['kind'] if pending else None
    if kind in ADMIN_SESSION_KINDS and not await run_blocking(is_admin, user_id):
        await run_blocking(clear_session, engine, user_id)
        kind = None
    if kind == 'reminder_time':
        state = await run_blocking(save_reminder_time, user_id, message.text)
        if state['step'] == 'reminder_time':
            await message.answer(state['error'])
            await show(message, state)
            return
        await run_blocking(clear_session, engine, user_id)
        await show(message, state)
        return
    if kind == 'receipt':
        state = await run_blocking(submit_receipt, user_id, message.text)
        if state is not None:
            await show(message, state)
            return
    if kind == 'broadcast_text':
        await run_blocking(clear_session, engine, user_id)
        await show(message, await run_blocking(create_broadcast_state, user_id, message.text))
        return
    if kind == 'setting':
        await run_blocking(clear_session, engine, user_id)
        await show(message, await run_blocking(save_setting, user_id, pending['data'], message.text))
        return
    if kind == 'export_range':
        await run_blocking(clear_session, engine, user_id)
        await show(message, await run_blocking(save_export_range, user_id, message.text))
        return
    if kind == 'admin_grant':
        await run_blocking(clear_session, engine, user_id)
        try:
            target = int(message.text.strip())
        except ValueError:
            target = None
        if target is not None and target > 0:
            await show(message, await run_blocking(grant_admin_state, user_id, target))
            return
        await show(message, await run_blocking(admin_admins_state, user_id))
        return
    state = await run_blocking(progress, engine, user_id, text=message.text)
    if state['step'] == 'name':
        from sqlalchemy.orm import Session as DbSession

        with DbSession(engine) as session:
            state['welcome'] = get_setting(session, 'welcome_text')
    if state['step'] == 'question' and state.get('just_registered'):
        await message.answer('ثبت‌نام کامل شد. آزمون زمان‌سنج ندارد.', reply_markup=ReplyKeyboardRemove())
    await show(message, state)


async def main():
    bot = Bot(os.environ['BOT_TOKEN'])
    await bot.set_my_commands([{'command': 'start', 'description': 'شروع یا ادامه'}, {'command': 'help', 'description': 'راهنما'}])
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        engine.dispose()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
