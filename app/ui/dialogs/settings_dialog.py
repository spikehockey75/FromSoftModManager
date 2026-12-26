"""App-level settings dialog — Nexus account, ME3 path, preferences."""

import os
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                                QPushButton, QLineEdit, QCheckBox, QFileDialog,
                                QGroupBox, QFormLayout, QDialogButtonBox, QWidget)
from PySide6.QtCore import Qt, Signal

NEXUS_API_KEY_PAGE = "https://www.nexusmods.com/users/myaccount?tab=api"
from app.config.config_manager import ConfigManager, _DEFAULT_MODS_DIR


class SettingsDialog(QDialog):
    settings_saved = Signal()
    _update_checked = Signal(object)  # internal: update check result from bg thread
    _me3_update_checked = Signal(object)  # internal: ME3 update check result
    _api_key_checked = Signal(str, object)  # internal: (api_key, validation result)
    nexus_connected = Signal()  # user connected a Nexus account from this dialog

    def __init__(self, config: ConfigManager, parent=None):
        super().__init__(parent)
        self._config = config
        self.setWindowTitle("Settings")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(500)
        self._build()
        self._load()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(20, 20, 20, 20)

        title = QLabel("Settings")
        title.setStyleSheet("font-size:16px;font-weight:700;color:#e0e0ec;")
        layout.addWidget(title)

        # ── Nexus Mods ────────────────────────────────────────
        nexus_group = QGroupBox("Nexus Mods")
        nexus_layout = QFormLayout(nexus_group)
        nexus_layout.setSpacing(10)

        self._nexus_status_lbl = QLabel("Not connected")
        self._nexus_status_lbl.setStyleSheet("font-size:12px;color:#8888aa;")
        nexus_layout.addRow("Status:", self._nexus_status_lbl)

        self._signout_btn = QPushButton("Sign Out")
        self._signout_btn.setFixedWidth(80)
        self._signout_btn.setStyleSheet(
            "QPushButton{color:#e74c3c;font-size:11px;border:1px solid #e74c3c;"
            "background:transparent;border-radius:4px;padding:4px 12px;}"
            "QPushButton:hover{color:#fff;background:#e74c3c;}"
        )
        self._signout_btn.clicked.connect(self._sign_out)
        nexus_layout.addRow("", self._signout_btn)

        # Fallback sign-in: paste a personal API key (shown when not connected)
        self._api_key_box = QWidget()
        key_layout = QVBoxLayout(self._api_key_box)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.setSpacing(6)

        key_row = QHBoxLayout()
        self._api_key_edit = QLineEdit()
        self._api_key_edit.setEchoMode(QLineEdit.Password)
        self._api_key_edit.setPlaceholderText("Paste your Nexus personal API key")
        self._api_key_edit.returnPressed.connect(self._connect_api_key)
        self._api_key_btn = QPushButton("Connect")
        self._api_key_btn.setObjectName("btn_blue")
        self._api_key_btn.setFixedWidth(80)
        self._api_key_btn.clicked.connect(self._connect_api_key)
        key_row.addWidget(self._api_key_edit)
        key_row.addWidget(self._api_key_btn)
        key_layout.addLayout(key_row)

        key_help = QLabel(
            "Use this if signing in through your browser doesn't work. "
            f"<a href='{NEXUS_API_KEY_PAGE}' style='color:#6fa8ff;'>Open your Nexus "
            "API keys page</a>, scroll to Personal API Key at the bottom, "
            "and copy it here."
        )
        key_help.setWordWrap(True)
        key_help.setOpenExternalLinks(True)
        key_help.setStyleSheet("font-size:11px;color:#8888aa;")
        key_layout.addWidget(key_help)

        self._api_key_status = QLabel("")
        self._api_key_status.setWordWrap(True)
        self._api_key_status.setStyleSheet("font-size:11px;color:#8888aa;")
        self._api_key_status.setVisible(False)
        key_layout.addWidget(self._api_key_status)

        nexus_layout.addRow("API key:", self._api_key_box)
        self._api_key_row_label = nexus_layout.labelForField(self._api_key_box)
        self._api_key_checked.connect(self._on_api_key_checked)

        layout.addWidget(nexus_group)

        # ── ME3 ───────────────────────────────────────────────
        me3_group = QGroupBox("Mod Engine 3 (ME3)")
        me3_layout = QFormLayout(me3_group)
        me3_layout.setSpacing(10)

        self._use_me3 = QCheckBox("Use ME3 for launching games (recommended)")
        me3_layout.addRow("", self._use_me3)

        me3_path_row = QHBoxLayout()
        self._me3_path = QLineEdit()
        self._me3_path.setPlaceholderText("Auto-detect or browse…")
        browse_btn = QPushButton("Browse")
        browse_btn.setFixedWidth(70)
        browse_btn.clicked.connect(self._browse_me3)
        me3_path_row.addWidget(self._me3_path)
        me3_path_row.addWidget(browse_btn)
        me3_layout.addRow("ME3 Path:", me3_path_row)

        me2_import_btn = QPushButton("Import from Mod Engine 2...")
        me2_import_btn.setObjectName("btn_blue")
        me2_import_btn.clicked.connect(self._import_me2)
        me3_layout.addRow("", me2_import_btn)

        me3_import_btn = QPushButton("Import from ME3 Profiles...")
        me3_import_btn.setObjectName("btn_blue")
        me3_import_btn.clicked.connect(self._import_me3_profiles)
        me3_layout.addRow("", me3_import_btn)

        # ME3 version + update check
        me3_ver_row = QHBoxLayout()
        self._me3_ver_lbl = QLabel("")
        self._me3_ver_lbl.setStyleSheet("font-size:12px;color:#e0e0ec;font-weight:600;")
        me3_ver_row.addWidget(self._me3_ver_lbl)
        me3_ver_row.addStretch()
        me3_layout.addRow("Version:", me3_ver_row)

        me3_check_row = QHBoxLayout()
        self._me3_check_btn = QPushButton("Check for ME3 Updates")
        self._me3_check_btn.setObjectName("btn_blue")
        self._me3_check_btn.setFixedWidth(180)
        self._me3_check_btn.clicked.connect(self._check_me3_updates)
        me3_check_row.addWidget(self._me3_check_btn)
        self._me3_update_lbl = QLabel("")
        self._me3_update_lbl.setStyleSheet("font-size:11px;color:#8888aa;")
        me3_check_row.addWidget(self._me3_update_lbl)
        me3_check_row.addStretch()
        me3_layout.addRow("", me3_check_row)

        layout.addWidget(me3_group)

        # ── Mod Storage ───────────────────────────────────────
        mods_group = QGroupBox("Mod Storage")
        mods_layout = QFormLayout(mods_group)
        mods_layout.setSpacing(10)

        mods_dir_row = QHBoxLayout()
        self._mods_dir = QLineEdit()
        self._mods_dir.setPlaceholderText("Default: <app folder>/mods")
        browse_mods_btn = QPushButton("Browse")
        browse_mods_btn.setFixedWidth(70)
        browse_mods_btn.clicked.connect(self._browse_mods_dir)
        reset_mods_btn = QPushButton("Reset")
        reset_mods_btn.setFixedWidth(60)
        reset_mods_btn.clicked.connect(self._reset_mods_dir)
        mods_dir_row.addWidget(self._mods_dir)
        mods_dir_row.addWidget(browse_mods_btn)
        mods_dir_row.addWidget(reset_mods_btn)
        mods_layout.addRow("Directory:", mods_dir_row)

        mods_help = QLabel("Extracted mod files for ME3-managed games are stored here.")
        mods_help.setStyleSheet("font-size:11px;color:#8888aa;")
        mods_layout.addRow("", mods_help)
        layout.addWidget(mods_group)

        # ── App Updates ────────────────────────────────────────
        update_group = QGroupBox("App Updates")
        update_layout = QFormLayout(update_group)
        update_layout.setSpacing(10)

        from app.services.update_service import get_current_version
        version_lbl = QLabel(f"v{get_current_version()}")
        version_lbl.setStyleSheet("font-size:12px;color:#e0e0ec;font-weight:600;")
        update_layout.addRow("Current version:", version_lbl)

        check_row = QHBoxLayout()
        self._check_update_btn = QPushButton("Check for Updates")
        self._check_update_btn.setObjectName("btn_blue")
        self._check_update_btn.setFixedWidth(160)
        self._check_update_btn.clicked.connect(self._check_for_updates)
        check_row.addWidget(self._check_update_btn)
        self._update_status_lbl = QLabel("")
        self._update_status_lbl.setStyleSheet("font-size:11px;color:#8888aa;")
        check_row.addWidget(self._update_status_lbl)
        check_row.addStretch()
        update_layout.addRow("", check_row)

        layout.addWidget(update_group)

        # ── Buttons ───────────────────────────────────────────
        btn_box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btn_box.accepted.connect(self._save)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

    def _load_nexus(self):
        """Show the Nexus connection state."""
        token = self._config.get_nexus_access_token()
        user = self._config.get_nexus_user_info()
        if token and user:
            name = user.get("name", "Connected")
            via = " (API key)" if self._config.is_nexus_api_key_auth() else ""
            self._nexus_status_lbl.setText(f"Connected as {name}{via}")
            self._nexus_status_lbl.setStyleSheet("font-size:12px;color:#4ecca3;")
        else:
            self._nexus_status_lbl.setText("Not connected")
            self._nexus_status_lbl.setStyleSheet("font-size:12px;color:#8888aa;")
        self._signout_btn.setVisible(bool(token))
        self._api_key_box.setVisible(not token)
        self._api_key_row_label.setVisible(not token)
        self.adjustSize()

    def _connect_api_key(self):
        """Validate the pasted API key with Nexus, then store it."""
        api_key = "".join(self._api_key_edit.text().split())
        if not api_key:
            self._show_api_key_status("Paste your API key first.", error=True)
            return
        self._api_key_btn.setEnabled(False)
        self._api_key_edit.setEnabled(False)
        self._show_api_key_status("Checking with Nexus…")

        import threading

        def _work():
            from app.services.nexus_service import validate_api_key
            self._api_key_checked.emit(api_key, validate_api_key(api_key))

        threading.Thread(target=_work, daemon=True).start()

    def _on_api_key_checked(self, api_key: str, result):
        self._api_key_btn.setEnabled(True)
        self._api_key_edit.setEnabled(True)
        if result.get("error"):
            self._show_api_key_status(result["error"], error=True)
            return
        self._config.set_nexus_api_key(api_key)
        self._config.set_nexus_user_info(result)
        self._api_key_edit.clear()
        self._api_key_status.setVisible(False)
        self._load_nexus()
        self.settings_saved.emit()
        self.nexus_connected.emit()

    def _show_api_key_status(self, text: str, error: bool = False):
        color = "#e74c3c" if error else "#8888aa"
        self._api_key_status.setStyleSheet(f"font-size:11px;color:{color};")
        self._api_key_status.setText(text)
        self._api_key_status.setVisible(True)

    def _load(self):
        self._load_nexus()
        self._me3_path.setText(self._config.get_me3_path())
        self._use_me3.setChecked(self._config.get_use_me3())
        from app.core.me3_service import get_me3_version
        me3_ver = get_me3_version(self._config.get_me3_path())
        self._me3_ver_lbl.setText(me3_ver or "Not found")
        self._mods_dir.setText(self._config.get_mods_dir())

    def _browse_me3(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select me3.exe", "", "Executables (*.exe)"
        )
        if path:
            self._me3_path.setText(path)

    def _import_me2(self):
        home = os.path.expanduser("~")
        path = QFileDialog.getExistingDirectory(
            self, "Select Mod Engine 2 Directory", home
        )
        if not path:
            return
        from app.core.me2_migrator import (scan_me2_installation,
                                           scan_game_folders,
                                           merge_scan_results)
        me2_results = scan_me2_installation(path)
        game_results = scan_game_folders(self._config)
        merged = merge_scan_results(me2_results, game_results)
        if not merged:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                self, "No Mods Found",
                "No importable mods were found.\n"
                "Make sure you selected a Mod Engine 2 folder with config_*.toml files."
            )
            return
        from app.core.me3_service import find_me3_executable
        from app.ui.dialogs.me2_migration_dialog import ME2MigrationDialog
        me3_path = find_me3_executable(self._config.get_me3_path())
        dlg = ME2MigrationDialog(merged, me3_path, self._config, parent=self)
        dlg.exec()

    def _import_me3_profiles(self):
        from app.core.me3_service import find_me3_executable
        me3_path = find_me3_executable(self._config.get_me3_path())
        if not me3_path:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(
                self, "ME3 Not Found",
                "Mod Engine 3 was not found. Please set the ME3 path first."
            )
            return
        from app.core.me2_migrator import (scan_me3_profiles,
                                           scan_game_folders,
                                           merge_scan_results)
        me3_results = scan_me3_profiles(me3_path)
        game_results = scan_game_folders(self._config)
        merged = merge_scan_results(me3_results, game_results)
        if not merged:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                self, "No Mods Found",
                "No importable mods were found in existing ME3 profiles."
            )
            return
        from app.ui.dialogs.me2_migration_dialog import ME2MigrationDialog
        dlg = ME2MigrationDialog(merged, me3_path, self._config, parent=self)
        dlg.exec()

    def _check_for_updates(self):
        self._check_update_btn.setEnabled(False)
        self._update_status_lbl.setText("Checking…")
        self._update_status_lbl.setStyleSheet("font-size:11px;color:#8888aa;")
        self._update_checked.connect(self._on_update_check_done)

        import threading

        def _work():
            from app.services.update_service import check_for_update
            result = check_for_update()
            self._update_checked.emit(result)

        threading.Thread(target=_work, daemon=True).start()

    def _on_update_check_done(self, result):
        self._check_update_btn.setEnabled(True)
        self._update_checked.disconnect(self._on_update_check_done)
        if result.get("error"):
            self._update_status_lbl.setText(f"Error: {result['error']}")
            self._update_status_lbl.setStyleSheet("font-size:11px;color:#e74c3c;")
        elif result.get("has_update"):
            latest = result.get("latest", "?")
            self._update_status_lbl.setText(f"Update available: v{latest}")
            self._update_status_lbl.setStyleSheet("font-size:11px;color:#b0d880;font-weight:600;")
        else:
            self._update_status_lbl.setText("Up to date")
            self._update_status_lbl.setStyleSheet("font-size:11px;color:#4a6a2a;font-weight:600;")

    def _check_me3_updates(self):
        self._me3_check_btn.setEnabled(False)
        self._me3_update_lbl.setText("Checking...")
        self._me3_update_lbl.setStyleSheet("font-size:11px;color:#8888aa;")
        self._me3_update_checked.connect(self._on_me3_update_done)

        import threading

        def _work():
            from app.core.me3_service import get_me3_version, get_latest_me3_release
            installed = get_me3_version(self._config.get_me3_path())
            latest = get_latest_me3_release()
            self._me3_update_checked.emit({
                "installed": installed,
                "latest": latest,
            })

        threading.Thread(target=_work, daemon=True).start()

    def _on_me3_update_done(self, result):
        import re
        self._me3_check_btn.setEnabled(True)
        self._me3_update_checked.disconnect(self._on_me3_update_done)

        installed = result.get("installed")
        latest_info = result.get("latest")

        if not installed:
            self._me3_update_lbl.setText("ME3 not installed")
            self._me3_update_lbl.setStyleSheet("font-size:11px;color:#e74c3c;")
            return

        if not latest_info or latest_info.get("error"):
            err = latest_info.get("error", "Unknown error") if latest_info else "Network error"
            self._me3_update_lbl.setText(f"Check failed: {err}")
            self._me3_update_lbl.setStyleSheet("font-size:11px;color:#e74c3c;")
            return

        latest_ver = latest_info.get("version", "")

        def _norm(v):
            return re.sub(r'^(me3\s+|[vV])', '', v.strip())

        inst_n = _norm(installed)
        latest_n = _norm(latest_ver)

        if inst_n == latest_n:
            self._me3_update_lbl.setText("Up to date")
            self._me3_update_lbl.setStyleSheet("font-size:11px;color:#4ecca3;font-weight:600;")
            return

        try:
            inst_parts = tuple(int(x) for x in inst_n.split("."))
            latest_parts = tuple(int(x) for x in latest_n.split("."))
            if inst_parts >= latest_parts:
                self._me3_update_lbl.setText("Up to date")
                self._me3_update_lbl.setStyleSheet("font-size:11px;color:#4ecca3;font-weight:600;")
                return
        except ValueError:
            pass

        self._me3_update_lbl.setText(f"Update available: {latest_ver}")
        self._me3_update_lbl.setStyleSheet("font-size:11px;color:#e94560;font-weight:600;")

        # Replace check button with update button
        self._me3_check_btn.setText("Update ME3")
        self._me3_check_btn.setObjectName("btn_accent")
        self._me3_check_btn.setStyle(self._me3_check_btn.style())  # force style refresh
        self._me3_check_btn.clicked.disconnect()
        self._me3_check_btn.clicked.connect(lambda: self._run_me3_update(latest_ver))

    def _run_me3_update(self, latest_ver: str):
        from app.ui.dialogs.me3_update_dialog import ME3UpdateDialog
        dlg = ME3UpdateDialog(self._config, latest_ver, parent=self)
        if dlg.exec():
            from app.core.me3_service import get_me3_version
            ver = get_me3_version(self._config.get_me3_path())
            self._me3_ver_lbl.setText(ver or "Not found")
            self._me3_update_lbl.setText("Updated successfully!")
            self._me3_update_lbl.setStyleSheet("font-size:11px;color:#4ecca3;font-weight:600;")
            self._me3_check_btn.setText("Check for ME3 Updates")
            self._me3_check_btn.setObjectName("btn_blue")
            self._me3_check_btn.setStyle(self._me3_check_btn.style())
            self._me3_check_btn.clicked.disconnect()
            self._me3_check_btn.clicked.connect(self._check_me3_updates)

    def _browse_mods_dir(self):
        path = QFileDialog.getExistingDirectory(
            self, "Select Mod Storage Directory", self._mods_dir.text() or ""
        )
        if path:
            self._mods_dir.setText(path)

    def _reset_mods_dir(self):
        self._mods_dir.setText(_DEFAULT_MODS_DIR)

    def _sign_out(self):
        self._config.clear_nexus_auth()
        self._load_nexus()
        self.settings_saved.emit()

    def _save(self):
        self._config.set_me3_path(self._me3_path.text().strip())
        self._config.set_use_me3(self._use_me3.isChecked())
        mods_dir = self._mods_dir.text().strip()
        if mods_dir:
            self._config.set_mods_dir(mods_dir)
        self.settings_saved.emit()
        self.accept()
