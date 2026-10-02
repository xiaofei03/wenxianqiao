"""One book-bridge master for the sidebar, application and installer on both OSes."""
import sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage


def asset_path():
    if getattr(sys,'frozen',False):
        return Path(__file__).with_name('BookBridgeWarm.png')
    return Path(__file__).resolve().parents[1]/'assets'/'BookBridgeWarm.png'


def render_brand_image(size=256):
    image = QImage(str(asset_path()))
    if image.isNull():
        raise RuntimeError('安装包缺少文献桥图标，请重新安装完整软件。')
    return image.scaled(size,size,Qt.IgnoreAspectRatio,Qt.SmoothTransformation)
