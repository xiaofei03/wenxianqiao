"""Compatibility import: both desktop clients use the common display contract."""
import sys
from pathlib import Path
if not getattr(sys,'frozen',False):
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
from app_presentation import *
