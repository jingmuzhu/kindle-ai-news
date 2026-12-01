
from PIL import Image, ImageDraw, ImageFont
from datetime import datetime
from pathlib import Path
from functools import lru_cache

import argparse
import os
import time
import ai_news_reader


# =========================
# 1. 基础配置
# =========================

VERSION = "V0.7.0"

W, H = 1072, 1448

BASE_DIR = Path(__file__).resolve().parent

OUTPUT = BASE_DIR / "dashboard.png"
TEMP = BASE_DIR / "dashboard_temp.png"

WINDOWS_FONT_DIR = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
NOTO_FONT_DIR = Path("/usr/share/fonts/opentype/noto")

# 页面边距
MARGIN = 24
TOP_MARGIN = 20
BOTTOM_MARGIN = 16

# 新闻轮播
PAGE_INTERVAL = 60
NEWS_PER_PAGE = 12

START_TIME = time.monotonic()

WEEKDAYS = [
    "星期一", "星期二", "星期三",
    "星期四", "星期五", "星期六", "星期日"
]

# 字体大小
HEADER_SIZE = 40
DATE_SIZE = 32
CATEGORY_SIZE = 48
PAGE_NUMBER_SIZE = 30

TITLE_SIZE = 42
META_SIZE = 27
NUMBER_SIZE = 30
FOOTER_SIZE = 24

# 页面布局
HEADER_LINE_Y = 78
CATEGORY_Y = 120

CONTENT_TOP = 172
CONTENT_BOTTOM = 1376

FOOTER_LINE_Y = 1392
FOOTER_Y = 1418

# 新闻布局
TITLE_X = 82
TITLE_LINE_HEIGHT = 48

TITLE_META_GAP = 5
META_HEIGHT = 35
SEPARATOR_GAP = 10
ITEM_GAP = 12

MAX_TITLE_LINES = 3


# =========================
# 2. 字体管理
# =========================

@lru_cache(maxsize=32)
def font(size, bold=False):

    setting = "KINDLE_FONT_BOLD" if bold else "KINDLE_FONT"
    override = os.environ.get(setting)
    index = 0
    if override:
        path = Path(override).expanduser()
    elif os.name == "nt":
        path = WINDOWS_FONT_DIR / ("msyhbd.ttc" if bold else "msyh.ttc")
    else:
        path = NOTO_FONT_DIR / (
            "NotoSansCJK-Bold.ttc" if bold else "NotoSansCJK-Regular.ttc"
        )
        index = 2  # Simplified Chinese face in Ubuntu's Noto Sans CJK collections.

    try:
        return ImageFont.truetype(str(path), size, index=index)
    except OSError as error:
        raise OSError(f"无法加载字体 {path}，请安装中文字体或设置 {setting}。") from error


# =========================
# 3. 自适应文字换行
# =========================

def wrap_text(
    draw,
    text,
    text_font,
    max_width,
    max_lines=3
):

    text = " ".join(str(text or "").split())

    if not text:
        return [""]

    lines = []
    line = ""

    for char in text:

        candidate = line + char

        width = draw.textlength(
            candidate,
            font=text_font
        )

        if width <= max_width:

            line = candidate

        else:

            if line:
                lines.append(line)

            line = char

    if line:
        lines.append(line)

    # 超出最大行数时添加省略号
    if len(lines) > max_lines:

        lines = lines[:max_lines]
        last = lines[-1]

        while last and draw.textlength(
            last + "…",
            font=text_font
        ) > max_width:

            last = last[:-1]

        lines[-1] = last + "…"

    return lines


# =========================
# 4. 新闻分类轮播
# =========================

def get_current_page(categories):

    if not categories:
        return None, 0, 0

    elapsed = time.monotonic() - START_TIME

    page_index = (
        int(elapsed // PAGE_INTERVAL)
        % len(categories)
    )

    return (
        categories[page_index],
        page_index + 1,
        len(categories)
    )


# =========================
# 5. 日期格式
# =========================

def format_date(dt):

    return (
        f"{dt.year}年"
        f"{dt.month}月"
        f"{dt.day}日"
    )


def format_published(value):

    if not value:
        return "发布日期未知"

    try:

        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

        dt = dt.astimezone()

        return format_date(dt)

    except (ValueError, TypeError, AttributeError):

        return "发布日期未知"


# =========================
# 6. 紧凑型标题栏
# =========================

def draw_header(draw, now):

    draw.text(
        (MARGIN, 43),
        "每日资讯",
        font=font(HEADER_SIZE, True),
        fill=0,
        anchor="lm"
    )

    date_text = (
        format_date(now)
        + "  "
        + WEEKDAYS[now.weekday()]
    )

    draw.text(
        (W - MARGIN, 43),
        date_text,
        font=font(DATE_SIZE),
        fill=0,
        anchor="rm"
    )

    draw.line(
        (
            MARGIN,
            HEADER_LINE_Y,
            W - MARGIN,
            HEADER_LINE_Y
        ),
        fill=0,
        width=4
    )


# =========================
# 7. 新闻分类标题
# =========================

def draw_category(
    draw,
    category,
    page,
    total_pages
):

    draw.text(
        (MARGIN, CATEGORY_Y),
        category or "新闻资讯",
        font=font(CATEGORY_SIZE, True),
        fill=0,
        anchor="lm"
    )

    draw.text(
        (W - MARGIN, CATEGORY_Y),
        f"{page:02d} / {total_pages:02d}",
        font=font(PAGE_NUMBER_SIZE),
        fill=60,
        anchor="rm"
    )


# =========================
# 8. 动态新闻排版
# =========================

def draw_news(draw, articles):

    title_font = font(TITLE_SIZE, True)
    meta_font = font(META_SIZE)
    number_font = font(NUMBER_SIZE, True)

    max_width = W - MARGIN - TITLE_X

    y = CONTENT_TOP

    displayed = 0

    for article in articles:

        # 按真实像素宽度换行
        lines = wrap_text(
            draw,
            article["title"],
            title_font,
            max_width,
            max_lines=MAX_TITLE_LINES
        )

        # 根据标题实际行数计算高度
        title_height = (
            len(lines) * TITLE_LINE_HEIGHT
        )

        meta_y = (
            y
            + title_height
            + TITLE_META_GAP
        )

        separator_y = (
            meta_y
            + META_HEIGHT
            + SEPARATOR_GAP
        )

        next_y = (
            separator_y
            + ITEM_GAP
        )

        # 防止下一条新闻超出正文区域
        if separator_y > CONTENT_BOTTOM:
            break

        displayed += 1

        # 新闻序号
        draw.text(
            (MARGIN, y),
            f"{displayed:02d}",
            font=number_font,
            fill=40,
            anchor="lt"
        )

        # 新闻标题
        for index, line in enumerate(lines):

            draw.text(
                (
                    TITLE_X,
                    y + index * TITLE_LINE_HEIGHT
                ),
                line,
                font=title_font,
                fill=0,
                anchor="lt"
            )

        # 新闻来源及发布日期
        published = format_published(
            article.get("published_at")
        )

        meta_text = (
            str(article.get("source") or "未知来源")
            + "  ·  "
            + published
        )

        meta_lines = wrap_text(
            draw,
            meta_text,
            meta_font,
            max_width,
            max_lines=1
        )

        draw.text(
            (TITLE_X, meta_y),
            meta_lines[0],
            font=meta_font,
            fill=80,
            anchor="lt"
        )

        # 新闻分隔线
        draw.line(
            (
                MARGIN,
                separator_y,
                W - MARGIN,
                separator_y
            ),
            fill=190,
            width=2
        )

        y = next_y

    return displayed


# =========================
# 9. 极简页脚
# =========================

def draw_footer(
    draw,
    displayed,
    page,
    total_pages,
    snapshot_time
):

    draw.line(
        (
            MARGIN,
            FOOTER_LINE_Y,
            W - MARGIN,
            FOOTER_LINE_Y
        ),
        fill=0,
        width=3
    )

    draw.text(
        (MARGIN, FOOTER_Y),
        f"精选 · {displayed} 条 · 数据 {snapshot_time}",
        font=font(FOOTER_SIZE),
        fill=70,
        anchor="lm"
    )

    draw.text(
        (W - MARGIN, FOOTER_Y),
        f"{page:02d} / {total_pages:02d}",
        font=font(FOOTER_SIZE),
        fill=70,
        anchor="rm"
    )


# =========================
# 10. Dashboard 图片生成
# =========================

def generate_dashboard():

    now = datetime.now()

    dashboard = ai_news_reader.load_dashboard()

    pages = dashboard["pages"]

    category, page, total_pages = (
        get_current_page(list(pages))
    )

    snapshot_time = datetime.fromisoformat(
        dashboard["as_of_utc"]
    ).astimezone().strftime("%m-%d %H:%M")

    # 8位灰度图，白色背景
    img = Image.new("L", (W, H), 255)

    draw = ImageDraw.Draw(img)

    draw_header(draw, now)

    draw_category(
        draw,
        category,
        page,
        total_pages
    )

    displayed = 0

    if category:

        articles = pages[category]

        displayed = draw_news(
            draw,
            articles
        )

    else:

        draw.text(
            (W // 2, H // 2),
            "等待新闻采集",
            font=font(48),
            fill=0,
            anchor="mm"
        )

    draw_footer(
        draw,
        displayed,
        page,
        total_pages,
        snapshot_time
    )

    # 原子替换，防止HTTP读取到不完整图片
    img.save(TEMP)

    os.replace(TEMP, OUTPUT)

    print(
        f"[{now:%Y-%m-%d %H:%M:%S}] "
        f"Dashboard updated | "
        f"{category} | "
        f"Page {page}/{total_pages} | "
        f"News: {displayed}",
        flush=True
    )


# =========================
# 11. 主循环
# =========================

def main():

    print(
        f"Kindle News Dashboard {VERSION} started",
        flush=True
    )

    while True:

        try:

            generate_dashboard()

        except Exception as e:

            print(
                f"[Error] {e}",
                flush=True
            )

        time.sleep(
            60 - time.time() % 60
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="渲染 Kindle 灰度新闻看板")
    parser.add_argument("--once", action="store_true", help="渲染一次后退出")
    if parser.parse_args().once:
        generate_dashboard()
    else:
        main()
