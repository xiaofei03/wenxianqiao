"""Offline geometry acceptance; no account, task, or credential data is recorded."""
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QScrollArea


def request_report(window):
    names=('request_form','enable_request','policy_summary','submit_button','current_view','history_view',
           'reconcile_tasks_button','archive_tasks_button','followup_pause_button','task_list','request_status')
    boxes={name:QRect(getattr(window,name).mapTo(window,getattr(window,name).rect().topLeft()),
                     getattr(window,name).size()) for name in names}
    overlaps=[(a,b) for i,a in enumerate(names) for b in names[i+1:] if boxes[a].intersects(boxes[b])]
    return dict(no_overlap=not overlaps,all_inside=all(window.rect().contains(b) for b in boxes.values()),
                task_list_visible=window.task_list.height()>=100,
                no_whole_page_scroll=not isinstance(window.stack.widget(1),QScrollArea))


def settings_report(window):
    dialog=window.settings_dialog
    controls=[*window.provider_fields.values(),window.remember_config,
              window.apply_button,window.cancel_settings_button]
    return dict(all_inside=all(dialog.rect().contains(QRect(w.mapTo(dialog,w.rect().topLeft()),w.size()))
                               for w in controls),
                all_visible=all(w.isVisible() for w in controls),
                all_large_enough=all(w.width()>=w.minimumSizeHint().width() and
                                     w.height()>=w.minimumSizeHint().height() for w in controls),
                modal=dialog.isModal())


def sidebar_report(window):
    names = ('collapse_button','invitation_button','remember_login','username','password','login_button',
             'logout_button','account','minutes','upload_cap','unverified','start_button',
             'minutes_decrease','minutes_increase','upload_cap_decrease','upload_cap_increase',
             'stop_button','version_label','diagnostics_button','auto_checkin','appearance')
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
