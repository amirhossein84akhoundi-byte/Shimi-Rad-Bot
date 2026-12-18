"""Persian result report as an image and a PDF.

The card uses Vazirmatn and the project palette (#F7F8FA, #172B4D, #4C9AFF,
#0CBC8D). Every time is Tehran local and the total duration runs from start to
finish, so pauses inside the exam are part of it. The PDF is the same card
printed on one page, which keeps Persian letters shaped exactly as on the image.
"""
from datetime import timezone
from functools import lru_cache
from pathlib import Path

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select

from .practice_models import PracticeExam
from .service import TEHRAN

BACKGROUND = '#F7F8FA'
INK = '#172B4D'
ACCENT = '#4C9AFF'
SUCCESS = '#0CBC8D'
CANVAS = (900, 1200)
MARGIN = 56
FONT_DIR = Path(__file__).resolve().parent / 'assets'
MODE_NAMES = {'package': 'بسته تمرینی', 'unlimited': 'نامحدود', 'review': 'مرور'}
DURATION_LABEL = 'مدت کل (شامل وقفه‌ها)'


@lru_cache(maxsize=32)
def load_font(size, bold=False):
    name = 'Vazirmatn-Bold.ttf' if bold else 'Vazirmatn-Regular.ttf'
    return ImageFont.truetype(str(FONT_DIR / name), size)


def shape(text):
    """Join Persian letters and put them in drawing order for a flat canvas."""
    return get_display(arabic_reshaper.reshape(str(text)))


def aware(value):
    if value is not None and getattr(value, 'tzinfo', None) is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def duration_text(seconds):
    hours, rest = divmod(max(0, int(seconds)), 3600)
    minutes, seconds = divmod(rest, 60)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}'


def report_data(session, exam_id, brand='شیمی راد'):
    """Numbers and Persian labels of one finished practice exam; None until it is finished."""
    exam = session.get(PracticeExam, exam_id)
    if exam is None or exam.finished_at is None:
        return None
    return _data(brand=brand, mode_name=MODE_NAMES.get(exam.mode, exam.mode), started=exam.started_at, finished=exam.finished_at, answered=exam.answered, correct=exam.correct, total=len(exam.snapshots), points=exam.points, lives=exam.lives if exam.mode == 'unlimited' else None, exam_id=exam.id)


def first_report_data(session, user_id, brand='شیمی راد'):
    """Same card for the registration exam, which stores its questions in exam items."""
    from .models import Exam

    exam = session.scalar(select(Exam).where(Exam.user_id == user_id, Exam.finished_at.is_not(None)).order_by(Exam.id.desc()).limit(1))
    if exam is None or exam.finished_at is None:
        return None
    answered = sum(1 for item in exam.items if item.selected_position is not None)
    correct = sum(1 for item in exam.items if any(option.position == item.selected_position and option.is_correct for option in item.options))
    return _data(brand=brand, mode_name='آزمون نخست', started=exam.started_at, finished=exam.finished_at, answered=answered, correct=correct, total=len(exam.items), points=correct, lives=None, exam_id='first')


def _data(brand, mode_name, started, finished, answered, correct, total, points, lives, exam_id):
    started, finished = aware(started), aware(finished)
    seconds = max(0, int((finished - started).total_seconds()))
    rows = [
        ('شروع', started.astimezone(TEHRAN).strftime('%Y/%m/%d %H:%M')),
        ('پایان', finished.astimezone(TEHRAN).strftime('%Y/%m/%d %H:%M')),
        (DURATION_LABEL, duration_text(seconds)),
        ('پاسخ‌ها', f'{answered} از {total}'),
        ('امتیاز', str(points)),
    ]
    if lives is not None:
        rows.append(('جان باقی‌مانده', str(lives)))
    return {'exam_id': exam_id, 'brand': brand, 'mode_name': mode_name, 'correct': correct, 'answered': answered, 'total': total, 'points': points, 'lives': lives, 'duration_seconds': seconds, 'duration_text': duration_text(seconds), 'started_local': rows[0][1], 'finished_local': rows[1][1], 'rows': rows}


def draw_report(data, size=CANVAS):
    """One flat card with the brand, the score and the result rows."""
    width, height = size
    right = width - MARGIN
    image = Image.new('RGB', size, BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.text((right, MARGIN), shape(data['brand']), font=load_font(34, True), fill=INK, anchor='ra')
    draw.line([MARGIN, MARGIN + 58, right, MARGIN + 58], fill=ACCENT, width=2)
    draw.text((right, MARGIN + 78), shape('گزارش نتیجه آزمون'), font=load_font(40, True), fill=INK, anchor='ra')
    draw.text((right, MARGIN + 140), shape(data['mode_name']), font=load_font(26), fill=INK, anchor='ra')
    top = MARGIN + 196
    draw.rounded_rectangle([MARGIN, top, right, top + 190], radius=28, outline=ACCENT, width=3)
    center = (MARGIN + right) / 2
    draw.text((center, top + 50), shape('پاسخ درست'), font=load_font(24), fill=INK, anchor='mm')
    draw.text((center, top + 120), shape(f"{data['correct']} از {data['answered']}"), font=load_font(72, True), fill=SUCCESS, anchor='mm')
    y = top + 244
    for label, value in data['rows']:
        label_text, value_text = shape(f'{label}:'), shape(value)
        draw.text((right, y), label_text, font=load_font(26), fill=INK, anchor='ra')
        offset = draw.textlength(label_text, font=load_font(26))
        draw.text((right - offset - 16, y), value_text, font=load_font(26, True), fill=ACCENT, anchor='ra')
        y += 54
    draw.line([MARGIN, height - MARGIN - 54, right, height - MARGIN - 54], fill=ACCENT, width=2)
    draw.text((center, height - MARGIN - 30), shape('زمان‌ها به وقت تهران؛ مدت کل شامل وقفه‌ها است.'), font=load_font(20), fill=INK, anchor='mm')
    return image


def render_image(data, path, size=CANVAS):
    draw_report(data, size).save(path, 'PNG')
    return path


def render_pdf(data, path, size=CANVAS):
    draw_report(data, size).save(path, 'PDF', resolution=150.0)
    return path


def write_report(data, directory, name='report'):
    """Write the image and the PDF of one report into directory."""
    directory = Path(directory)
    image_path = directory / f'{name}.png'
    pdf_path = directory / f'{name}.pdf'
    render_image(data, image_path)
    render_pdf(data, pdf_path)
    return {'image': str(image_path), 'pdf': str(pdf_path)}
