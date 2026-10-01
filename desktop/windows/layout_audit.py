"""Offline geometry acceptance; no account, task, or credential data is recorded."""
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QScrollArea


def sidebar_report(window):
    names = ('collapse_button','remember_login','username','password','login_button',
             'logout_button','account','minutes','upload_cap','unverified','start_button',
             'stop_button','version_label','diagnostics_button')
    widgets = [(name,getattr(window,name)) for name in names]
    widgets += [(f'navigation_{i}',widget) for i,widget in enumerate(window.nav_buttons)]
    rectangles = {}
    controls = {}
    for name,widget in widgets:
        box = QRect(widget.mapTo(window.sidebar,widget.rect().topLeft()),widget.size())
        rectangles[name] = box
        window_box = QRect(widget.mapTo(window,widget.rect().topLeft()),widget.size())
        controls[name] = dict(visible=widget.isVisible(),
            contained=window.sidebar.rect().contains(box) and window.rect().contains(window_box),
            sufficient_height=widget.height() >= widget.minimumSizeHint().height(),
            sufficient_width=widget.width() >= widget.minimumSizeHint().width(),
            minimum_hint=[widget.minimumSizeHint().width(),widget.minimumSizeHint().height()],
            rect=[box.x(),box.y(),box.width(),box.height()])
    overlaps = [(first,second) for i,first in enumerate(rectangles)
                for second in list(rectangles)[i+1:] if rectangles[first].intersects(rectangles[second])]
    checks = dict(all_visible=all(row['visible'] for row in controls.values()),
                  all_inside=all(row['contained'] for row in controls.values()),
                  all_large_enough=all(row['sufficient_height'] and row['sufficient_width'] for row in controls.values()),
                  no_overlap=not overlaps, no_scroll_container=not window.sidebar.findChildren(QScrollArea))
    return dict(checks=checks,controls=controls,overlaps=overlaps,
                window_size=[window.width(),window.height()],device_pixel_ratio=window.devicePixelRatioF())
