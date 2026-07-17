"""
wink/ui/

New PySide6-based UI, built alongside (not replacing yet) the existing
Tkinter modules -- window.py, capture_overlay.py, pending_overlay.py,
pending_dialog.py, tray.py. Those stay exactly as they are and keep
running Wink for real users until this package is far enough along to
swap in, branch by branch, screen by screen (see the UI overhaul phase
breakdown). Keeping the two UIs in separate packages rather than editing
the Tkinter files in place means Wink never has a half-migrated,
partially-broken window during this work.

design_tokens.py is the single source of truth for every color, spacing
value, radius, shadow, and duration used anywhere in this package --
nothing under wink/ui/ should hardcode a hex color or a pixel value
directly; it should reference COLORS/SPACING/RADII/etc. from there
instead. See that module's docstring for the full reasoning.
"""
