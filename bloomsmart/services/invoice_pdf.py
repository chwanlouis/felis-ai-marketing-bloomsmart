from datetime import datetime
from decimal import Decimal
from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from models.order import OrderModel
from models.user import UserModel


_FONT_NAME = "STSong-Light"
pdfmetrics.registerFont(UnicodeCIDFont(_FONT_NAME))


def _text(value: object) -> str:
    return escape(str(value or "").strip())


def _money(value: object) -> str:
    return f"${Decimal(str(value or 0)).quantize(Decimal('0.01')):,.2f}"


def build_invoice_pdf(order: OrderModel, customer: UserModel) -> bytes:
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Invoice {order.order_id}",
        author="成俊食品有限公司",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "InvoiceTitle",
        parent=styles["Title"],
        fontName=_FONT_NAME,
        fontSize=20,
        textColor=colors.HexColor("#991b1b"),
        alignment=1,
        spaceAfter=8 * mm,
    )
    body_style = ParagraphStyle(
        "InvoiceBody",
        parent=styles["Normal"],
        fontName=_FONT_NAME,
        fontSize=9,
        leading=14,
    )
    table_style = TableStyle(
        [
            ("FONTNAME", (0, 0), (-1, -1), _FONT_NAME),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fee2e2")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#7f1d1d")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]
    )

    data: list[list[object]] = [
        [
            Paragraph("產品", body_style),
            Paragraph("數量 / 重量", body_style),
            Paragraph("單價", body_style),
            Paragraph("金額", body_style),
        ]
    ]
    for item in order.items:
        quantity = item.get("actual_weight")
        quantity_unit = str(item.get("weight_unit", "") or "")
        if quantity is None:
            quantity = item.get("quantity", "")
            quantity_unit = ""
        quantity_display = f"{_text(quantity)} {_text(quantity_unit)}".strip()
        data.append(
            [
                Paragraph(_text(item.get("name", "未命名產品")), body_style),
                Paragraph(quantity_display, body_style),
                Paragraph(_money(item.get("unit_price", 0)), body_style),
                Paragraph(_money(item.get("line_total", 0)), body_style),
            ]
        )

    story = [
        Paragraph("成俊食品有限公司　發票 / INVOICE", title_style),
        Paragraph(f"發票編號：{_text(order.order_id)}", body_style),
        Paragraph(
            f"日期：{datetime.fromtimestamp(order.created_at).strftime('%Y-%m-%d')}",
            body_style,
        ),
        Paragraph(f"客戶：{_text(customer.username)}", body_style),
        Spacer(1, 8 * mm),
    ]
    table = Table(data, colWidths=[72 * mm, 38 * mm, 35 * mm, 35 * mm], repeatRows=1)
    table.setStyle(table_style)
    story.extend(
        [
            table,
            Spacer(1, 6 * mm),
            Paragraph(f"<b>總額：{_money(order.total)}</b>", body_style),
        ]
    )
    document.build(story)
    return buffer.getvalue()
