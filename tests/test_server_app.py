from PySide6 import QtWidgets


def test_server_app_builds_its_menu():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from cairn.gui.server_app import ServerApp
    s = ServerApp(app)
    texts = [a.text() for a in s.menu.actions()]
    assert any("Archive drive" in t for t in texts)
    s.tray.hide()
