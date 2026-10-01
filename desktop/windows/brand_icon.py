"""Windows-only geometric book mark; no runtime image file or Mac asset changes."""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPen, QColor
from theme import COLORS


def render_brand_image(size=256):
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(size/64, size/64)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(COLORS['side']))
    painter.drawRoundedRect(QRectF(1,1,62,62),13,13)
    # Two solid page planes remain legible at taskbar/favicon sizes.
    left = QPainterPath()
    left.moveTo(13,18); left.lineTo(24,18); left.lineTo(30,22)
    left.lineTo(30,47); left.lineTo(23,43); left.lineTo(13,43); left.closeSubpath()
    right = QPainterPath()
    right.moveTo(34,22); right.lineTo(40,18); right.lineTo(51,18)
    right.lineTo(51,43); right.lineTo(41,43); right.lineTo(34,47); right.closeSubpath()
    painter.setBrush(QColor(COLORS['accent']))
    painter.drawPath(left)
    painter.setBrush(QColor(COLORS['side_ink']))
    painter.drawPath(right)
    painter.setPen(QPen(QColor(COLORS['side']),2,Qt.SolidLine,Qt.RoundCap))
    painter.drawLine(18,27,24,27)
    painter.drawLine(18,33,24,33)
    painter.drawLine(40,27,46,27)
    painter.drawLine(40,33,46,33)
    painter.end()
    return image
