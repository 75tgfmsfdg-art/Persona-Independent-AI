"""Small Windows desktop client for the Independent AI local service."""

from __future__ import annotations

import json
import ipaddress
import os
import queue
import ssl
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import quote, urlsplit

import psutil
import segno
from dotenv import load_dotenv
from app.knowledge_config import (
    MAX_KNOWLEDGE_CONTENT_CHARS,
    MAX_KNOWLEDGE_SOURCE_CHARS,
    MAX_KNOWLEDGE_TITLE_CHARS,
)


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
TOKEN = os.getenv("AI_API_TOKEN", "").strip()
BASE_URL = os.getenv("AI_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
TLS_CERT_FILE = os.getenv("AI_TLS_CERT_FILE", "").strip()
if TLS_CERT_FILE and not Path(TLS_CERT_FILE).is_absolute():
    TLS_CERT_FILE = str((ROOT / TLS_CERT_FILE).resolve())
TLS_CA_FILE = os.getenv("AI_TLS_CA_FILE", "").strip()
if TLS_CA_FILE and not Path(TLS_CA_FILE).is_absolute():
    TLS_CA_FILE = str((ROOT / TLS_CA_FILE).resolve())
TLS_LAN_IP = os.getenv("AI_TLS_LAN_IP", "").strip()
AI_PORT = int(os.getenv("AI_PORT", "8000"))
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
SERVICE_STARTUP_TIMEOUT_SECONDS = 360
SERVICE_STARTUP_STATUS_INTERVAL_SECONDS = 30


def build_phone_pairing_url(code: str) -> str:
    """Build an HTTPS mobile URL without placing the pairing code in server-visible query data."""
    parsed = urlsplit(BASE_URL)
    if not parsed.hostname:
        raise ValueError("The configured Independent AI address is invalid.")
    if parsed.hostname.lower() in {"localhost", "127.0.0.1", "::1"}:
        if parsed.scheme != "https":
            raise ValueError("QR pairing requires the trusted HTTPS Wi-Fi connection. Enable phone network access first.")
        if not TLS_CA_FILE or not Path(TLS_CA_FILE).is_file():
            raise ValueError("The trusted HTTPS certificate is not configured for phone pairing.")
        try:
            lan_address = ipaddress.ip_address(TLS_LAN_IP)
        except ValueError as exc:
            raise ValueError("The Wi-Fi address is not configured. Refresh the phone network setup first.") from exc
        if lan_address.version != 4 or not lan_address.is_private:
            raise ValueError("The configured Wi-Fi address is not a private IPv4 address.")
        if not TLS_CERT_FILE or not Path(TLS_CERT_FILE).is_file():
            raise ValueError("The HTTPS server certificate is missing.")
        from cryptography import x509
        from cryptography.x509.oid import ExtensionOID

        certificate = x509.load_pem_x509_certificate(Path(TLS_CERT_FILE).read_bytes())
        names = certificate.extensions.get_extension_for_oid(
            ExtensionOID.SUBJECT_ALTERNATIVE_NAME
        ).value.get_values_for_type(x509.IPAddress)
        if lan_address not in names:
            raise ValueError("The HTTPS certificate does not cover this Wi-Fi address. Refresh phone network setup first.")
        port = parsed.port or AI_PORT
        origin = f"https://{lan_address}:{port}"
    else:
        if parsed.scheme != "https" or parsed.username or parsed.password:
            raise ValueError("Remote QR pairing requires a valid HTTPS service address.")
        if not TLS_CERT_FILE or not Path(TLS_CERT_FILE).is_file():
            raise ValueError("The HTTPS server certificate is unavailable for checking this remote address.")
        from cryptography import x509
        from cryptography.x509.oid import ExtensionOID

        certificate = x509.load_pem_x509_certificate(Path(TLS_CERT_FILE).read_bytes())
        san = certificate.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        try:
            address = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            if parsed.hostname.lower() not in {name.lower() for name in san.get_values_for_type(x509.DNSName)}:
                raise ValueError("The HTTPS certificate does not cover this remote address. Use the existing pairing method or refresh the certificate.")
        else:
            if address not in san.get_values_for_type(x509.IPAddress):
                raise ValueError("The HTTPS certificate does not cover this remote address. Use the existing pairing method or refresh the certificate.")
        port = f":{parsed.port}" if parsed.port else ""
        origin = f"https://{parsed.hostname}{port}"
    return f"{origin}/mobile#pair={quote(code, safe='')}"


class IndependentAIDesktop:
    def __init__(self, window: tk.Tk):
        self.window = window
        self.window.title("Persona · Independent AI")
        screen_width = self.window.winfo_screenwidth()
        screen_height = self.window.winfo_screenheight()
        window_width = max(640, min(1120, screen_width - 40))
        window_height = max(440, min(680, screen_height - 80))
        window_x = max(0, (screen_width - window_width) // 2)
        window_y = max(0, (screen_height - window_height) // 2)
        self.window.geometry(f"{window_width}x{window_height}+{window_x}+{window_y}")
        # Keep the minimum inside the usable screen on high-DPI and small
        # displays. A fixed 600px minimum could push the composer below view.
        self.window.minsize(min(760, window_width), min(520, window_height))
        # Start maximized so fixed chat controls remain visible on scaled or
        # low-resolution Windows displays.
        self.window.state("zoomed")
        self.server: subprocess.Popen | None = None
        self.service_ready = False
        self.closing = False
        self.ui_queue: queue.SimpleQueue = queue.SimpleQueue()
        self.sessions: list[dict] = []
        self.current_session_id: str | None = None
        self.session_rows: list[str] = []
        self.allow_cloud = tk.BooleanVar(value=False)
        self.allow_sensitive = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="Starting local service…")
        self.budget = tk.StringVar(value="Cloud budget: loading…")
        self.assistant_name = "Persona"
        self.brand_title = tk.StringVar(value="Persona · Independent AI")
        self.session_title = tk.StringVar(value="New conversation")
        self.route_status = tk.StringVar(value="Ready when local service connects")
        self.ip_result = tk.StringVar(value="IP addresses are shown only when you request a lookup.")
        self._build_ui()
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.after(40, self._process_ui_queue)
        threading.Thread(target=self._start_service, daemon=True).start()

    def _build_ui(self) -> None:
        # A restrained chat-workspace palette keeps attention on the dialogue.
        self.colors = {
            "bg": "#212121", "panel": "#171717", "panel_alt": "#2F2F2F",
            "input": "#2F2F2F", "border": "#414141", "text": "#ECECEC",
            "muted": "#A8A8A8", "accent": "#72C7A2", "accent_dark": "#29483B",
            "user": "#D7D7D7", "assistant": "#ECECEC", "danger": "#F28B82",
        }
        self.window.configure(bg=self.colors["bg"])
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure("App.TFrame", background=self.colors["bg"])
        style.configure("Panel.TFrame", background=self.colors["panel"])
        style.configure("Card.TFrame", background=self.colors["panel_alt"])
        style.configure("App.TLabel", background=self.colors["bg"], foreground=self.colors["text"],
                        font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=self.colors["bg"], foreground=self.colors["muted"],
                        font=("Segoe UI", 9))
        style.configure("Card.TLabel", background=self.colors["panel"], foreground=self.colors["text"],
                        font=("Segoe UI", 10))
        style.configure("CardMuted.TLabel", background=self.colors["panel"], foreground=self.colors["muted"],
                        font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=self.colors["panel"], foreground=self.colors["text"],
                        font=("Segoe UI", 16, "bold"))
        style.configure("ChatTitle.TLabel", background=self.colors["bg"], foreground=self.colors["text"],
                        font=("Segoe UI", 15, "bold"))
        style.configure("Section.TLabel", background=self.colors["bg"], foreground=self.colors["muted"],
                        font=("Segoe UI", 8, "bold"))
        style.configure("Primary.TButton", background=self.colors["accent"], foreground="#10251B",
                        borderwidth=0, padding=(12, 8), font=("Segoe UI", 10, "bold"))
        style.map("Primary.TButton", background=[("active", "#8AD8B6"), ("disabled", "#48695A")])
        style.configure("Secondary.TButton", background=self.colors["panel_alt"], foreground=self.colors["text"],
                        borderwidth=0, padding=(9, 7), font=("Segoe UI", 9))
        style.map("Secondary.TButton", background=[("active", "#424242"), ("disabled", "#292929")])
        style.configure("Small.TButton", background=self.colors["panel_alt"], foreground=self.colors["text"],
                        borderwidth=0, padding=(6, 5), font=("Segoe UI", 8))
        style.map("Small.TButton", background=[("active", "#424242"), ("disabled", "#292929")])
        style.configure("TCheckbutton", background=self.colors["panel_alt"], foreground=self.colors["text"],
                        font=("Segoe UI", 9))
        style.map("TCheckbutton", background=[("active", self.colors["panel_alt"])])
        style.configure("Card.TLabelframe", background=self.colors["panel_alt"], foreground=self.colors["muted"],
                        bordercolor=self.colors["border"], padding=(8, 5))
        style.configure("Card.TLabelframe.Label", background=self.colors["panel_alt"],
                        foreground=self.colors["muted"], font=("Segoe UI", 8, "bold"))

        outer = ttk.Frame(self.window, style="App.TFrame", padding=0)
        outer.pack(fill="both", expand=True)
        body = ttk.Frame(outer, style="App.TFrame")
        body.pack(fill="both", expand=True)

        # The left rail keeps recent chats prominent and groups the project tools.
        sidebar = tk.Frame(body, bg=self.colors["panel"], width=260)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        brand = tk.Frame(sidebar, bg=self.colors["panel"])
        brand.pack(fill="x", padx=18, pady=(18, 15))
        tk.Label(brand, text="✦", bg=self.colors["panel"], fg=self.colors["accent"],
                 font=("Segoe UI Symbol", 19, "bold")).pack(side="left", padx=(0, 9))
        brand_text = tk.Frame(brand, bg=self.colors["panel"])
        brand_text.pack(side="left", fill="x", expand=True)
        ttk.Label(brand_text, textvariable=self.brand_title, style="Title.TLabel").pack(anchor="w")
        tk.Label(brand_text, text="Independent AI · local first", bg=self.colors["panel"],
                 fg=self.colors["muted"], font=("Segoe UI", 8)).pack(anchor="w", pady=(1, 0))

        self.new_session_button = ttk.Button(
            sidebar, text="＋  New chat", style="Primary.TButton", command=self.new_session,
        )
        self.new_session_button.pack(fill="x", padx=12, pady=(0, 14))
        tk.Label(sidebar, text="RECENT CHATS", bg=self.colors["panel"], fg=self.colors["muted"],
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=16, pady=(0, 7))

        sidebar_tools = tk.Frame(sidebar, bg=self.colors["panel"])
        sidebar_tools.pack(side="bottom", fill="x", padx=10, pady=(5, 10))
        tk.Label(sidebar_tools, text="DEVICES", bg=self.colors["panel"], fg=self.colors["muted"],
                 font=("Segoe UI", 8, "bold")).grid(row=0, column=0, columnspan=2, sticky="w", padx=3, pady=(5, 5))
        for column in (0, 1):
            sidebar_tools.grid_columnconfigure(column, weight=1, uniform="sidebar_actions")
        self.pair_button = ttk.Button(sidebar_tools, text="Pair with code", style="Small.TButton",
                                      command=self.create_pairing_code)
        self.pair_button.grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        self.qr_pair_button = ttk.Button(sidebar_tools, text="Pair with QR", style="Small.TButton",
                                         command=self.create_qr_pairing)
        self.qr_pair_button.grid(row=1, column=1, sticky="ew", padx=2, pady=2)
        self.devices_button = ttk.Button(sidebar_tools, text="Manage phones", style="Small.TButton",
                                         command=self.manage_devices)
        self.devices_button.grid(row=2, column=0, sticky="ew", padx=2, pady=2)
        self.agents_button = ttk.Button(sidebar_tools, text="Trusted PCs", style="Small.TButton",
                                        command=self.manage_agents)
        self.agents_button.grid(row=2, column=1, sticky="ew", padx=2, pady=2)

        tk.Label(sidebar_tools, text="PERSONA & TOOLS", bg=self.colors["panel"], fg=self.colors["muted"],
                 font=("Segoe UI", 8, "bold")).grid(row=3, column=0, columnspan=2, sticky="w",
                                                   padx=3, pady=(10, 5))
        ttk.Button(sidebar_tools, text="Profile", style="Small.TButton",
                   command=self.edit_profile).grid(row=4, column=0, sticky="ew", padx=2, pady=2)
        self.knowledge_button = ttk.Button(sidebar_tools, text="Knowledge", style="Small.TButton",
                                           command=self.manage_knowledge)
        self.knowledge_button.grid(row=4, column=1, sticky="ew", padx=2, pady=2)
        self.projects_button = ttk.Button(sidebar_tools, text="Projects", style="Small.TButton",
                                          command=self.manage_projects)
        self.projects_button.grid(row=5, column=0, sticky="ew", padx=2, pady=2)
        self.system_status_button = ttk.Button(sidebar_tools, text="System check", style="Small.TButton",
                                                  command=self.check_system_status)
        self.system_status_button.grid(row=5, column=1, sticky="ew", padx=2, pady=2)
        self.redmi_audit_button = ttk.Button(sidebar_tools, text="Redmi read-only audit", style="Small.TButton",
                                             command=self.start_redmi_audit)
        self.redmi_audit_button.grid(row=6, column=0, columnspan=2, sticky="ew", padx=2, pady=2)
        self.local_checks_button = ttk.Button(sidebar_tools, text="Local maintenance checks", style="Small.TButton",
                                              command=self.start_local_checks)
        self.local_checks_button.grid(row=7, column=0, columnspan=2, sticky="ew", padx=2, pady=2)
        self.router_audit_button = ttk.Button(sidebar_tools, text="R6080 read-only audit", style="Small.TButton",
                                              command=self.start_router_audit)
        self.router_audit_button.grid(row=8, column=0, columnspan=2, sticky="ew", padx=2, pady=2)
        self.rea_health_button = ttk.Button(sidebar_tools, text="REA connection check", style="Small.TButton",
                                            command=self.start_rea_health_check)
        self.rea_health_button.grid(row=9, column=0, columnspan=2, sticky="ew", padx=2, pady=2)
        self.handoffs_button = ttk.Button(sidebar_tools, text="Cross-project handoffs", style="Small.TButton",
                                          command=self.manage_handoffs)
        self.handoffs_button.grid(row=10, column=0, columnspan=2, sticky="ew", padx=2, pady=2)

        sidebar_actions = tk.Frame(sidebar, bg=self.colors["panel"])
        sidebar_actions.pack(side="bottom", fill="x", padx=10, pady=(0, 8))
        ttk.Button(sidebar_actions, text="Export chat", style="Small.TButton",
                   command=self.export_session).pack(side="left", fill="x", expand=True)
        ttk.Button(sidebar_actions, text="Delete", style="Small.TButton",
                   command=self.delete_session).pack(side="left", fill="x", expand=True, padx=(6, 0))

        sessions_frame = tk.Frame(sidebar, bg=self.colors["panel"])
        sessions_frame.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        self.session_list = tk.Listbox(
            sessions_frame, bg=self.colors["panel"], fg=self.colors["text"],
            selectbackground="#343434", selectforeground=self.colors["text"],
            activestyle="none", relief="flat", borderwidth=0, highlightthickness=0,
            font=("Segoe UI", 9), yscrollcommand=lambda *args: session_scroll.set(*args),
        )
        session_scroll = ttk.Scrollbar(sessions_frame, orient="vertical", command=self.session_list.yview)
        self.session_list.pack(side="left", fill="both", expand=True)
        session_scroll.pack(side="right", fill="y")
        self.session_list.bind("<<ListboxSelect>>", self._select_session)

        main_panel = tk.Frame(body, bg=self.colors["bg"])
        main_panel.pack(side="left", fill="both", expand=True)
        chat_header = tk.Frame(main_panel, bg=self.colors["bg"])
        chat_header.pack(fill="x", padx=28, pady=(18, 10))
        title_box = tk.Frame(chat_header, bg=self.colors["bg"])
        title_box.pack(side="left", fill="x", expand=True)
        ttk.Label(title_box, textvariable=self.session_title, style="ChatTitle.TLabel").pack(anchor="w")
        ttk.Label(title_box, textvariable=self.route_status, style="Muted.TLabel").pack(anchor="w", pady=(2, 0))

        status_box = tk.Frame(chat_header, bg=self.colors["bg"])
        status_box.pack(side="right", anchor="e")
        tk.Label(status_box, text="●", bg=self.colors["bg"], fg=self.colors["accent"],
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 5))
        ttk.Label(status_box, textvariable=self.status, style="Muted.TLabel").pack(side="left")
        self.service_control_button = ttk.Button(
            status_box, text="Starting…", style="Small.TButton",
            command=self.toggle_server, state="disabled",
        )
        self.service_control_button.pack(side="left", padx=(10, 0))

        approvals = ttk.LabelFrame(
            main_panel, text="CLOUD USE · THIS MESSAGE ONLY", style="Card.TLabelframe",
        )
        approvals.pack(side="bottom", fill="x", padx=24, pady=(0, 8))
        ttk.Checkbutton(approvals, text="Allow cloud routing if needed",
                        variable=self.allow_cloud).pack(side="left", padx=(2, 12))
        ttk.Checkbutton(approvals, text="Also allow sensitive data for this message",
                        variable=self.allow_sensitive).pack(side="left")
        ttk.Label(approvals, text="Approvals reset after sending.",
                  style="CardMuted.TLabel").pack(side="right", padx=(8, 2))

        composer_heading = tk.Frame(main_panel, bg=self.colors["bg"])
        composer_heading.pack(side="bottom", fill="x", padx=24, pady=(0, 4))
        ttk.Label(composer_heading, text="WRITE A MESSAGE", style="Section.TLabel").pack(side="left")
        ttk.Label(composer_heading, text="Ctrl + Enter to send", style="Muted.TLabel").pack(side="right")

        composer = tk.Frame(
            main_panel, bg=self.colors["input"], highlightthickness=1,
            highlightbackground=self.colors["border"], highlightcolor=self.colors["accent"],
        )
        composer.pack(side="bottom", fill="x", padx=24, pady=(0, 8))
        self.message_placeholder = "Ask anything or describe what you want to work on..."
        self.message_is_placeholder = True
        self.message = tk.Text(
            composer, height=3, wrap="word", relief="flat", padx=12, pady=10,
            borderwidth=0, highlightthickness=0, bg=self.colors["input"],
            fg=self.colors["muted"], insertbackground=self.colors["text"],
            selectbackground=self.colors["accent_dark"], font=("Segoe UI", 10),
        )
        self.message.insert("1.0", self.message_placeholder)
        self.message.bind("<FocusIn>", self._clear_message_placeholder)
        self.message.bind("<FocusOut>", self._restore_message_placeholder)
        self.message.bind("<Control-Return>", self._send_from_keyboard)
        self.message.pack(side="left", fill="x", expand=True)
        self.send_button = ttk.Button(composer, text="Send message  ➤", style="Primary.TButton", command=self.send)
        self.send_button.pack(side="right", padx=8, pady=8, fill="y")

        toolrow = ttk.Frame(main_panel, style="App.TFrame")
        toolrow.pack(side="bottom", fill="x", padx=24, pady=(0, 7))
        ttk.Button(toolrow, text="Remember selected text", style="Small.TButton",
                   command=self.remember_selection).pack(side="left", padx=(0, 6))
        self.internal_ip_button = ttk.Button(toolrow, text="Local IP", style="Small.TButton",
                                             command=self.lookup_internal_ip)
        self.internal_ip_button.pack(side="left")
        self.external_ip_button = ttk.Button(toolrow, text="Public IP · external", style="Small.TButton",
                                             command=self.lookup_external_ip)
        self.external_ip_button.pack(side="left", padx=(6, 0))
        ttk.Label(toolrow, textvariable=self.ip_result, style="Muted.TLabel",
                  wraplength=360).pack(side="left", padx=10)

        footer = ttk.Frame(main_panel, style="App.TFrame")
        footer.pack(side="bottom", fill="x", padx=24, pady=(0, 12))
        ttk.Label(footer, text="Local-first · cloud requests require your approval",
                  style="Muted.TLabel").pack(side="left")
        ttk.Label(footer, textvariable=self.budget, style="Muted.TLabel").pack(side="right")

        transcript_frame = tk.Frame(main_panel, bg=self.colors["bg"])
        transcript_frame.pack(fill="both", expand=True, padx=24, pady=(0, 8))
        self.transcript = tk.Text(
            transcript_frame, wrap="word", state="disabled", relief="flat",
            borderwidth=0, padx=26, pady=22, spacing1=2, spacing3=10,
            bg=self.colors["bg"], fg=self.colors["text"],
            insertbackground=self.colors["accent"], selectbackground=self.colors["accent_dark"],
            font=("Segoe UI", 10), undo=False,
        )
        transcript_scroll = ttk.Scrollbar(transcript_frame, orient="vertical", command=self.transcript.yview)
        self.transcript.configure(yscrollcommand=transcript_scroll.set)
        self.transcript.pack(side="left", fill="both", expand=True)
        transcript_scroll.pack(side="right", fill="y")
        self.transcript.tag_configure("user", foreground=self.colors["user"],
                                      font=("Segoe UI", 9, "bold"),
                                      lmargin1=4, lmargin2=4, spacing1=12, spacing3=2)
        self.transcript.tag_configure("assistant", foreground=self.colors["accent"],
                                      font=("Segoe UI", 9, "bold"),
                                      lmargin1=4, lmargin2=4, spacing1=14, spacing3=2)
        self.transcript.tag_configure("body", foreground=self.colors["text"],
                                      font=("Segoe UI", 10), lmargin1=4, lmargin2=4, spacing3=8)
        self.transcript.tag_configure("meta", foreground=self.colors["muted"],
                                      font=("Segoe UI", 8), lmargin1=4, lmargin2=4)
        self.transcript.tag_configure("welcome", foreground=self.colors["muted"],
                                      font=("Segoe UI", 12), justify="center", spacing1=30)

    def _apply_profile(self, profile: dict) -> None:
        self.assistant_name = profile["name"]
        title = self.assistant_name + " · Independent AI"
        self.brand_title.set(self.assistant_name)
        self.window.title(title)

    def edit_profile(self) -> None:
        def load():
            try:
                profile = self._request("/api/profile")
                self._ui(self._show_profile, profile)
            except Exception as exc:
                self._ui(messagebox.showerror, "Persona profile", self._error_text(exc))
        threading.Thread(target=load, daemon=True).start()

    def remember_selection(self) -> None:
        try:
            selected = self.transcript.get("sel.first", "sel.last").strip()
        except tk.TclError:
            selected = ""
        if not selected:
            messagebox.showinfo("Persona memory", "Select a useful preference or project detail in the conversation first.")
            return
        if len(selected) > 800:
            messagebox.showwarning("Persona memory", "Select a shorter passage (800 characters or less).")
            return
        preview = selected if len(selected) < 240 else selected[:237] + "…"
        approved = messagebox.askyesno(
            "Save to Persona memory?",
            "This selected text will be added to Persona's shared profile on this computer and used in future replies. "
            "Approved cloud replies may include saved memory. You can review or remove it in Persona profile.\n\n"
            f"{preview}",
        )
        if approved:
            threading.Thread(target=self._save_memory_worker, args=(selected,), daemon=True).start()

    def _save_memory_worker(self, content: str) -> None:
        try:
            self._request("/api/profile/memory", {"content": content})
            self._ui(self.status.set, "Saved to Persona memory. You can review it in Persona profile.")
        except Exception as exc:
            self._ui(messagebox.showerror, "Persona memory", self._error_text(exc))

    def manage_projects(self) -> None:
        self.projects_button.configure(state="disabled")
        self.status.set("Loading project map…")
        threading.Thread(target=self._load_project_catalog_worker, daemon=True).start()

    def _load_project_catalog_worker(self) -> None:
        try:
            catalog = self._request("/api/projects", timeout=12)
            self._ui(self._show_project_catalog, catalog)
        except Exception as exc:
            self._ui(messagebox.showerror, "Projects by product", self._error_text(exc), parent=self.window)
        finally:
            self._ui(self.projects_button.configure, state="normal")
            self._ui(self.status.set, "Connected to the local service." if self.service_ready
                     else "The local service is unavailable.")

    def _show_project_catalog(self, catalog: dict) -> None:
        groups = catalog.get("groups", [])
        dialog = tk.Toplevel(self.window)
        dialog.title("Projects by product")
        dialog.geometry("820x580")
        dialog.transient(self.window)
        dialog.configure(bg=self.colors["panel"])

        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Related work grouped around its end product.",
                  style="CardMuted.TLabel", wraplength=770).pack(anchor="w", pady=(0, 4))
        ttk.Label(frame, text=catalog.get("status_note", "Current blockers are in the owner project queue."),
                  style="CardMuted.TLabel", wraplength=770).pack(anchor="w", pady=(0, 12))

        body = ttk.Panedwindow(frame, orient="horizontal")
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body, padding=(0, 0, 12, 0))
        right = ttk.Frame(body)
        body.add(left, weight=1)
        body.add(right, weight=3)

        listing = tk.Listbox(
            left, bg=self.colors["input"], fg=self.colors["text"],
            selectbackground=self.colors["accent_dark"], selectforeground=self.colors["text"],
            activestyle="none", relief="flat", borderwidth=0, highlightthickness=0,
            font=("Segoe UI", 10), exportselection=False,
        )
        listing.pack(fill="both", expand=True)
        for group in groups:
            listing.insert("end", group.get("title", "Product"))

        detail = tk.Text(
            right, bg=self.colors["input"], fg=self.colors["text"],
            insertbackground=self.colors["text"], relief="flat", wrap="word",
            padx=14, pady=12, font=("Segoe UI", 10), state="disabled",
        )
        detail.pack(fill="both", expand=True)
        detail.tag_configure("heading", font=("Segoe UI", 15, "bold"), foreground=self.colors["assistant"])
        detail.tag_configure("label", font=("Segoe UI", 9, "bold"), foreground=self.colors["muted"])
        detail.tag_configure("body", font=("Segoe UI", 10), foreground=self.colors["text"])

        def show_selected(_event=None) -> None:
            selection = listing.curselection()
            if not selection or selection[0] >= len(groups):
                return
            group = groups[selection[0]]
            detail.configure(state="normal")
            detail.delete("1.0", "end")
            detail.insert("end", group.get("title", "Product") + "\n", "heading")
            detail.insert("end", (group.get("state", "") + "\n\n"), "label")
            detail.insert("end", "PRODUCT GOAL\n", "label")
            detail.insert("end", group.get("goal", "") + "\n\n", "body")
            detail.insert("end", "WORKSTREAMS\n", "label")
            for item in group.get("workstreams", []):
                detail.insert("end", "• " + item.get("title", "Workstream"), "body")
                if item.get("state"):
                    detail.insert("end", " — " + item["state"], "label")
                detail.insert("end", "\n", "body")
            detail.insert("end", "\nLocal paths and private device/network details are kept out of this shared view.", "label")
            detail.configure(state="disabled")

        listing.bind("<<ListboxSelect>>", show_selected)
        if groups:
            listing.selection_set(0)
            show_selected()
        ttk.Button(frame, text="Close", style="Secondary.TButton", command=dialog.destroy).pack(anchor="e", pady=(10, 0))

    def manage_knowledge(self) -> None:
        threading.Thread(target=self._load_knowledge_worker, daemon=True).start()

    def _load_knowledge_worker(self) -> None:
        try:
            notes = self._request("/api/knowledge/notes")
            self._ui(self._show_knowledge_dialog, notes)
        except Exception as exc:
            self._ui(messagebox.showerror, "Persona knowledge", self._error_text(exc), parent=self.window)

    def _show_knowledge_dialog(self, notes: list[dict]) -> None:
        dialog = tk.Toplevel(self.window)
        dialog.title("Persona knowledge")
        dialog.geometry("720x570")
        dialog.transient(self.window)
        dialog.configure(bg=self.colors["panel"])
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text="Approved notes can inform local model replies. Notes are never sent to cloud models.",
            style="CardMuted.TLabel", wraplength=670,
        ).pack(anchor="w", pady=(0, 10))
        listing = tk.Listbox(
            frame, bg=self.colors["input"], fg=self.colors["text"],
            selectbackground=self.colors["accent_dark"], selectforeground=self.colors["text"],
            activestyle="none", relief="flat", borderwidth=0, highlightthickness=0,
            font=("Segoe UI", 10), height=12,
        )
        listing.pack(fill="both", expand=True, pady=(0, 10))
        status = ttk.Label(frame, text="", style="CardMuted.TLabel", wraplength=670)
        status.pack(anchor="w", pady=(0, 8))
        controls = ttk.Frame(frame)
        controls.pack(fill="x")
        note_rows: list[dict] = []

        def render(items: list[dict]) -> None:
            if not dialog.winfo_exists():
                return
            note_rows[:] = items
            listing.delete(0, "end")
            for note in items:
                label = f"{note['title']}  ·  {note['status']}  ·  {note['verification_status']}"
                listing.insert("end", label[:110])
            status.configure(text=f"{len(items)} note(s). Drafts are not used until you approve them.")

        def selected_note() -> dict | None:
            selection = listing.curselection()
            return note_rows[selection[0]] if selection and selection[0] < len(note_rows) else None

        def refresh() -> None:
            def worker():
                try:
                    items = self._request("/api/knowledge/notes")
                    self._ui(render, items)
                except Exception as exc:
                    self._ui(status.configure, text=f"Could not load notes: {exc}")
            threading.Thread(target=worker, daemon=True).start()

        def update_status(path: str, payload: dict | None, success: str) -> None:
            def worker():
                try:
                    self._request(path, payload, method="POST" if payload is None else "PUT")
                    self._ui(status.configure, text=success)
                    refresh()
                except Exception as exc:
                    self._ui(status.configure, text=f"Could not update note: {exc}")
            threading.Thread(target=worker, daemon=True).start()

        def add_note() -> None:
            self._edit_knowledge_note(dialog, None, refresh, status)

        def edit_note() -> None:
            note = selected_note()
            if not note:
                status.configure(text="Select a note to edit.")
                return
            if note["status"] == "archived":
                status.configure(text="Archived notes cannot be edited.")
                return
            self._edit_knowledge_note(dialog, note, refresh, status)

        def approve_note() -> None:
            note = selected_note()
            if not note:
                status.configure(text="Select a draft note to approve.")
                return
            if note["status"] != "draft":
                status.configure(text="Only draft notes need approval.")
                return
            update_status(f"/api/knowledge/notes/{note['id']}/approve", None,
                          "Approved. This note is now eligible for local retrieval.")

        def archive_note() -> None:
            note = selected_note()
            if not note:
                status.configure(text="Select a note to archive.")
                return
            update_status(f"/api/knowledge/notes/{note['id']}/archive", None,
                          "Archived. This note will no longer be retrieved.")

        def delete_note() -> None:
            note = selected_note()
            if not note:
                status.configure(text="Select a note to delete.")
                return
            if not messagebox.askyesno(
                "Delete knowledge note?",
                f"Permanently delete '{note['title']}' from this computer? This cannot be undone.",
                parent=dialog,
            ):
                return
            def worker():
                try:
                    self._request(f"/api/knowledge/notes/{note['id']}", method="DELETE")
                    self._ui(status.configure, text="Note deleted.")
                    refresh()
                except Exception as exc:
                    self._ui(status.configure, text=f"Could not delete note: {exc}")
            threading.Thread(target=worker, daemon=True).start()

        for label, action in (("Add draft", add_note), ("Edit", edit_note), ("Approve", approve_note),
                              ("Archive", archive_note), ("Delete", delete_note)):
            ttk.Button(controls, text=label, style="Secondary.TButton", command=action).pack(side="left", padx=(0, 6))
        ttk.Button(controls, text="Refresh", style="Secondary.TButton", command=refresh).pack(side="left")
        ttk.Button(controls, text="Close", style="Secondary.TButton", command=dialog.destroy).pack(side="right")
        render(notes)

    def _edit_knowledge_note(self, parent: tk.Toplevel, note: dict | None,
                             refresh, status_label: ttk.Label) -> None:
        editor = tk.Toplevel(parent)
        editor.title("Edit Persona knowledge draft" if note else "Add Persona knowledge draft")
        editor.geometry("620x560")
        editor.transient(parent)
        frame = ttk.Frame(editor, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Notes are stored locally and are only added to local model context after approval.",
                  style="CardMuted.TLabel", wraplength=570).pack(anchor="w", pady=(0, 8))

        ttk.Label(frame, text="Title").pack(anchor="w", pady=(8, 3))
        title = ttk.Entry(frame)
        title.pack(fill="x")
        title.insert(0, note.get("title", "") if note else "")

        ttk.Label(frame, text="Source or verification reference (optional)").pack(anchor="w", pady=(8, 3))
        source = ttk.Entry(frame)
        source.pack(fill="x")
        source.insert(0, note.get("source", "") if note else "")

        ttk.Label(frame, text="Verification").pack(anchor="w", pady=(8, 3))
        verification = tk.StringVar(value=note.get("verification_status", "unverified") if note else "unverified")
        ttk.Combobox(frame, textvariable=verification, values=("unverified", "verified"),
                     state="readonly", width=18).pack(anchor="w")

        ttk.Label(
            frame,
            text=f"Note content (max {MAX_KNOWLEDGE_CONTENT_CHARS} characters)",
        ).pack(anchor="w", pady=(8, 3))
        content = tk.Text(frame, height=12, wrap="word")
        content.pack(fill="both", expand=True)
        if note:
            content.insert("1.0", note.get("content", ""))

        def save() -> None:
            payload = {
                "title": title.get().strip(), "source": source.get().strip(),
                "verification_status": verification.get(),
                "content": content.get("1.0", "end-1c").strip(),
            }
            if not payload["title"] or not payload["content"]:
                messagebox.showwarning("Persona knowledge", "Enter a title and note content.", parent=editor)
                return
            if (
                len(payload["title"]) > MAX_KNOWLEDGE_TITLE_CHARS
                or len(payload["source"]) > MAX_KNOWLEDGE_SOURCE_CHARS
                or len(payload["content"]) > MAX_KNOWLEDGE_CONTENT_CHARS
            ):
                messagebox.showwarning("Persona knowledge", "One or more fields exceed their length limit.", parent=editor)
                return

            def worker():
                try:
                    if note:
                        self._request(f"/api/knowledge/notes/{note['id']}", payload, method="PUT")
                        message = "Saved as a draft. Approve it again before local retrieval."
                    else:
                        self._request("/api/knowledge/notes", payload)
                        message = "Draft saved. Approve it before local retrieval."
                    self._ui(status_label.configure, text=message)
                    self._ui(editor.destroy)
                    refresh()
                except Exception as exc:
                    self._ui(messagebox.showerror, "Persona knowledge", self._error_text(exc), parent=editor)
            threading.Thread(target=worker, daemon=True).start()

        ttk.Button(frame, text="Save draft", style="Primary.TButton", command=save).pack(anchor="e", pady=(8, 0))

    def _show_profile(self, profile: dict) -> None:
        dialog = tk.Toplevel(self.window)
        dialog.title("Persona profile")
        dialog.geometry("580x580")
        dialog.transient(self.window)
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        fields = {}
        for key, label, height in (("name", "Assistant name", 1),
                                   ("instructions", "Instructions", 5),
                                   ("memory", "Saved preferences and project context", 5)):
            ttk.Label(frame, text=label).pack(anchor="w", pady=(8, 3))
            widget = tk.Text(frame, height=height, wrap="word")
            widget.insert("1.0", profile[key])
            widget.pack(fill="x")
            fields[key] = widget
        ttk.Label(frame, text="Shared across all clients. Approved cloud requests include this context.",
                  wraplength=520).pack(anchor="w", pady=10)
        status = tk.StringVar()
        ttk.Label(frame, textvariable=status, wraplength=520).pack(anchor="w")

        def save():
            payload = {key: widget.get("1.0", "end-1c") for key, widget in fields.items()}
            payload["revision"] = profile["revision"]
            button.configure(state="disabled")

            def submit():
                try:
                    updated = self._request("/api/profile", payload, method="PUT")
                    self._ui(self._apply_profile, updated)
                    self._ui(dialog.destroy)
                except Exception as exc:
                    self._ui(status.set, self._error_text(exc))
                    self._ui(button.configure, state="normal")
            threading.Thread(target=submit, daemon=True).start()

        button = ttk.Button(frame, text="Save profile", command=save)
        button.pack(anchor="e", pady=8)

    def _append(self, speaker: str, text: str) -> None:
        self.transcript.configure(state="normal")
        if getattr(self, "empty_chat_visible", False):
            self.transcript.delete("1.0", "end")
            self.empty_chat_visible = False
        tag = "user" if speaker == "You" else "assistant"
        self.transcript.insert("end", f"{speaker}\\n", tag)
        self.transcript.insert("end", f"{text}\\n\\n", "body")
        self.transcript.see("end")
        self.transcript.configure(state="disabled")

    def _request(self, path: str, payload: dict | None = None, method: str | None = None,
                 timeout: float = 20) -> dict:
        request_method = (method or ("POST" if payload is not None else "GET")).upper()
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            f"{BASE_URL}{path}", data=data,
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            method=request_method,
        )
        context = ssl.create_default_context(cafile=TLS_CA_FILE) if BASE_URL.startswith("https://") else None
        # Retry one transient failure only for safe reads. The public IP action is
        # excluded because it deliberately contacts an external lookup provider.
        attempts = 2 if request_method == "GET" and not path.startswith("/api/ip/external") else 1
        for attempt in range(attempts):
            try:
                with urlopen(request, timeout=timeout, context=context) as response:
                    return json.loads(response.read().decode("utf-8"))
            except HTTPError:
                raise
            except (URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                detail = str(reason).lower()
                transient = (
                    isinstance(reason, (TimeoutError, ConnectionRefusedError,
                                        ConnectionResetError, ConnectionAbortedError))
                    or "timed out" in detail
                    or "connection reset" in detail
                )
                if not transient or attempt + 1 >= attempts:
                    raise
                time.sleep(0.35)
        raise RuntimeError("The local service did not return a response.")

    def manage_handoffs(self) -> None:
        dialog = tk.Toplevel(self.window)
        dialog.title("Cross-project handoffs")
        dialog.geometry("900x650")
        dialog.transient(self.window)
        dialog.configure(bg=self.colors["panel"])
        outer = ttk.Frame(dialog, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Owner-reviewed task checkpoints", style="Section.TLabel").pack(anchor="w")
        ttk.Label(outer, text="Imported packets never execute on arrival. Only listed fixed read-only checks can be queued.",
                  style="CardMuted.TLabel").pack(anchor="w", pady=(2, 10))
        content = ttk.Frame(outer)
        content.pack(fill="both", expand=True)
        left = ttk.Frame(content)
        left.pack(side="left", fill="y", padx=(0, 12))
        listing = tk.Listbox(left, width=34, height=23, exportselection=False)
        listing.pack(fill="y", expand=True)
        right = ttk.Frame(content)
        right.pack(side="left", fill="both", expand=True)
        details = tk.Text(right, wrap="word", height=23, state="disabled", background="#111b2e",
                          foreground="#e8eff8", insertbackground="#e8eff8", relief="flat", padx=10, pady=8)
        details.pack(fill="both", expand=True)
        actions = ttk.Frame(outer)
        actions.pack(fill="x", pady=(10, 0))
        rows: list[dict] = []
        selected: dict | None = None

        def show_selected(_event=None):
            nonlocal selected
            indexes = listing.curselection()
            selected = rows[indexes[0]] if indexes else None
            details.configure(state="normal")
            details.delete("1.0", "end")
            if selected:
                packet = selected.get("packet", {})
                details.insert("end", f"{packet.get('title','')}\nStatus: {selected.get('status')}\n"
                               f"Priority: {packet.get('priority')}\nProjects: "
                               f"{', '.join(ref.get('project_id','') for ref in packet.get('project_refs',[]))}\n\n"
                               f"Phone approval request: {'yes · ' + str(selected.get('approval_requested_at')) if selected.get('approval_requested_at') else 'no'}\n\n"
                               f"Objective\n{packet.get('objective','')}\n\nProgress\n"
                               f"{packet.get('progress',{}).get('summary','')}\n\nNext actions\n")
                for action in selected.get("actions", []):
                    details.insert("end", f"• {action.get('action_id')} [{action.get('status')}] "
                                   f"{action.get('description')}\n")
                    if action.get("result") is not None:
                        details.insert("end", json.dumps(action["result"], ensure_ascii=False, indent=2)[:6000] + "\n")
                details.insert("end", "\nOwner decisions needed\n")
                for decision in packet.get("owner_decisions_needed", []):
                    details.insert("end", f"• {decision}\n")
                details.insert("end", "\nNo cloud model is used. Evidence paths are references only and are not opened automatically.")
            details.configure(state="disabled")

        def refresh():
            nonlocal rows
            try:
                rows = self._request("/api/handoffs", timeout=15)
                listing.delete(0, "end")
                for item in rows:
                    packet = item.get("packet", {})
                    listing.insert("end", f"{item.get('status')} · {packet.get('title','(untitled)')[:40]}")
                if rows:
                    listing.selection_set(0)
                    show_selected()
                else:
                    details.configure(state="normal")
                    details.delete("1.0", "end")
                    details.insert("end", "No handoffs are stored. Import a reviewed JSON checkpoint to begin.")
                    details.configure(state="disabled")
            except Exception as exc:
                messagebox.showerror("Cross-project handoffs", self._error_text(exc), parent=dialog)

        def import_packet():
            path = filedialog.askopenfilename(parent=dialog, title="Import handoff packet",
                                              filetypes=[("JSON handoff", "*.json"), ("All files", "*.*")])
            if not path:
                return
            try:
                packet = json.loads(Path(path).read_text(encoding="utf-8"))
                response = self._request("/api/handoffs/import", packet, timeout=15)
                messagebox.showinfo("Handoff imported", "Packet saved for owner review. No action was started.", parent=dialog)
                refresh()
            except Exception as exc:
                messagebox.showerror("Handoff import", self._error_text(exc), parent=dialog)

        def decide(decision: str):
            if not selected:
                return
            approved_text = ("Accept this packet into Persona's bounded task queue? Acceptance does not authorize system, "
                             "network, device, account, or irreversible changes. Each runnable check still uses only a fixed read-only job.")
            if decision == "accept" and not messagebox.askyesno("Accept handoff?", approved_text, parent=dialog):
                return
            if decision == "reject" and not messagebox.askyesno("Reject handoff?", "Reject this imported packet?", parent=dialog):
                return
            try:
                self._request(f"/api/handoffs/{selected['handoff_id']}/decision", {"decision": decision}, timeout=15)
                refresh()
            except Exception as exc:
                messagebox.showerror("Handoff decision", self._error_text(exc), parent=dialog)

        def run_action():
            if not selected:
                return
            runnable = next((item for item in selected.get("actions", [])
                             if item.get("mode") == "read_only_check" and item.get("status") == "pending"), None)
            if not runnable:
                messagebox.showinfo("Run a fixed check", "There are no pending fixed read-only checks.", parent=dialog)
                return
            prompt = (f"Run {runnable.get('job_type')}?\n\n{runnable.get('description')}\n\n"
                      "This uses a local fixed read-only check and sends no data to a cloud provider.")
            if not messagebox.askyesno("Run fixed read-only check", prompt, parent=dialog):
                return
            try:
                self._request(f"/api/handoffs/{selected['handoff_id']}/actions/{runnable['action_id']}/run", {}, timeout=15)
                refresh()
            except Exception as exc:
                messagebox.showerror("Run handoff action", self._error_text(exc), parent=dialog)

        def cancel_or_delete():
            if not selected:
                return
            try:
                if selected.get("status") in {"completed", "rejected", "cancelled"}:
                    self._request(f"/api/handoffs/{selected['handoff_id']}", method="DELETE", timeout=15)
                else:
                    if not messagebox.askyesno("Cancel handoff?", "Cancel this checkpoint? A running bounded check must finish first.", parent=dialog):
                        return
                    self._request(f"/api/handoffs/{selected['handoff_id']}/cancel", {}, timeout=15)
                refresh()
            except Exception as exc:
                messagebox.showerror("Handoff", self._error_text(exc), parent=dialog)

        ttk.Button(actions, text="Import JSON…", command=import_packet).pack(side="left")
        ttk.Button(actions, text="Refresh", command=refresh).pack(side="left", padx=6)
        ttk.Button(actions, text="Accept", command=lambda: decide("accept")).pack(side="left")
        ttk.Button(actions, text="Reject", command=lambda: decide("reject")).pack(side="left", padx=6)
        ttk.Button(actions, text="Run next read-only check", command=run_action).pack(side="left")
        ttk.Button(actions, text="Cancel / Delete", command=cancel_or_delete).pack(side="left", padx=6)
        listing.bind("<<ListboxSelect>>", show_selected)
        refresh()

    @staticmethod
    def _error_text(exc: Exception) -> str:
        if isinstance(exc, HTTPError):
            if exc.code == 401:
                return "Persona could not authorize this request (HTTP 401). Close and reopen the desktop app to reload its local settings."
            if exc.code == 404:
                return "This option is missing from the running service version (HTTP 404). Restart Persona Server, then reopen the desktop app."
            if exc.code >= 500:
                return f"The Persona service reported a server error (HTTP {exc.code}). Check the project server log."
            return f"The Persona service rejected this request (HTTP {exc.code} {exc.reason})."
        reason = getattr(exc, "reason", exc)
        detail = str(reason)
        lower = detail.lower()
        if "timed out" in lower:
            return "Persona's secure local service did not respond in time. It may be busy; wait a moment and try again."
        if "certificate verify failed" in lower:
            return "Persona could not verify its local secure connection. Refresh the certificate setup before reconnecting."
        if "actively refused" in lower or "connection refused" in lower:
            return "Persona's local service is not accepting connections. Use the service control at the top of the window to start it."
        return f"{type(exc).__name__}: {detail}"

    def start_redmi_audit(self) -> None:
        approved = messagebox.askyesno(
            "Start Redmi read-only audit",
            "This checks Android Platform-Tools and, if you connect exactly one Redmi "
            "in Fastboot mode, reads a fixed set of device identity and boot status fields.\n\n"
            "It does not unlock, erase, flash, reboot, or change phone settings. The device "
            "serial is not saved. Start the audit now?",
            parent=self.window,
        )
        if not approved:
            return
        self.redmi_audit_button.configure(state="disabled")
        self.status.set("Redmi audit queued")

        def run() -> None:
            try:
                job = self._request("/api/tasks/redmi-fastboot-audit", {}, timeout=20)
                job_id = job.get("id")
                if not job_id:
                    raise RuntimeError("The local service did not return an audit task ID.")
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline:
                    current = self._request(f"/api/tasks/{job_id}", timeout=15)
                    if current.get("status") in {"succeeded", "failed", "cancelled"}:
                        self._ui(self._show_redmi_audit_result, current)
                        return
                    time.sleep(0.75)
                self._ui(messagebox.showinfo, "Redmi read-only audit",
                         f"The audit is still {current.get('status', 'running')}. You can check "
                         "Persona background tasks later.", parent=self.window)
            except Exception as exc:
                self._ui(messagebox.showerror, "Redmi read-only audit", self._error_text(exc), parent=self.window)
            finally:
                self._ui(self.redmi_audit_button.configure, state="normal")
                status_text = (
                    "Connected to the local service."
                    if self.service_ready
                    else "The local service is unavailable."
                )
                self._ui(self.status.set, status_text)

        threading.Thread(target=run, daemon=True).start()

    def start_local_checks(self) -> None:
        approved = messagebox.askyesno(
            "Run Persona's local checks",
            "Persona will summarize counts and a few pending items from the project TODO, "
            "then run read-only integrity and dependency checks, and list file metadata from "
            "fixed approved source folders. The inventory lists relative paths, sizes, and dates; "
            "it does not read file contents. No chat or knowledge-note contents are read, and "
            "nothing is installed or changed. Continue?",
            parent=self.window,
        )
        if not approved:
            return
        self.local_checks_button.configure(state="disabled")
        self.status.set("Running local Persona checks…")

        def run() -> None:
            checks = (
                ("/api/tasks/todo-summary", "todo_summary"),
                ("/api/tasks/database-integrity", "database_integrity_check"),
                ("/api/tasks/dependency-status", "dependency_status"),
                ("/api/tasks/source-inventory", "approved_source_inventory"),
            )
            results: list[dict] = []
            try:
                for endpoint, expected_type in checks:
                    job = self._request(endpoint, {}, timeout=20)
                    job_id = job.get("id")
                    if not job_id:
                        raise RuntimeError("The local service did not return a task ID.")
                    deadline = time.monotonic() + 120
                    while time.monotonic() < deadline:
                        current = self._request(f"/api/tasks/{job_id}", timeout=15)
                        if current.get("job_type") != expected_type:
                            raise RuntimeError("Persona returned an unexpected task type.")
                        if current.get("status") in {"succeeded", "failed", "cancelled"}:
                            results.append(current)
                            break
                        time.sleep(0.5)
                    else:
                        results.append(current)
                        break
                self._ui(self._show_local_checks_result, results)
            except Exception as exc:
                self._ui(messagebox.showerror, "Persona local checks", self._error_text(exc), parent=self.window)
            finally:
                self._ui(self.local_checks_button.configure, state="normal")
                status_text = (
                    "Connected to the local service."
                    if self.service_ready
                    else "The local service is unavailable."
                )
                self._ui(self.status.set, status_text)

        threading.Thread(target=run, daemon=True).start()

    def _show_local_checks_result(self, jobs: list[dict]) -> None:
        lines: list[str] = []
        for job in jobs:
            job_type = job.get("job_type")
            labels = {
                "todo_summary": "Project TODO",
                "database_integrity_check": "Persona databases",
                "dependency_status": "Project dependencies",
                "approved_source_inventory": "Approved source inventory",
            }
            label = labels.get(job_type, "Persona task")
            if job.get("status") != "succeeded":
                lines.append(f"{label}: {job.get('error') or 'Check did not complete.'}")
                continue
            result = job.get("result") or {}
            if job_type == "todo_summary":
                lines.append(
                    f"Project TODO: {result.get('open_count', '?')} open, "
                    f"{result.get('completed_count', '?')} completed."
                )
                for item in result.get("open_items", [])[:8]:
                    lines.append(f"• {item.get('item', '')}")
                if result.get("open_items_truncated"):
                    lines.append("More pending items remain in the TODO list.")
            elif job_type == "database_integrity_check":
                databases = result.get("databases") or {}
                for name in ("sessions", "usage"):
                    check = databases.get(name) or {}
                    lines.append(
                        f"{name.title()} database: {check.get('state', 'unknown')} "
                        f"(quick check: {check.get('quick_check') or 'unavailable'})."
                    )
                notes = result.get("knowledge_note_counts")
                if notes is not None:
                    lines.append(
                        "Knowledge notes: " + ", ".join(
                            f"{name} {count}" for name, count in notes.items()
                        ) + "."
                    )
                lines.append("Chat and knowledge-note contents were not read.")
            elif job_type == "approved_source_inventory":
                lines.append(
                    f"Approved source inventory: {result.get('file_count', 0)} files; "
                    f"total source size {result.get('total_source_bytes', 0)} bytes; "
                    "file contents were not read."
                )
                for item in result.get("files", [])[:12]:
                    lines.append(f"• {item.get('path', '')} ({item.get('size_bytes', 0)} bytes)")
                if result.get("listing_truncated") or result.get("scan_truncated"):
                    lines.append("The displayed inventory was capped; use the task result for its full bounded listing.")
            else:
                packages = result.get("packages") or []
                lines.append(
                    f"Dependencies: {result.get('state', 'unknown')}; "
                    f"{result.get('direct_requirement_count', 0)} project packages; "
                    f"{result.get('mismatch_count', 0)} version mismatches."
                )
                pip_check = result.get("pip_check") or {}
                lines.append(f"pip check: {pip_check.get('state', 'unknown')}.")
                for package in packages[:8]:
                    if not package.get("matches_requirement"):
                        version = package.get("installed_version") or "not installed"
                        lines.append(f"{package.get('name', 'Package')}: {version} needs review.")
                if result.get("parse_issue_count"):
                    lines.append("Some requirement entries could not be checked; review requirements.txt.")
        if not lines:
            lines = ["No task result was returned. Check Persona's task history and try again."]
        if any(job.get("status") != "succeeded" for job in jobs):
            messagebox.showwarning("Persona local checks", "\n".join(lines), parent=self.window)
        else:
            messagebox.showinfo("Persona local checks", "\n".join(lines), parent=self.window)

    def start_router_audit(self) -> None:
        approved = messagebox.askyesno(
            "Run R6080 read-only audit",
            "Persona will connect to the configured OpenWrt router using its dedicated SSH identity and run a fixed, read-only audit of its model and firmware, storage, routes, VPN status, configured client routing policies, and available package updates.\n\n"
            "The key cannot open a shell or forward connections. This audit will not edit settings, install packages, or apply firmware. Continue?",
            parent=self.window,
        )
        if not approved:
            return
        self.router_audit_button.configure(state="disabled")
        self.status.set("Checking the R6080 router…")

        def run() -> None:
            try:
                job = self._request("/api/tasks/r6080-audit", {}, timeout=20)
                job_id = job.get("id")
                if not job_id:
                    raise RuntimeError("Persona did not return a router-audit task ID.")
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline:
                    current = self._request(f"/api/tasks/{job_id}", timeout=15)
                    if current.get("job_type") != "r6080_read_only_audit":
                        raise RuntimeError("Persona returned an unexpected task type.")
                    if current.get("status") in {"succeeded", "failed", "cancelled"}:
                        self._ui(self._show_router_audit_result, current)
                        return
                    time.sleep(0.75)
                self._ui(messagebox.showinfo, "R6080 read-only audit",
                         f"The audit is still {current.get('status', 'running')}. You can check Persona background tasks later.",
                         parent=self.window)
            except Exception as exc:
                self._ui(messagebox.showerror, "R6080 read-only audit", self._error_text(exc), parent=self.window)
            finally:
                self._ui(self.router_audit_button.configure, state="normal")
                status_text = "Connected to the local service." if self.service_ready else "The local service is unavailable."
                self._ui(self.status.set, status_text)

        threading.Thread(target=run, daemon=True).start()

    def _show_router_audit_result(self, job: dict) -> None:
        if job.get("status") != "succeeded":
            detail = job.get("error") or f"Task status: {job.get('status')}"
            messagebox.showerror("R6080 read-only audit", detail, parent=self.window)
            return
        result = job.get("result") or {}
        state = result.get("state", "unknown")
        sections = result.get("sections") or {}
        if state in {"not_configured", "invalid_configuration", "key_not_installed", "host_key_rejected"}:
            messagebox.showinfo("R6080 read-only audit", result.get("message", "Router access is not ready."), parent=self.window)
            return
        labels = {
            "system_board": "Router and firmware",
            "overlay": "Router storage",
            "ip_rules": "Routing rules",
            "firestick_248": "Client A routing",
            "lr_left_217": "Client B routing",
            "wireguard_status": "WireGuard status",
            "package_upgrades": "Available package updates",
        }
        lines = ["Read-only audit: " + ("complete" if state == "ok" else state) + ".", ""]
        for name, label in labels.items():
            value = str(sections.get(name, "")).strip()
            if not value:
                continue
            lines.append(label + ":")
            lines.extend(value.splitlines()[:8])
            lines.append("")
        lines.append("No router settings were changed.")
        messagebox.showinfo("R6080 read-only audit", "\n".join(lines)[:6000], parent=self.window)

    def start_rea_health_check(self) -> None:
        approved = messagebox.askyesno(
            "Check REA connection",
            "Persona will start the fixed REA connection in Debian/WSL and check its MCP handshake. "
            "This may use extra memory while the check runs. Persona will not list REA tools, "
            "open project files, or make changes. Continue?",
            parent=self.window,
        )
        if not approved:
            return
        self.rea_health_button.configure(state="disabled")
        self.status.set("Checking the REA connection…")

        def run() -> None:
            try:
                job = self._request("/api/tasks/rea-health", {}, timeout=20)
                job_id = job.get("id")
                if not job_id:
                    raise RuntimeError("Persona did not return a REA health-check task ID.")
                deadline = time.monotonic() + 150
                while time.monotonic() < deadline:
                    current = self._request(f"/api/tasks/{job_id}", timeout=15)
                    if current.get("job_type") != "rea_health_status":
                        raise RuntimeError("Persona returned an unexpected REA task type.")
                    if current.get("status") in {"succeeded", "failed", "cancelled"}:
                        self._ui(self._show_rea_health_result, current)
                        return
                    time.sleep(0.75)
                self._ui(messagebox.showinfo, "REA connection check",
                         "The check is still running. Review Persona's background task status later.",
                         parent=self.window)
            except Exception as exc:
                self._ui(messagebox.showerror, "REA connection check", self._error_text(exc), parent=self.window)
            finally:
                self._ui(self.rea_health_button.configure, state="normal")
                status_text = "Connected to the local service." if self.service_ready else "The local service is unavailable."
                self._ui(self.status.set, status_text)

        threading.Thread(target=run, daemon=True).start()

    def _show_rea_health_result(self, job: dict) -> None:
        if job.get("status") != "succeeded":
            messagebox.showwarning(
                "REA connection check",
                "Persona could not complete the check. No REA tools or project files were accessed. "
                + str(job.get("error") or "Try again while Debian/WSL is available."),
                parent=self.window,
            )
            return
        result = job.get("result") or {}
        if result.get("state") == "ok":
            messagebox.showinfo(
                "REA connection check",
                f"REA {result.get('rea_version', 'version unknown')} is responding over its local MCP connection. "
                f"Protocol: {result.get('protocol_version', 'unknown')}. "
                "Persona did not list tools, inspect target data, check optional analyzers, or make changes.",
                parent=self.window,
            )
        else:
            messagebox.showwarning(
                "REA connection check",
                "The REA MCP handshake is unavailable or returned an unexpected server identity. "
                "No REA tools or project files were accessed. WSL may need attention.",
                parent=self.window,
            )

    def check_system_status(self) -> None:
        """Run the existing owner-only, read-only system inventory on demand."""
        self.system_status_button.configure(state="disabled")
        self.status.set("Checking local system…")

        def run() -> None:
            try:
                info = self._request("/api/system", timeout=20)
                summary = [
                    f"Device: {info.get('hostname', 'Unknown')}",
                    f"Windows: {info.get('os', 'Unknown')}",
                    f"CPU: {info.get('cpu_logical_cores', '?')} logical cores · {info.get('cpu_usage_percent', '?')}% busy",
                    f"Memory: {info.get('memory_available_gb', '?')} GB available of {info.get('memory_total_gb', '?')} GB",
                    f"Home drive: {info.get('home_disk_free_gb', '?')} GB free of {info.get('home_disk_total_gb', '?')} GB",
                ]
                ollama = info.get("ollama") or {}
                summary.append(
                    "Ollama: " + ("ready" if ollama.get("reachable") and ollama.get("model_installed")
                                  else "check needed")
                )
                self._ui(messagebox.showinfo, "Local system check", "\n".join(summary), parent=self.window)
            except Exception as exc:
                self._ui(messagebox.showerror, "Local system check", self._error_text(exc), parent=self.window)
            finally:
                self._ui(self.system_status_button.configure, state="normal")
                self._ui(self.status.set, "Connected to the local service." if self.service_ready
                         else "The local service is unavailable.")

        threading.Thread(target=run, daemon=True).start()

    def _show_redmi_audit_result(self, job: dict) -> None:
        if job.get("status") != "succeeded":
            detail = job.get("error") or f"Task status: {job.get('status')}"
            messagebox.showerror("Redmi read-only audit", detail, parent=self.window)
            return
        result = job.get("result") or {}
        if result.get("state") == "no_fastboot_device":
            messagebox.showinfo("Redmi read-only audit", result.get("message", "No Fastboot device detected."), parent=self.window)
        elif result.get("state") == "multiple_fastboot_devices":
            messagebox.showwarning("Redmi read-only audit", result.get("message", "More than one Fastboot device detected."), parent=self.window)
        else:
            details = [result.get("message", "Audit complete.")]
            for key, value in (result.get("values") or {}).items():
                details.append(f"{key}: {value.get('output', '')}")
            messagebox.showinfo("Redmi read-only audit", "\n".join(details), parent=self.window)

    def _background_server_is_starting(self) -> bool:
        project_root = os.path.normcase(str(ROOT.resolve()))
        for process in psutil.process_iter(["cmdline"]):
            try:
                command = process.info.get("cmdline") or []
                script_match = any(
                    Path(part.strip('"')).name.lower() == "start_background.pyw"
                    for part in command
                )
                command_text = os.path.normcase(" ".join(command))
                if script_match and project_root in command_text:
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return False

    def _start_service(self) -> None:
        service_connected = False
        self.service_ready = False
        if not TOKEN or TOKEN == "replace-with-a-long-random-secret":
            self._ui(self.status.set, "Set AI_API_TOKEN in the project's .env file first.")
            self._ui(self.service_control_button.configure, text="Start server", state="normal")
            return
        if not PYTHON.exists():
            self._ui(self.status.set, "The project environment is missing. Run install.ps1 first.")
            self._ui(self.service_control_button.configure, text="Start server", state="normal")
            return
        try:
            try:
                self._request("/api/health", timeout=3)
            except (URLError, HTTPError, TimeoutError):
                # The scheduled server can take a while to initialize on this
                # machine. Wait for it instead of launching a duplicate server.
                if not self._background_server_is_starting():
                    log = ROOT / "logs" / "desktop-server.log"
                    log.parent.mkdir(exist_ok=True)
                    log_handle = log.open("a", encoding="utf-8")
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    self.server = subprocess.Popen(
                        [str(PYTHON), str(ROOT / "run_server.py")],
                        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log_handle,
                        stderr=subprocess.STDOUT, creationflags=flags,
                    )
                startup_started = time.monotonic()
                next_status_update = SERVICE_STARTUP_STATUS_INTERVAL_SECONDS
                while time.monotonic() - startup_started < SERVICE_STARTUP_TIMEOUT_SECONDS:
                    if self.closing:
                        return
                    if self.server is not None and self.server.poll() is not None:
                        try:
                            self._request("/api/health", timeout=3)
                            break
                        except (URLError, HTTPError, TimeoutError):
                            if not self._background_server_is_starting():
                                raise RuntimeError("The local service stopped during startup. Check logs/desktop-server.log.")
                    try:
                        self._request("/api/health", timeout=3)
                        break
                    except (URLError, HTTPError, TimeoutError):
                        elapsed = time.monotonic() - startup_started
                        if elapsed >= next_status_update:
                            self._ui(
                                self.status.set,
                                f"Persona is still starting. Waiting for the local service ({int(elapsed)}s)…",
                            )
                            next_status_update += SERVICE_STARTUP_STATUS_INTERVAL_SECONDS
                        time.sleep(0.5)
                else:
                    raise RuntimeError(
                        "The local service did not become ready within 6 minutes. "
                        "Check logs/desktop-server.log."
                    )
            service_connected = True
            self.service_ready = True
            self._ui(self.status.set, "Connected to the local service.")
            self._ui(self.service_control_button.configure, text="Stop server", state="normal")
            self._refresh_budget()
            self._ui(self._apply_profile, self._request("/api/profile"))
            sessions = self._request("/api/sessions")
            if sessions:
                active = self._request(f"/api/sessions/{sessions[0]['id']}")
            else:
                active = self._request("/api/sessions", {"title": "New conversation"})
                sessions = [active]
            self._ui(self._display_session, active)
            self._ui(self._render_sessions, sessions)
        except Exception as exc:
            self.service_ready = service_connected
            self._ui(self.status.set, f"Could not start the local service: {exc}")
            button_text = "Stop server" if service_connected or (self.server and self.server.poll() is None) else "Start server"
            self._ui(self.service_control_button.configure, text=button_text, state="normal")

    def toggle_server(self) -> None:
        if str(self.service_control_button.cget("text")).startswith("Stop"):
            if not messagebox.askyesno("Stop Independent AI", "Stop the local service? The iPhone and browser will disconnect until it is started again."):
                return
            self.service_control_button.configure(state="disabled", text="Stopping…")
            threading.Thread(target=self._stop_service_worker, daemon=True).start()
        else:
            self.service_control_button.configure(state="disabled", text="Starting…")
            threading.Thread(target=self._start_service, daemon=True).start()

    def _stop_service_worker(self) -> None:
        try:
            if self.server and self.server.poll() is None:
                self.server.terminate()
                try:
                    self.server.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.server.kill()
                    self.server.wait(timeout=5)
                self.server = None
            else:
                # The logon task may own the server process instead of this GUI.
                result = subprocess.run(
                    ["schtasks.exe", "/query", "/tn", r"\Independent AI Server", "/fo", "LIST"],
                    capture_output=True, text=True, timeout=10, check=False,
                )
                if result.returncode == 0 and "running" in result.stdout.lower():
                    stopped = subprocess.run(
                        ["schtasks.exe", "/end", "/tn", r"\Independent AI Server"],
                        capture_output=True, text=True, timeout=15, check=False,
                    )
                    if stopped.returncode != 0:
                        detail = (stopped.stderr or stopped.stdout).strip()
                        # Fall through to the project-path-checked process stop below.
                        self._ui(self.status.set, detail or "Stopping the background server process…")

                # The scheduled task may run under a different launcher than the GUI.
                # Stop only Python processes whose script and working directory are this project.
                project_root = os.path.normcase(str(ROOT.resolve()))
                targets = []
                for process in psutil.process_iter(["cmdline", "cwd"]):
                    try:
                        if process.pid == os.getpid():
                            continue
                        command = process.info.get("cmdline") or []
                        command_text = os.path.normcase(" ".join(command))
                        working = os.path.normcase(process.info.get("cwd") or "")
                        script_match = any(
                            Path(part.strip('"')).name.lower() in {"run_server.py", "start_background.pyw"}
                            for part in command
                        )
                        if script_match and (project_root in command_text or working == project_root):
                            targets.append(process)
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        continue
                for process in targets:
                    try:
                        process.terminate()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                if targets:
                    _, alive = psutil.wait_procs(targets, timeout=8)
                    for process in alive:
                        try:
                            process.kill()
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass

            # Verify that the service has actually stopped responding.
            for _ in range(12):
                try:
                    self._request("/api/health")
                except (URLError, HTTPError, TimeoutError, OSError):
                    self.service_ready = False
                    self._ui(self.status.set, "Server stopped. Sign-in auto-start remains enabled.")
                    self._ui(self.service_control_button.configure, text="Start server", state="normal")
                    return
                time.sleep(0.5)
            raise RuntimeError("The service still responds. Another process may be serving port 8000.")
        except Exception as exc:
            self._ui(self.status.set, f"Could not stop the local service: {exc}")
            self._ui(self.service_control_button.configure, text="Stop server", state="normal")

    def _render_sessions(self, sessions: list[dict]) -> None:
        self.sessions = sessions
        self.session_rows = [item["id"] for item in sessions]
        self.session_list.delete(0, "end")
        for item in sessions:
            title = item.get("title") or "New conversation"
            self.session_list.insert("end", f"{title[:29]}")
        if self.current_session_id in self.session_rows:
            index = self.session_rows.index(self.current_session_id)
            self.session_list.selection_clear(0, "end")
            self.session_list.selection_set(index)
            self.session_list.see(index)

    def _display_session(self, session: dict) -> None:
        self.current_session_id = session["id"]
        self.session_title.set(session.get("title") or "New conversation")
        self.route_status.set("Saved locally · local-first")
        self.empty_chat_visible = False
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        messages = session.get("messages", [])
        if not messages:
            self.transcript.configure(state="normal")
            self.transcript.insert("1.0", "What would you like to work on today?\n\nYour chats stay on this computer. Cloud use always needs your approval.", "welcome")
            self.transcript.configure(state="disabled")
            self.empty_chat_visible = True
        for message in messages:
            speaker = "You" if message["role"] == "user" else self.assistant_name
            content = message["content"]
            if message.get("provider"):
                details = [message.get("provider"), message.get("model"), message.get("route_reason")]
                details = [str(item) for item in details if item]
                cost = message.get("estimated_cost_usd")
                if cost is not None:
                    details.append(f"estimated ${float(cost):.6f}")
                content += "\n[" + " · ".join(details) + "]"
            self._append(speaker, content)
        if self.session_rows:
            self._render_sessions(self.sessions)

    def _refresh_sessions(self) -> None:
        try:
            self._ui(self._render_sessions, self._request("/api/sessions"))
        except Exception as exc:
            self._ui(self.route_status.set, f"Session list unavailable: {exc}")

    def new_session(self) -> None:
        self.new_session_button.configure(state="disabled")
        threading.Thread(target=self._create_session_worker, daemon=True).start()

    def _create_session_worker(self) -> None:
        try:
            session = self._request("/api/sessions", {"title": "New conversation"})
            sessions = self._request("/api/sessions")
            self._ui(self._display_session, session)
            self._ui(self._render_sessions, sessions)
        except Exception as exc:
            self._ui(self.route_status.set, f"Could not create session: {exc}")
        finally:
            self._ui(self.new_session_button.configure, state="normal")

    def create_pairing_code(self) -> None:
        self.pair_button.configure(state="disabled")
        threading.Thread(target=self._create_pairing_code_worker, daemon=True).start()

    def _create_pairing_code_worker(self) -> None:
        try:
            pairing = self._request("/api/devices/pairing-code", {})
            message = (f"Enter this one-time code in the phone companion:\n\n{pairing['code']}\n\n"
                       "It expires in 3 minutes and can only be used once. Keep it private.\n\n"
                       "After the phone submits it, approve that device in Manage paired phones. "
                       "Only approve a device you personally own.")
            self._ui(messagebox.showinfo, "Pair phone", message, parent=self.window)
        except Exception as exc:
            self._ui(messagebox.showerror, "Pair phone", f"Could not create a pairing code: {exc}", parent=self.window)
        finally:
            self._ui(self.pair_button.configure, state="normal")

    def create_qr_pairing(self) -> None:
        self.qr_pair_button.configure(state="disabled")
        threading.Thread(target=self._create_qr_pairing_worker, daemon=True).start()

    def _create_qr_pairing_worker(self) -> None:
        try:
            pairing = self._request("/api/devices/pairing-code", {})
            pairing_url = build_phone_pairing_url(pairing["code"])
            qr_matrix = segno.make(pairing_url, error="m").matrix
            self._ui(self._show_qr_pairing, qr_matrix, pairing["code"], pairing["expires_in_seconds"])
        except Exception as exc:
            self._ui(messagebox.showerror, "Pair phone with QR", self._error_text(exc), parent=self.window)
        finally:
            self._ui(self.qr_pair_button.configure, state="normal")

    def _show_qr_pairing(self, qr_matrix, pairing_code: str, expires_in: int) -> None:
        dialog = tk.Toplevel(self.window)
        dialog.title("Pair your phone")
        dialog.configure(bg=self.colors["panel"])
        dialog.transient(self.window)
        dialog.grab_set()
        dialog.geometry("460x560")
        dialog.resizable(False, False)
        ttk.Label(dialog, text="Scan with your phone camera", style="Card.TLabel",
                  font=("Segoe UI", 13, "bold")).pack(pady=(16, 4))
        ttk.Label(dialog, text="Use only a phone or handheld device you own. The code expires in 3 minutes.",
                  style="CardMuted.TLabel", wraplength=410, justify="center").pack(padx=18, pady=(0, 10))
        canvas_size = 340
        canvas = tk.Canvas(dialog, width=canvas_size, height=canvas_size,
                           background="white", highlightthickness=0)
        canvas.pack(padx=12, pady=4)
        modules = len(qr_matrix)
        module_size = canvas_size / (modules + 8)
        for y, row in enumerate(qr_matrix):
            for x, dark in enumerate(row):
                if dark:
                    left = (x + 4) * module_size
                    top = (y + 4) * module_size
                    canvas.create_rectangle(left, top, left + module_size + 0.3,
                                            top + module_size + 0.3, fill="#07111F", outline="")
        status = ttk.Label(dialog, text=f"Waiting for a scan and your approval · {expires_in} seconds",
                           style="CardMuted.TLabel", wraplength=420, justify="center")
        status.pack(padx=16, pady=(10, 6))
        ttk.Label(dialog, text="The phone remains locked until you approve its request here.",
                  style="CardMuted.TLabel", wraplength=410, justify="center").pack(padx=18, pady=(0, 8))
        ttk.Label(dialog, text="If scanning opens the page without sending a request, enter this one-time code on the phone:",
                  style="CardMuted.TLabel", wraplength=410, justify="center").pack(padx=18, pady=(2, 4))
        code_entry = ttk.Entry(dialog, justify="center", font=("Consolas", 11))
        code_entry.insert(0, pairing_code)
        code_entry.configure(state="readonly")
        code_entry.pack(fill="x", padx=45, pady=(0, 8))
        ttk.Button(dialog, text="Close", style="Secondary.TButton",
                   command=dialog.destroy).pack(pady=(0, 14))
        self._poll_qr_pair_requests(dialog, status, set())

    def _poll_qr_pair_requests(self, dialog: tk.Toplevel, status: ttk.Label, seen: set[str]) -> None:
        if not dialog.winfo_exists():
            return

        def worker():
            try:
                requests = self._request("/api/devices/pair-requests")
                self._ui(self._handle_qr_pair_requests, dialog, status, requests, seen)
            except Exception as exc:
                self._ui(self._show_qr_poll_error, dialog, status, seen, self._error_text(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _show_qr_poll_error(self, dialog: tk.Toplevel, status: ttk.Label,
                            seen: set[str], message: str) -> None:
        if not dialog.winfo_exists():
            return
        status.configure(text=f"Could not check pairing requests: {message}")
        dialog.after(2500, lambda: self._poll_qr_pair_requests(dialog, status, seen))

    def _handle_qr_pair_requests(self, dialog: tk.Toplevel, status: ttk.Label,
                                 requests: list[dict], seen: set[str]) -> None:
        if not dialog.winfo_exists():
            return
        for request in requests:
            request_id = request["request_id"]
            if request_id in seen:
                continue
            seen.add(request_id)
            device_name = request.get("name", "Handheld device")
            source_host = request.get("source_host") or "unknown network address"
            approve = messagebox.askyesno(
                "Approve your device?",
                f"Allow '{device_name}' from {source_host} to access Persona chats and saved sessions?\n\n"
                "Only approve this request if it came from a device you personally own.",
                parent=dialog,
            )
            threading.Thread(target=self._decide_qr_pair_request,
                             args=(request_id, approve, dialog, status), daemon=True).start()
        dialog.after(1400, lambda: self._poll_qr_pair_requests(dialog, status, seen))

    def _decide_qr_pair_request(self, request_id: str, approve: bool,
                                dialog: tk.Toplevel, status: ttk.Label) -> None:
        try:
            action = "approve" if approve else "reject"
            result = self._request(f"/api/devices/pair-requests/{request_id}/{action}", {})
            message = (f"Approved {result['name']}. Finish connecting on your phone."
                       if approve else "Unrecognized device request rejected.")
            self._ui(self._set_qr_pair_status, dialog, status, message)
        except Exception as exc:
            self._ui(self._retry_qr_pair_decision, dialog, status, self._error_text(exc))

    def _set_qr_pair_status(self, dialog: tk.Toplevel, status: ttk.Label, message: str) -> None:
        if dialog.winfo_exists():
            status.configure(text=message)

    def _retry_qr_pair_decision(self, dialog: tk.Toplevel, status: ttk.Label, message: str) -> None:
        if not dialog.winfo_exists():
            return
        status.configure(text=f"Could not apply pairing decision: {message}")
        dialog.after(1200, lambda: self._poll_qr_pair_requests(dialog, status, set()))

    def manage_devices(self) -> None:
        threading.Thread(target=self._load_devices_worker, daemon=True).start()

    def _load_devices_worker(self) -> None:
        try:
            devices = self._request("/api/devices")
            requests = self._request("/api/devices/pair-requests")
            self._ui(self._show_devices_dialog, devices, requests)
        except Exception as exc:
            self._ui(messagebox.showerror, "Paired phones", self._error_text(exc), parent=self.window)

    def _show_devices_dialog(self, devices: list[dict], requests: list[dict]) -> None:
        dialog = tk.Toplevel(self.window)
        dialog.title("Paired phones")
        dialog.configure(bg=self.colors["panel"])
        dialog.transient(self.window)
        dialog.grab_set()
        dialog.geometry("470x560")
        ttk.Label(dialog, text="Only paired phones can read sessions and send chats.",
                  style="CardMuted.TLabel", wraplength=430).pack(anchor="w", padx=14, pady=(14, 8))
        ttk.Label(dialog, text="Requests waiting for your approval", style="Section.TLabel").pack(anchor="w", padx=14, pady=(6, 4))
        pending_list = tk.Listbox(dialog, height=5, bg=self.colors["input"], fg=self.colors["text"],
                                  selectbackground=self.colors["accent_dark"], relief="flat",
                                  highlightthickness=0, font=("Segoe UI", 9))
        pending_list.pack(fill="x", padx=14, pady=(0, 6))
        pending_actions = ttk.Frame(dialog, style="Panel.TFrame")
        pending_actions.pack(fill="x", padx=14, pady=(0, 8))
        ttk.Label(dialog, text="Approve only devices you personally own.", style="CardMuted.TLabel").pack(anchor="w", padx=14, pady=(0, 6))
        ttk.Label(dialog, text="Paired devices", style="Section.TLabel").pack(anchor="w", padx=14, pady=(4, 4))
        listing = tk.Listbox(dialog, bg=self.colors["input"], fg=self.colors["text"],
                             selectbackground=self.colors["accent_dark"], relief="flat",
                             highlightthickness=0, font=("Segoe UI", 9))
        listing.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        controls = ttk.Frame(dialog, style="Panel.TFrame")
        controls.pack(fill="x", padx=14, pady=(4, 14))

        refresh_in_progress = False

        def update_lists(new_devices: list[dict], new_requests: list[dict]):
            nonlocal devices, requests
            if not dialog.winfo_exists():
                return
            devices, requests = new_devices, new_requests
            pending_list.delete(0, "end")
            for request in requests:
                pending_list.insert("end", f"{request['name']}  ·  {request['source_host']}  ·  awaiting approval")
            if not requests:
                pending_list.insert("end", "No pending requests")
            listing.delete(0, "end")
            for device in devices:
                last = device.get("last_used_at") or "never used"
                listing.insert("end", f"{device['name']}  ·  last used {last}")
            if not devices:
                listing.insert("end", "No phones paired")

        update_lists(devices, requests)

        def poll_devices():
            nonlocal refresh_in_progress
            if not dialog.winfo_exists():
                return
            if refresh_in_progress:
                dialog.after(1600, poll_devices)
                return
            refresh_in_progress = True

            def worker():
                try:
                    new_devices = self._request("/api/devices")
                    new_requests = self._request("/api/devices/pair-requests")
                    self._ui(update_lists, new_devices, new_requests)
                except Exception as exc:
                    self._ui(self.route_status.set, f"Paired phone refresh failed: {exc}")
                finally:
                    refresh_in_progress = False

                def schedule_next():
                    if dialog.winfo_exists():
                        dialog.after(1800, poll_devices)
                self._ui(schedule_next)

            threading.Thread(target=worker, daemon=True).start()

        def reload_dialog():
            threading.Thread(target=self._refresh_devices_lists_worker,
                             args=(dialog, update_lists), daemon=True).start()

        def decide_pending(approve: bool):
            selection = pending_list.curselection()
            if not selection or not requests:
                return
            request = requests[selection[0]]
            if approve and not messagebox.askyesno(
                "Approve this device?",
                f"Allow '{request['name']}' from {request['source_host']} to access Persona chats and saved sessions?\n\n"
                "Only approve a device you personally own.", parent=dialog,
            ):
                return
            threading.Thread(target=self._decide_device_request_worker,
                             args=(request["request_id"], approve, dialog), daemon=True).start()

        ttk.Button(pending_actions, text="Approve selected", style="Primary.TButton",
                   command=lambda: decide_pending(True)).pack(side="left", padx=(0, 6))
        ttk.Button(pending_actions, text="Reject selected", style="Secondary.TButton",
                   command=lambda: decide_pending(False)).pack(side="left")

        def revoke_selected():
            selection = listing.curselection()
            if not selection or not devices:
                return
            device = devices[selection[0]]
            if messagebox.askyesno("Revoke phone?", f"Remove access for {device['name']}?", parent=dialog):
                threading.Thread(target=self._revoke_device_worker,
                                 args=(device["id"], dialog), daemon=True).start()

        ttk.Button(controls, text="Revoke selected", style="Secondary.TButton",
                   command=revoke_selected).pack(side="left")
        ttk.Button(controls, text="Refresh", style="Secondary.TButton",
                   command=reload_dialog).pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Close", style="Secondary.TButton", command=dialog.destroy).pack(side="right")
        dialog.after(0, poll_devices)

    def _refresh_devices_lists_worker(self, dialog: tk.Toplevel, update_lists) -> None:
        try:
            devices = self._request("/api/devices")
            requests = self._request("/api/devices/pair-requests")
            self._ui(update_lists, devices, requests)
        except Exception as exc:
            self._ui(messagebox.showerror, "Paired phones", self._error_text(exc), parent=dialog)

    def _reload_devices_dialog_worker(self, dialog: tk.Toplevel) -> None:
        try:
            devices = self._request("/api/devices")
            requests = self._request("/api/devices/pair-requests")
            self._ui(dialog.destroy)
            self._ui(self._show_devices_dialog, devices, requests)
        except Exception as exc:
            self._ui(messagebox.showerror, "Paired phones", self._error_text(exc), parent=dialog)

    def _decide_device_request_worker(self, request_id: str, approve: bool,
                                      dialog: tk.Toplevel) -> None:
        try:
            action = "approve" if approve else "reject"
            self._request(f"/api/devices/pair-requests/{request_id}/{action}", {})
            self._reload_devices_dialog_worker(dialog)
        except Exception as exc:
            self._ui(messagebox.showerror, "Pairing request", self._error_text(exc), parent=dialog)

    def _revoke_device_worker(self, device_id: str, dialog: tk.Toplevel) -> None:
        try:
            self._request(f"/api/devices/{device_id}", method="DELETE")
            devices = self._request("/api/devices")
            requests = self._request("/api/devices/pair-requests")
            self._ui(dialog.destroy)
            self._ui(self._show_devices_dialog, devices, requests)
        except Exception as exc:
            self._ui(messagebox.showerror, "Revoke phone", self._error_text(exc), parent=self.window)

    def manage_agents(self) -> None:
        threading.Thread(target=self._load_agents_worker, daemon=True).start()

    def _load_agents_worker(self) -> None:
        try:
            self._ui(self._show_agents_dialog, self._request("/api/agents"))
        except Exception as exc:
            self._ui(messagebox.showerror, "Trusted PCs", self._error_text(exc), parent=self.window)

    def _show_agents_dialog(self, agents: list[dict]) -> None:
        dialog = tk.Toplevel(self.window)
        dialog.title("Trusted PCs")
        dialog.configure(bg=self.colors["panel"])
        dialog.transient(self.window)
        dialog.grab_set()
        dialog.geometry("520x390")
        ttk.Label(
            dialog,
            text="Paired PCs can send signed, read-only health reports. This does not allow remote commands.",
            style="CardMuted.TLabel",
            wraplength=480,
        ).pack(anchor="w", padx=14, pady=(14, 8))
        listing = tk.Listbox(
            dialog, bg=self.colors["input"], fg=self.colors["text"],
            selectbackground=self.colors["accent_dark"], relief="flat",
            highlightthickness=0, font=("Segoe UI", 9),
        )
        listing.pack(fill="both", expand=True, padx=14, pady=6)
        for agent in agents:
            state = "online" if agent.get("online") else "offline"
            last = agent.get("last_seen_at") or "not checked in"
            health = agent.get("health") or {}
            service = health.get("service_status")
            suffix = f" · local app {service}" if service else ""
            listing.insert("end", f"{agent['name']} · {state} · {last}{suffix}")
        if not agents:
            listing.insert("end", "No PCs paired")
        controls = ttk.Frame(dialog, style="Panel.TFrame")
        controls.pack(fill="x", padx=14, pady=(4, 14))

        def create_code():
            threading.Thread(
                target=self._create_agent_code_worker, args=(dialog,), daemon=True
            ).start()

        def revoke_selected():
            selection = listing.curselection()
            if not selection or not agents:
                return
            agent = agents[selection[0]]
            if messagebox.askyesno(
                "Revoke PC?", f"Remove agent access for {agent['name']}?", parent=dialog
            ):
                threading.Thread(
                    target=self._revoke_agent_worker,
                    args=(agent["id"], dialog),
                    daemon=True,
                ).start()

        ttk.Button(controls, text="Pair a PC", style="Primary.TButton",
                   command=create_code).pack(side="left")
        ttk.Button(controls, text="Revoke selected", style="Secondary.TButton",
                   command=revoke_selected).pack(side="left", padx=(8, 0))
        ttk.Button(controls, text="Close", style="Secondary.TButton",
                   command=dialog.destroy).pack(side="right")

    def _create_agent_code_worker(self, dialog: tk.Toplevel) -> None:
        try:
            pairing = self._request("/api/agents/pairing-code", {})
            message = (
                f"On the second Windows PC, run device_agent.py with its HTTPS address "
                f"for this computer. Enter this one-time code when prompted:\n\n"
                f"{pairing['code']}\n\nIt expires in 3 minutes and can only be used once. "
                "Keep it private."
            )
            self._ui(messagebox.showinfo, "Pair a trusted PC", message, parent=dialog)
        except Exception as exc:
            self._ui(messagebox.showerror, "Pair a trusted PC",
                     f"Could not create a pairing code: {exc}", parent=dialog)

    def _revoke_agent_worker(self, agent_id: str, dialog: tk.Toplevel) -> None:
        try:
            self._request(f"/api/agents/{agent_id}", method="DELETE")
            agents = self._request("/api/agents")
            self._ui(dialog.destroy)
            self._ui(self._show_agents_dialog, agents)
        except Exception as exc:
            self._ui(messagebox.showerror, "Revoke PC", self._error_text(exc), parent=dialog)

    def _select_session(self, _event=None) -> None:
        selection = self.session_list.curselection()
        if not selection:
            return
        index = selection[0]
        if index >= len(self.session_rows):
            return
        session_id = self.session_rows[index]
        if session_id != self.current_session_id:
            self.route_status.set("Opening saved session…")
            threading.Thread(target=self._load_session_worker, args=(session_id,), daemon=True).start()

    def _load_session_worker(self, session_id: str) -> None:
        try:
            session = self._request(f"/api/sessions/{session_id}")
            self._ui(self._display_session, session)
        except Exception as exc:
            self._ui(self.route_status.set, f"Could not open session: {exc}")

    def export_session(self) -> None:
        if not self.current_session_id:
            return
        path = filedialog.asksaveasfilename(
            parent=self.window, title="Export this session", defaultextension=".json",
            filetypes=[("JSON session", "*.json")], initialfile="independent-ai-session.json",
        )
        if path:
            threading.Thread(target=self._export_session_worker,
                             args=(self.current_session_id, Path(path)), daemon=True).start()

    def _export_session_worker(self, session_id: str, path: Path) -> None:
        try:
            session = self._request(f"/api/sessions/{session_id}")
            path.write_text(json.dumps(session, indent=2, ensure_ascii=False), encoding="utf-8")
            self._ui(self.route_status.set, f"Exported to {path.name}")
        except Exception as exc:
            self._ui(self.route_status.set, f"Export failed: {exc}")

    def delete_session(self) -> None:
        if not self.current_session_id:
            return
        if not messagebox.askyesno(
            "Delete saved session?",
            "This permanently deletes this session and its messages from this computer.",
            parent=self.window,
        ):
            return
        threading.Thread(target=self._delete_session_worker,
                         args=(self.current_session_id,), daemon=True).start()

    def _delete_session_worker(self, session_id: str) -> None:
        try:
            self._request(f"/api/sessions/{session_id}", method="DELETE")
        except Exception as exc:
            self._ui(self.route_status.set, f"Delete failed: {exc}")
            return
        remaining = self._request("/api/sessions")
        if not remaining:
            remaining = [self._request("/api/sessions", {"title": "New conversation"})]
        active = self._request(f"/api/sessions/{remaining[0]['id']}")
        self._ui(self._display_session, active)
        self._ui(self._render_sessions, remaining)

    def _refresh_budget(self) -> None:
        try:
            usage = self._request("/api/usage")
            budget = usage.get("budget", {})
            remaining = budget.get("remaining_usd")
            monthly = budget.get("monthly_usd")
            if remaining is None or monthly is None:
                value = "Cloud budget: not configured; cloud requests stay local."
            else:
                value = (f"Cloud budget remaining this UTC month: ${remaining:.4f} / ${monthly:.2f} "
                         f"(per-request cap ${budget.get('per_request_usd', 0):.2f})")
            self._ui(self.budget.set, value)
        except Exception:
            self._ui(self.budget.set, "Cloud budget status unavailable.")

    def lookup_internal_ip(self) -> None:
        self._lookup_ip("/api/ip/internal", external=False)

    def lookup_external_ip(self) -> None:
        if not messagebox.askyesno(
            "External public IP lookup",
            "This contacts api.ipify.org. That service will see your public IP address. Continue?",
            parent=self.window,
        ):
            return
        self._lookup_ip("/api/ip/external", external=True)

    def _lookup_ip(self, path: str, external: bool) -> None:
        self.internal_ip_button.configure(state="disabled")
        self.external_ip_button.configure(state="disabled")
        self.ip_result.set("Looking up address…")
        threading.Thread(target=self._lookup_ip_worker, args=(path, external), daemon=True).start()

    def _lookup_ip_worker(self, path: str, external: bool) -> None:
        try:
            result = self._request(path)
            if external:
                text = f"Public IP: {result['address']} (provided by {result['source']})"
            else:
                addresses = result.get("addresses", [])
                if addresses:
                    text = "Local IP: " + "; ".join(
                        f"{entry['address']} ({entry['interface']})" for entry in addresses
                    )
                else:
                    text = "No private IPv4 address was found on active network interfaces."
            self._ui(self.ip_result.set, text)
            self._ui(self._append, "IP lookup", text)
        except Exception as exc:
            error = f"IP lookup failed: {exc}"
            self._ui(self.ip_result.set, error)
            self._ui(self._append, "IP lookup error", error)
        finally:
            self._ui(self.internal_ip_button.configure, state="normal")
            self._ui(self.external_ip_button.configure, state="normal")

    def _clear_message_placeholder(self, _event=None) -> None:
        if self.message_is_placeholder:
            self.message.delete("1.0", "end")
            self.message.configure(fg=self.colors["text"])
            self.message_is_placeholder = False

    def _restore_message_placeholder(self, _event=None) -> None:
        if not self.message.get("1.0", "end-1c").strip():
            self.message.delete("1.0", "end")
            self.message.insert("1.0", self.message_placeholder)
            self.message.configure(fg=self.colors["muted"])
            self.message_is_placeholder = True

    def _send_from_keyboard(self, _event=None):
        self.send()
        return "break"

    def send(self) -> None:
        text = "" if self.message_is_placeholder else self.message.get("1.0", "end").strip()
        if not text:
            return
        if not self.service_ready:
            messagebox.showwarning("Service not ready", "Wait for the local service to connect before sending.")
            return
        if not self.current_session_id:
            messagebox.showwarning("Session not ready", "Wait for a saved session to open before sending.")
            return
        self.message.delete("1.0", "end")
        self.message_is_placeholder = False
        self._restore_message_placeholder()
        self._append("You", text)
        self.route_status.set("Choosing a model…")
        self.send_button.configure(state="disabled")
        payload = {
            "message": text,
            "session_id": self.current_session_id,
            "allow_cloud": bool(self.allow_cloud.get()),
            "allow_sensitive_cloud": bool(self.allow_sensitive.get()),
        }
        # Each approval covers one message only; make the next turn local by default.
        self.allow_cloud.set(False)
        self.allow_sensitive.set(False)
        threading.Thread(target=self._send_worker, args=(payload,), daemon=True).start()

    def _send_worker(self, payload: dict) -> None:
        try:
            result = self._request("/api/chat", payload, timeout=180)
            detail = f"{result.get('provider')} · {result.get('model')} · {result.get('route_reason')}"
            cost = result.get("estimated_cost_usd")
            if cost is not None:
                detail += f" · estimated ${cost:.6f}"
            answer = f"{result.get('answer', '')}\n\n[{detail}]"
            if result.get("warning"):
                answer += f"\n{result['warning']}"
            self._ui(self._append, self.assistant_name, answer)
            self._ui(self.route_status.set, f"{result.get('provider')} · {result.get('model')}")
            self._refresh_budget()
            self._refresh_sessions()
        except HTTPError as exc:
            try:
                message = exc.read().decode("utf-8", errors="replace")
            except Exception:
                message = self._error_text(exc)
            self._ui(self._append, "Error", message)
            self._ui(self.route_status.set, "Request failed")
        except Exception as exc:
            self._ui(self._append, "Error", self._error_text(exc))
            self._ui(self.route_status.set, "Request failed")
        finally:
            self._ui(self.send_button.configure, state="normal")

    def _ui(self, callback, *args, **kwargs) -> None:
        if not self.closing:
            self.ui_queue.put((callback, args, kwargs))

    def _process_ui_queue(self) -> None:
        if self.closing:
            return
        while True:
            try:
                callback, args, kwargs = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback(*args, **kwargs)
            except tk.TclError:
                if not self.closing:
                    raise
        self.window.after(40, self._process_ui_queue)

    def close(self) -> None:
        self.closing = True
        if self.server and self.server.poll() is None:
            self.server.terminate()
        self.window.destroy()


def main() -> None:
    window = tk.Tk()
    IndependentAIDesktop(window)
    window.mainloop()


if __name__ == "__main__":
    main()
