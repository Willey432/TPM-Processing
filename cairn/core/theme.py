"""The app's colours, shared by the desktop program and the web version (no Qt here).

Two complete sets of UI colours in the style of iPad / System Settings: rounded cards on a grouped
background, a teal accent."""
THEMES = {
    "dark": dict(
        bg="#000000", surface="#1c1c1e", surface2="#2c2c2e", header="#1c1c1e", hover="#3a3a3c",
        border="#2c2c2e", border2="#3a3a3c", grid="#2c2c2e", ink="#f2f2f7", ink2="#98989f",
        disabled="#636366", placeholder="#6e6e73", accent="#30b0c7", accent_dark="#2596ab",
        accent_text="#5ac8dc", accent_ink="#ffffff", checked="#13525e", selection="#13525e",
        seg="#2c2c2e", seg_sel="#636366", log="#111113", link="#64d2ff", link_visited="#bf9fff",
        sidebar="#1c1c1e", nav_text="#f2f2f7", nav_muted="#98989f", nav_selected="#30b0c7",
        nav_hover="#2c2c2e", plot_bg="#111113", plot_fg="#98989f", review="#f2c14e",
        warn_text="#ff9f0a", banner="#13414a", scheme="dark",
    ),
    "light": dict(
        bg="#f2f2f7", surface="#ffffff", surface2="#e9e9ee", header="#ffffff", hover="#dedee5",
        border="#e3e3e8", border2="#c7c7cc", grid="#e5e5ea", ink="#1c1c1e", ink2="#6c6c70",
        disabled="#aeaeb2", placeholder="#8e8e93", accent="#0f8fa8", accent_dark="#0b7489",
        accent_text="#0b7489", accent_ink="#ffffff", checked="#cdeef4", selection="#cdeef4",
        seg="#e3e3e8", seg_sel="#ffffff", log="#fafafc", link="#0a64c8", link_visited="#6a4ce2",
        sidebar="#ffffff", nav_text="#1c1c1e", nav_muted="#6c6c70", nav_selected="#0f8fa8",
        nav_hover="#e9e9ee", plot_bg="#e9e9ee", plot_fg="#6c6c70", review="#9a6700",
        warn_text="#b45309", banner="#d6f0f5", scheme="light",
    ),
}
STATUS_SETS = {
    "light": {"good": "#0aac23", "warning": "#fbb315", "serious": "#f18a59", "critical": "#dc3c3d"},
    "dark": {"good": "#3ccf55", "warning": "#fbb315", "serious": "#f18a59", "critical": "#f26d6e"},
}
