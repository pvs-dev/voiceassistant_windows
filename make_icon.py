"""Regenerate icon.ico (multi-resolution app/desktop icon) and a preview PNG."""

from icons import app_icon

SIZES = [256, 128, 64, 48, 32, 16]

imgs = [app_icon(s) for s in SIZES]
imgs[0].save("icon.ico", format="ICO", sizes=[(s, s) for s in SIZES])
app_icon(256).save("icon_preview.png")
print("wrote icon.ico (%s) and icon_preview.png" % ", ".join(f"{s}px" for s in SIZES))
