"""Visual theme shared by the TriSense desktop screens."""
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk


BG = "#0F1518"
NAVY = "#11191C"
PANEL = "#181F24"
SURFACE = "#202A30"
TEXT = "#F0F5F4"
MUTED = "#A5B6BC"
ACCENT = "#87F1C1"
BORDER = "#2B383D"
HERO = "#101719"


def configure_theme(root: tk.Tk) -> list[ImageTk.PhotoImage]:
    """Set the desktop palette and keep the nine-slice images alive."""
    style = ttk.Style(root)
    style.theme_use("clam")
    images = []

    def surface(fill, outline=None, radius=10):
        tile = Image.new("RGBA", (128, 128))
        ImageDraw.Draw(tile).rounded_rectangle((1, 1, 126, 126), radius=radius * 4,
                                                fill=fill, outline=outline, width=4)
        image = ImageTk.PhotoImage(tile.resize((32, 32), Image.Resampling.LANCZOS), master=root)
        images.append(image)
        return image

    style.configure(".", font=("Segoe UI", 10), background=BG, foreground=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    selectbackground="#31574C", selectforeground=TEXT, troughcolor=NAVY)
    style.configure("TFrame", background=BG)
    style.configure("Panel.TFrame", background=PANEL, borderwidth=0)
    style.configure("Sidebar.TFrame", background=NAVY)
    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
    style.configure("Muted.TLabel", background=BG, foreground=MUTED)
    style.configure("PanelMuted.TLabel", background=PANEL, foreground=MUTED)
    style.configure("Title.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 27, "bold"))
    style.configure("Subtitle.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 11))
    style.configure("CardTitle.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 14, "bold"))
    style.configure("Verified.TLabel", background="#1E362F", foreground=ACCENT, padding=(10, 6))
    style.configure("Preview.TLabel", background=NAVY, foreground=MUTED)
    style.configure("File.TLabel", background=NAVY, foreground=TEXT, padding=(13, 8))
    style.configure("Status.TLabel", background="#1C2D2B", foreground=ACCENT, padding=(10, 7))
    style.configure("Footer.TLabel", background=BG, foreground=MUTED, padding=(0, 8))

    style.element_create("TriSense.card", "image", surface(PANEL, BORDER, 13),
                         border=14, sticky="nsew")
    style.layout("Card.TFrame", [("TriSense.card", {"sticky": "nsew"})])

    for name, fill, hover, pressed, ink, edge in (
        ("TButton", SURFACE, "#2A393F", "#30434A", TEXT, BORDER),
        ("Accent.TButton", ACCENT, "#AAFFD8", "#60D9A8", "#12241E", None),
    ):
        element = f"TriSense.{name}.background"
        style.element_create(element, "image", surface(fill, edge),
                             ("disabled", surface("#1A2328", BORDER)),
                             ("pressed", surface(pressed, edge)),
                             ("active", "focus", surface(hover, "#D4FFE9")),
                             ("focus", surface(fill, ACCENT)),
                             ("active", surface(hover, edge)), border=11, sticky="nsew")
        style.layout(name, [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [
                ("Button.label", {"sticky": "nsew"}),
            ]}),
        ]})])
        style.configure(name, padding=(14, 9), foreground=ink, font=("Segoe UI", 10, "bold"))
        style.map(name, foreground=[("disabled", "#7C9198")])

    style.configure("TEntry", fieldbackground=NAVY, foreground=TEXT, insertcolor=TEXT, padding=8)
    style.configure("TCombobox", fieldbackground=NAVY, background=SURFACE, foreground=TEXT,
                    arrowcolor=MUTED, padding=8)
    style.map("TEntry", bordercolor=[("focus", ACCENT)])
    style.map("TCombobox", fieldbackground=[("readonly", NAVY)],
              selectbackground=[("readonly", NAVY)], selectforeground=[("readonly", TEXT)])
    style.configure("TCheckbutton", background=PANEL, foreground=TEXT,
                    indicatorbackground=NAVY, indicatorforeground=ACCENT)
    style.map("TCheckbutton", background=[("active", PANEL)],
              indicatorbackground=[("selected", "#31574C")])
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", padding=(16, 9), background=NAVY, foreground=MUTED)
    style.map("TNotebook.Tab", background=[("selected", PANEL), ("active", SURFACE)],
              foreground=[("selected", ACCENT)])
    style.configure("TProgressbar", background=ACCENT, thickness=7, borderwidth=0)
    style.configure("Vertical.TScrollbar", background=SURFACE, arrowcolor=MUTED)
    style.configure("TSeparator", background=BORDER)
    root.option_add("*TCombobox*Listbox.background", NAVY)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", "#31574C")
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    return images
