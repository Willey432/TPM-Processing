"""Sign in: pick your name and enter your password (a light check, so each step on a survey can be
credited to the person who did it). The first time, the first person is added here."""
from __future__ import annotations

from PySide6 import QtWidgets

from .. import APP_NAME
from ..core import activity
from ..core import users as U
from .common import STATUS, h1, muted, settings


def users_file() -> str:
    from .page_projects import library_roots
    roots = library_roots()
    return U.users_path(roots[0] if roots else "")


class SignInDialog(QtWidgets.QDialog):
    """Sign in (or add the first person). After exec(): .name."""

    def __init__(self, parent=None, path: str | None = None, switching: bool = False):
        super().__init__(parent)
        self.path = path or users_file()
        self.name = ""
        self.setWindowTitle(f"Sign in · {APP_NAME}")
        self.setMinimumWidth(420)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        lay.setSpacing(10)
        lay.addWidget(h1(APP_NAME))
        self.sub = muted("")
        self.sub.setWordWrap(True)
        lay.addWidget(self.sub)
        self.stack = QtWidgets.QStackedWidget()
        lay.addWidget(self.stack)

        # sign in ------------------------------------------------------------
        sw = QtWidgets.QWidget()
        f = QtWidgets.QFormLayout(sw)
        f.setContentsMargins(0, 6, 0, 0)
        self.who = QtWidgets.QComboBox()
        f.addRow("Name", self.who)
        self.pw = QtWidgets.QLineEdit()
        self.pw.setEchoMode(QtWidgets.QLineEdit.Password)
        self.pw.setPlaceholderText("Password")
        self.pw.returnPressed.connect(self._sign_in)
        f.addRow("Password", self.pw)
        self.stack.addWidget(sw)

        # new person -----------------------------------------------------------
        nw = QtWidgets.QWidget()
        g = QtWidgets.QFormLayout(nw)
        g.setContentsMargins(0, 6, 0, 0)
        self.new_name = QtWidgets.QLineEdit()
        self.new_name.setPlaceholderText("Your name, as it should show on the surveys")
        g.addRow("Name", self.new_name)
        self.new_pw = QtWidgets.QLineEdit()
        self.new_pw.setEchoMode(QtWidgets.QLineEdit.Password)
        self.new_pw.setPlaceholderText(f"At least {U.MIN_PASSWORD} characters")
        g.addRow("Password", self.new_pw)
        self.new_pw2 = QtWidgets.QLineEdit()
        self.new_pw2.setEchoMode(QtWidgets.QLineEdit.Password)
        self.new_pw2.returnPressed.connect(self._add)
        g.addRow("Again", self.new_pw2)
        self.stack.addWidget(nw)

        self.msg = QtWidgets.QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet(f"color:{STATUS['critical']}")
        lay.addWidget(self.msg)

        row = QtWidgets.QHBoxLayout()
        self.b_other = QtWidgets.QPushButton("New person…")
        self.b_other.clicked.connect(self._toggle_mode)
        row.addWidget(self.b_other)
        row.addStretch(1)
        self.b_cancel = QtWidgets.QPushButton("Cancel" if switching else "Quit")
        self.b_cancel.clicked.connect(self.reject)
        row.addWidget(self.b_cancel)
        self.b_ok = QtWidgets.QPushButton("Sign in")
        self.b_ok.setObjectName("primary")
        self.b_ok.setDefault(True)
        self.b_ok.clicked.connect(self._ok)
        row.addWidget(self.b_ok)
        lay.addLayout(row)
        self._fill()

    def _fill(self):
        names = U.names(self.path)
        self.who.clear()
        self.who.addItems(names)
        last = settings().value("last_user", "")
        if last in names:
            self.who.setCurrentText(last)
        self._mode(bool(names))

    def _mode(self, sign_in: bool):
        has = bool(U.names(self.path))
        self.stack.setCurrentIndex(0 if sign_in else 1)
        self.b_ok.setText("Sign in" if sign_in else "Add and sign in")
        self.b_other.setText("New person…" if sign_in else "Back")
        self.b_other.setVisible(has)
        self.msg.setText("")
        if sign_in:
            self.sub.setText("Sign in, so the work you do on each survey and report is credited to you.")
            self.pw.setFocus()
        else:
            self.sub.setText("Add yourself. Everyone who uses the program (on any computer, and the web version) "
                             "signs in with their own name." if has else
                             "Welcome. Add the first person: each step on a survey (processing, piles, reports, "
                             "sending) is kept with the name of whoever did it.")
            self.new_name.setFocus()

    def _toggle_mode(self):
        self._mode(self.stack.currentIndex() != 0)

    def _ok(self):
        if self.stack.currentIndex() == 0:
            self._sign_in()
        else:
            self._add()

    def _sign_in(self):
        name = U.check(self.path, self.who.currentText(), self.pw.text())
        if not name:
            self.msg.setText("That password is not right.")
            self.pw.selectAll()
            self.pw.setFocus()
            return
        self._done(name)

    def _add(self):
        if self.new_pw.text() != self.new_pw2.text():
            self.msg.setText("The two passwords are not the same.")
            return
        try:
            name = U.add_user(self.path, self.new_name.text(), self.new_pw.text())
        except (ValueError, OSError) as exc:
            self.msg.setText(str(exc))
            return
        self._done(name)

    def _done(self, name):
        self.name = name
        activity.set_user(name)
        settings().setValue("last_user", name)
        self.accept()


class ChangePasswordDialog(QtWidgets.QDialog):
    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.name = name
        self.setWindowTitle("Change password")
        f = QtWidgets.QFormLayout(self)
        f.addRow(muted(f"Signed in as <b>{name}</b>."))
        self.old = QtWidgets.QLineEdit()
        self.new = QtWidgets.QLineEdit()
        self.new2 = QtWidgets.QLineEdit()
        for e in (self.old, self.new, self.new2):
            e.setEchoMode(QtWidgets.QLineEdit.Password)
        f.addRow("Current", self.old)
        f.addRow("New", self.new)
        f.addRow("Again", self.new2)
        self.msg = QtWidgets.QLabel("")
        self.msg.setStyleSheet(f"color:{STATUS['critical']}")
        f.addRow(self.msg)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _save(self):
        if self.new.text() != self.new2.text():
            self.msg.setText("The two new passwords are not the same.")
            return
        try:
            U.set_password(users_file(), self.name, self.old.text(), self.new.text())
        except (ValueError, OSError) as exc:
            self.msg.setText(str(exc))
            return
        self.accept()


REQUIRE_SIGNIN = False      # True: ask for a name and password every time the program opens


def sign_in(parent=None, switching: bool = False) -> str:
    """Show the sign-in window; returns the name ("" if closed). Skipped (with the last name, or
    "Test") when CAIRN_NO_SIGNIN is set, for automated runs."""
    import os
    if os.environ.get("CAIRN_NO_SIGNIN"):
        name = os.environ.get("CAIRN_USER", "Test")
        activity.set_user(name)
        return name
    if not switching and not REQUIRE_SIGNIN:
        # Sign-in is switched off for now: open straight away, crediting work to the Windows user name
        # (or the last person who signed in on this computer). File ▸ Switch user still signs someone in.
        from .common import settings
        import getpass
        try:
            win_user = getpass.getuser()
        except Exception:  # noqa: BLE001
            win_user = ""
        name = str(settings().value("last_user", "") or win_user or "Unknown")
        activity.set_user(name)
        return name
    d = SignInDialog(parent, switching=switching)
    return d.name if d.exec() == QtWidgets.QDialog.Accepted else ""



