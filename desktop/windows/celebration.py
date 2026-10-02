"""Presentation only: bounded, click-through upload acknowledgements, no I/O."""
from collections import deque
import math
import time
from PySide6.QtCore import Qt, QTimer, QRectF, QEvent
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget
from product_contract import CONTRACT

PROFILE = CONTRACT['upload_celebration']


def particle_pose(i, t, width, height):
    """Whole-list confetti rain, same normalized trajectory as SwiftUI."""
    x = (.035 + .93*((i*.61803398875) % 1) + .012*math.sin(t*8+i))*width
    phase = ((i*.754877666) % 1 + t*(.85+(i % 5)*.11)) % 1
    y = (phase*1.12-.06)*height
    opacity = .9*max(0,min(1,t/.05,(1-t)/.15))
    return x, y, i*37+t*420, opacity


class UploadCelebrationGate:
    def __init__(self):
        self.account = ''
        self.seen = set()
        self.order = deque()
        self.pending = set()

    def observe_account(self, account):
        # Transient disconnect/sign-in states must not replay confirmations.
        if account and account != self.account:
            self.account = account
            self.seen.clear()
            self.order.clear()
            self.pending.clear()

    def remember(self, ident):
        if not isinstance(ident, str) or not ident or ident in self.seen:
            return False
        self.seen.add(ident)
        self.order.append(ident)
        if len(self.order) > 16384:
            self.seen.discard(self.order.popleft())
        return True

    def observe_snapshot(self, rows):
        for record in rows:
            if record.get('state') == 'uploaded':
                self.remember(record.get('id'))
            elif record.get('state') in ('posting_uncertain','submitted_unconfirmed','upload_quarantined'):
                self.mark_pending(record.get('id'))

    def mark_pending(self, ident):
        if isinstance(ident, str) and ident and len(self.pending) < 16384:
            self.pending.add(ident)

    def confirmed(self, event):
        ident = event.get('request_id')
        if event.get('stage') == 'storage_response_uncertain':
            self.mark_pending(ident)
        if event.get('stage') == 'upload_acknowledged' or (
                event.get('stage') == 'upload_readback' and event.get('result') == 'uploaded' and ident in self.pending):
            self.pending.discard(ident)
            return self.remember(ident)
        return False


class UploadConfetti(QWidget):
    def __init__(self, parent, motion_allowed):
        super().__init__(parent)
        self.motion_allowed = motion_allowed
        self.bursts = []
        self.setGeometry(parent.rect())
        parent.installEventFilter(self)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.timer = QTimer(self)
        self.timer.setInterval(round(1000 / PROFILE['fps']))
        self.timer.timeout.connect(self.advance)
        self.hide()

    def burst(self):
        if not self.motion_allowed() or not self.parentWidget().isVisible() or self.window().isMinimized():
            return
        now = time.monotonic()
        self.bursts = [t for t in self.bursts if now-t < PROFILE['duration_ms']/1000]
        self.bursts = (self.bursts + [now])[-PROFILE['max_bursts']:]
        self.show()
        self.raise_()
        self.timer.start()
        self.update()

    def reset(self):
        self.bursts.clear()
        self.timer.stop()
        self.hide()

    def advance(self):
        if not self.motion_allowed() or self.window().isMinimized():
            self.reset()
            return
        now = time.monotonic()
        self.bursts = [t for t in self.bursts if now-t < PROFILE['duration_ms']/1000]
        if not self.bursts:
            self.reset()
        else:
            self.update()

    def hideEvent(self, event):
        self.bursts.clear()
        self.timer.stop()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QEvent.Resize,QEvent.Show):
            self.setGeometry(watched.rect())
        return super().eventFilter(watched,event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        now = time.monotonic()
        for start in self.bursts:
            t = min(1, max(0, (now-start)/(PROFILE['duration_ms']/1000)))
            for i in range(PROFILE['particles']):
                x, y, angle, opacity = particle_pose(i,t,self.width(),self.height())
                color = QColor(PROFILE['colors'][i % len(PROFILE['colors'])])
                color.setAlphaF(opacity)
                painter.save()
                painter.translate(x, y)
                painter.rotate(angle)
                painter.setBrush(color)
                painter.drawRoundedRect(QRectF(-2, -3.5, 4, 7), .7, .7)
                painter.restore()
